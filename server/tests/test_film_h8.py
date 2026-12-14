import json
from pathlib import Path
import sqlite3
import httpx
from fastapi.testclient import TestClient
from server.app import create_app
from server.tests.test_api import FakeAssetTunnel
from server.tests.test_longform import Store, configure
from server.tests.test_asset_automation import AssetsModel, image_config
from server.tests.test_quick_draft import DirectModel
from server.tests.test_local_export import synthetic_media
from server.tests.test_one_click_video import seed_video, request


class Service(DirectModel):
    def __init__(self, media):
        super().__init__()
        self.video = (media / "red.mp4").read_bytes()
        self.assets = AssetsModel()
        self.created = []
        self.timeout = False

    def respond(self, req):
        path = req.url.path
        if path == "/v1/models":
            return httpx.Response(200, json={"data":[{"id":"user-video"}]})
        if path == "/v1/videos":
            self.created.append(json.loads(req.content))
            if self.timeout:
                raise httpx.ReadTimeout("test", request=req)
            return httpx.Response(200, json={"task_id":str(len(self.created))})
        if path.endswith("/content"):
            return httpx.Response(200, content=self.video, headers={"Content-Type":"video/mp4"})
        if path.startswith("/v1/videos/"):
            return httpx.Response(200,json={"status":"completed"})
        if path.endswith("/chat/completions") and "assignments" in req.content.decode():
            return super().respond(req)
        return self.assets.respond(req)


def app(path, service, limit=50000, real_gateway=False, tunnel=None):
    (path / "video-catalog.json").write_text(json.dumps(dict(limitFen=limit,models=[dict(
        baseUrl="https://video.invalid/v1",model="user-video",template="苏沐 H8",
        minSeconds=4,maxSeconds=45,maxImages=45,perClipFen=550,perSecondFen=0)])), encoding="utf-8")
    return create_app(data_dir=path,static_dir=Path('/missing'),credential_store=Store(),
        model_transport=httpx.MockTransport(service.respond),asset_tunnel_service=None if real_gateway else (tunnel or FakeAssetTunnel()))


def video(client):
    assert client.put('/api/settings/video-model',json=dict(baseUrl="https://video.invalid/v1",
        model="user-video",apiKey="test-only",concurrency=1)).is_success
    assert client.put('/api/settings/video-backend',json=dict(activeBackend="api")).is_success


def test_film_from_source_through_local_export(tmp_path,synthetic_media):
    service=Service(synthetic_media)
    with TestClient(app(tmp_path, service)) as c:
        configure(c)
        image_config(c)
        video(c)
        pid=c.post("/api/projects",json={"name":"试拍"}).json()["id"]
        base="/api/projects/"+pid
        src=c.put(base+"/source",json={"title":"来信","content":"第一章 来信\n值班员在站台查看信件。"}).json()
        options=dict(sourceUpdatedAt=src["updatedAt"],acceptCharges=True,textFen=200,imageFen=100,kind="script")
        assert c.post(base+"/film",json=options).is_success
        state=c.get(base+"/film").json()
        assert state["status"]=="completed",state
        assert c.get(base+"/screenplay").json()["approvalBasis"]=="automatic"
        assert [x["seconds"] for x in service.created]==[45,15]
        summary=c.get(base+"/source-summary").json()
        assert summary=={k:src[k] for k in ("title","charCount","updatedAt")}
        task=next(t for t in c.get(base+"/tasks").json() if t["type"]=="video")
        route="/video-takes/"+task["id"]
        take=c.get(base+route).json()
        assert take["prompt"] in [x["prompt"] for x in service.created]
        assert take["references"] and set(take["references"][0])=={"assetId","name","imageId","role"}
        assert c.get("/api/projects/other"+route).status_code==404
        assert len(service.assets.submissions)>0
        for payload in service.created:
            assert "【分镜设计】" in payload["prompt"] and "不自发光" in payload["prompt"]
            refs=payload["metadata"]["__workbench_refs"]["reference_image_urls"]
            assert refs and payload["prompt"].count("@图片")==len(refs)
            assert payload["metadata"]["__workbench_passthrough"]==dict(aspect_ratio="9:16",resolution="720p")
        assert c.get(base+"/exports").json()[0]["status"]=="completed"
        assert c.get("/api/settings/video-catalog").json()["reservedFen"]>1100
        assert c.post(base+"/film",json=options).is_success
        assert len(service.created)==2
        assert c.get("/api/projects/other/film").json() is None


def test_batch_over_cap_rolled_back(tmp_path,synthetic_media):
    service=Service(synthetic_media)
    with TestClient(app(tmp_path,service,800)) as c:
        base, plan, *_ = seed_video(c,tmp_path,1)
        video(c)
        r=c.post(base+"/video-plan/queue",json=request(plan))
        assert r.status_code==409 and "限额" in r.text,r.text
        assert not service.created and c.get("/api/settings/video-catalog").json()["reservedFen"]==0


