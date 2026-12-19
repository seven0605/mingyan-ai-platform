"""Exercise the real local dispatcher without contacting any provider."""
import json
import sqlite3
import threading

import httpx
import pytest
from fastapi.testclient import TestClient
from server.tests.owner import owner_headers

from server.app import create_app
from server.tests.test_api import FakeAssetTunnel, MemoryCredentialStore


def test_settings_limits(tmp_path):
    with TestClient(create_app(data_dir=tmp_path, credential_store=MemoryCredentialStore())) as client:
        settings = dict(baseUrl="https://example.invalid/v1", model="offline")
        for kind, limit in [("image", 8), ("video", 200)]:
            route = f"/api/settings/{kind}-model"
            for value in (0, -1, 1.5, limit+1):
                assert client.put(route, headers=owner_headers(client), json=dict(settings, concurrency=value)).status_code == 422
            for value in (1, limit):
                assert client.put(route, headers=owner_headers(client), json=dict(settings, concurrency=value)).is_success
                assert client.get(route, headers=owner_headers(client)).json()["concurrency"] == value


@pytest.mark.parametrize("limit", [3, 200])
def test_independent_videos_reach_limit_and_overflow_waits(tmp_path, limit):
    barrier = threading.Barrier(limit, timeout=30)
    lock = threading.Lock()
    created, finished = [], []
    peak = 0
    tunnel = FakeAssetTunnel()

    def handle(req):
        nonlocal peak
        if req.url.path == "/v1/videos":
            number = json.loads(req.content)["prompt"].splitlines()[-1]
            with lock:
                created.append(number)
                peak = max(peak, len(created) - len(finished))
                full_wave = len(created) <= limit
            if full_wave:
                barrier.wait()
            return httpx.Response(200, json={"task_id": number})
        if req.url.path.endswith("/content"):
            with lock:
                finished.append(req.url.path.split("/")[-2])
            return httpx.Response(200, content=b"offline", headers={"content-type":"video/mp4"})
        return httpx.Response(200, json={"status":"completed"})

    app = create_app(data_dir=tmp_path, credential_store=MemoryCredentialStore(),
                     model_transport=httpx.MockTransport(handle), asset_tunnel_service=tunnel)
    with TestClient(app) as client:
        settings = dict(baseUrl="https://example.invalid/v1", model="offline", apiKey="fake", concurrency=limit)
        assert client.put("/api/settings/video-model", headers=owner_headers(client), json=settings).is_success
        pid = client.post("/api/projects", json={"name":"并发测试"}).json()["id"]
        folder = tmp_path / "generated" / pid / "asset"
        folder.mkdir(parents=True)
        (folder / "still.png").write_bytes(b"offline")
        refs = json.dumps([dict(logicalId="ref",assetId="asset",imageId="still",name="参考图")])
        with sqlite3.connect(tmp_path / "mingyan.sqlite3") as db:
            db.executemany("""INSERT INTO video_generation_jobs
                (id, project_id, batch_id, plan_item_id, title, prompt, seconds, aspect_ratio,
                 reference_assets, model, backend, status, created_at, updated_at)
                VALUES (?, ?, 'batch', ?, 'offline', ?, 5, '9:16', ?, 'offline', 'api',
                        'interrupted', '2026-01-01','2026-01-01')""",
                [(str(n), pid, str(n), str(n), refs) for n in range(limit+1)])
        response = client.post(f"/api/projects/{pid}/tasks/resume")
        assert response.is_success
        assert peak == limit
        assert set(finished) == {str(n) for n in range(limit+1)}
        assert len(created) == len(finished) == limit+1
        assert created[-1] == str(limit)
        assert tunnel.start_count == 2 and not tunnel.running
        assert all(t["status"] == "completed" for t in client.get(f"/api/projects/{pid}/tasks").json())