class VideoClock:
    def __init__(self):
        self.elapsed = 0

    def monotonic(self):
        return self.elapsed

    def sleep(self, seconds):
        self.elapsed += seconds

    def __getattr__(self, name):
        import time
        return getattr(time, name)


def test_uncertain_request_is_not_reposted(tmp_path,synthetic_media,monkeypatch):
    from server import app as api
    clock = VideoClock()
    monkeypatch.setattr(api, 'time', clock)
    service=Service(synthetic_media)
    service.timeout=True
    with TestClient(app(tmp_path,service)) as c:
        base, plan, *_ = seed_video(c,tmp_path,1)
        video(c)
        job=c.post(base+"/video-plan/queue",json=request(plan,testClipCount=1)).json()[0]
        r=c.post(base+"/tasks/"+job["id"]+"/retry")
        assert r.status_code==409 and "未知" in r.text,r.text
        assert len(service.created)==1
        assert clock.elapsed == 5 * 60


def test_delayed_receipt_and_poll_outage_keep_assets_available(tmp_path, synthetic_media, monkeypatch):
    from server import app as api
    tunnel = FakeAssetTunnel()
    service = Service(synthetic_media)
    handle = service.respond
    polls = []
    clock = VideoClock()
    monkeypatch.setattr(api, 'time', clock)
    def simulate(req):
        if req.url.path == '/v1/videos':
            assert tunnel.running
            assert req.extensions['timeout']['read'] == 300
            clock.sleep(299)
            assert tunnel.running
        elif req.url.path == '/v1/videos/1':
            assert tunnel.running
            polls.append(req.method)
            if len(polls) == 4:
                # The receipt wait does not eat into the 45-minute render window.
                assert req.extensions['timeout']['read'] == 281
                clock.sleep(280)
                assert tunnel.running
                return handle(req)
            assert req.extensions['timeout']['read'] == 2400
            if len(polls) == 1:
                raise httpx.ReadTimeout('transient outage', request=req)
            if len(polls) == 2:
                return httpx.Response(503)
            clock.sleep(2399)
            assert tunnel.running
            return httpx.Response(200, json={"status": "running"})
        return handle(req)
    service.respond = simulate
    with TestClient(app(tmp_path, service, tunnel=tunnel)) as c:
        base, plan, *_ = seed_video(c,tmp_path,1)
        video(c)
        response = c.post(base+'/video-plan/queue',json=request(plan,testClipCount=1))
        assert response.is_success
        assert len(service.created) == 1 and polls == ['GET'] * 4
        assert clock.elapsed == 299 + (45 * 60 - 1)
        assert not tunnel.running
        with sqlite3.connect(tmp_path/'mingyan.sqlite3') as db:
            assert db.execute('SELECT status FROM video_generation_jobs').fetchall() == [('completed',)]


def test_preflight_rate_limited_no_generation(tmp_path, synthetic_media, monkeypatch):
    from server.asset_tunnel import TemporaryAssetTunnel
    from queue import Queue
    service = Service(synthetic_media)
    waits = []
    monkeypatch.setattr("server.production.sleep", waits.append)
    def rate_limit(tunnel, pid, files):
        assert list(files) == ["probe"]
        lines = Queue()
        lines.put("quick tunnel provisioning failed with status 429")
        return tunnel._wait_for_public_url(lines)
    monkeypatch.setattr(TemporaryAssetTunnel, "cloudflared_path", lambda self: Path("/fake"))
    monkeypatch.setattr(TemporaryAssetTunnel, "start", rate_limit)
    with TestClient(app(tmp_path, service, real_gateway=True)) as c:
        video(c)
        base = "/api/projects/" + c.post("/api/projects",json={"name":"测试"}).json()["id"]
        src = c.put(base+"/source", json={"title":"来信","content":"远处传来汽笛声。"}).json()
        r = c.post(base+"/film",json=dict(sourceUpdatedAt=src["updatedAt"],acceptCharges=True,textFen=1,imageFen=1))
        assert r.is_success
        state = c.get(base+"/film").json()
        assert waits == [80, 155, 310, 550]
        assert state["status"] == "paused" and "429" in state["message"]
        assert not service.created and not service.assets.submissions
        assert c.get("/api/settings/video-catalog").json()["reservedFen"] == 0


def test_dedicated_gateway_rotates_urls_and_rejects_other_project(tmp_path, monkeypatch):
    from server.asset_tunnel import TemporaryAssetTunnel
    from types import SimpleNamespace
    import pytest
    gateway = TemporaryAssetTunnel(tmp_path)
    gateway._project_id = "first"
    gateway._public_url = "https://synthetic.invalid"
    monkeypatch.setattr(gateway, "status", lambda: SimpleNamespace(running=True))
    pixel = tmp_path / "pixel.png"
    pixel.write_bytes(b"synthetic")
    a = gateway.publish("first", {"one":pixel})
    with pytest.raises(RuntimeError):
        gateway.publish("other", {"one":pixel})
    b = gateway.publish("first", {"two":pixel})
    assert a["one"] != b["two"] and "one" not in gateway._route_keys
