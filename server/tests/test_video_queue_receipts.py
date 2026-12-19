"""A lost HTTP response must not cost another submission."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

from fastapi.testclient import TestClient

from server.app import connect
from server.tests.test_one_click_video import app_for, VideoModel, request, seed_video, deferred


def test_two_windows_and_lost_reply_survive_restart(tmp_path, monkeypatch):
    work = deferred(monkeypatch)
    model = VideoModel(tmp_path)
    with TestClient(app_for(tmp_path, model)) as c:
        prefix, plan, *_ = seed_video(c, tmp_path, 1)
        route = prefix + "/video-plan"
        ids = [str(uuid4()) for _ in range(2)]
        bodies = [request(plan, requestId=key) for key in ids]
        barrier = Barrier(4)

        def send(index):
            barrier.wait(timeout=8)
            response = c.post(route + "/queue", json=bodies[index % 2])
            assert response.is_success, response.text
            return [j["id"] for j in response.json()]

        with ThreadPoolExecutor(max_workers=4) as pool:
            jobs = list(pool.map(send, range(4)))
        assert all(result == jobs[0] for result in jobs) and len(jobs[0]) >= 1
        assert len(work) == 1
        for key in ids:
            read = c.get(route + "/receipts/" + key)
            assert read.json() == {"state":"accepted", "count":len(jobs[0])}
            assert "no-store" in read.headers["cache-control"]
        mismatch = c.post(route + "/queue", json={**bodies[0], "testClipCount":1})
        assert mismatch.status_code == 409
        assert c.get(route + "/receipts/" + str(uuid4())).json() == {"state":"unconfirmed","count":0}
        assert c.get(route + "/receipts/not-a-valid-uuid").status_code == 422
        other = c.post("/api/projects", json={"name":"另一个项目"}).json()["id"]
        assert c.get(f"/api/projects/{other}/video-plan/receipts/{ids[0]}").json()["count"] == 0
        with connect(tmp_path / 'mingyan.sqlite3') as db:
            assert db.execute("SELECT count(*) FROM video_queue_receipts").fetchone()[0] == 2
            assert db.execute("SELECT count(*) FROM video_batch_submissions").fetchone()[0] == 1
            assert db.execute("SELECT count(*) FROM video_generation_jobs").fetchone()[0] == len(jobs[0])
            db.execute("UPDATE project_assets SET updated_at='changed'")
    calls = len(model.network)
    with TestClient(app_for(tmp_path, model)) as c:
        assert c.get(route + "/receipts/" + ids[0]).json()["state"] == "accepted"
        reused = c.post(route + "/queue", json=bodies[0])
        assert [j["id"] for j in reused.json()] == jobs[0]
        stale = c.post(route + "/queue", json={**bodies[0], "requestId":str(uuid4())})
        assert stale.status_code == 409
        assert len(work) == 1 and len(model.network) == calls
        assert c.delete(prefix).is_success
        assert c.get(route + "/receipts/" + ids[0]).json()["count"] == 0
        assert c.post(route + "/queue", json=bodies[0]).status_code == 409


def test_no_body_legacy_queue_uses_saved_plan_and_cannot_repeat(tmp_path, monkeypatch):
    work = deferred(monkeypatch)
    model = VideoModel(tmp_path)
    with TestClient(app_for(tmp_path, model)) as c:
        prefix, plan, *_ = seed_video(c, tmp_path, 1)
        url = prefix + "/video-plan"
        choices = [item["id"] for item in plan["items"]]
        assert c.post(url, json={"itemIds": choices}).is_success
        first = c.post(url + "/queue")
        assert first.is_success, first.text
        calls = len(model.network)
        with connect(tmp_path / 'mingyan.sqlite3') as db:
            db.execute("UPDATE video_generation_jobs SET status='completed'")
        second = c.post(url + "/queue")
        third = c.post(url + "/queue", json=request(plan, requestId=str(uuid4())))
        assert [j['id'] for j in first.json()] == [j['id'] for j in second.json()] == [j['id'] for j in third.json()]
        assert len(work) == 1 and len(model.network) == calls


def test_receipt_not_created_if_job_insert_rolls_back(tmp_path, monkeypatch):
    work = deferred(monkeypatch)
    model = VideoModel(tmp_path)
    with TestClient(app_for(tmp_path, model), raise_server_exceptions=False) as c:
        prefix, plan, *_ = seed_video(c, tmp_path, 1)
        url = prefix + "/video-plan"
        key = str(uuid4())
        body = request(plan, requestId=key)
        with connect(tmp_path / 'mingyan.sqlite3') as db:
            db.execute("""CREATE TRIGGER simulated_write_failure BEFORE INSERT ON video_generation_jobs
                          BEGIN SELECT RAISE(ABORT, 'simulated'); END""")
        assert c.post(url + "/queue", json=body).status_code == 500
        assert not work
        assert c.get(url + "/receipts/" + key).json() == {"state":"unconfirmed","count":0}
        with connect(tmp_path / 'mingyan.sqlite3') as db:
            for table in ("video_queue_receipts", "video_batch_submissions", "video_generation_jobs"):
                assert db.execute('SELECT count(*) FROM ' + table).fetchone()[0] == 0
            db.execute("DROP TRIGGER simulated_write_failure")
        assert c.post(url + "/queue", json=body).is_success and len(work) == 1


def test_quote_rechecked_before_queue_and_after_slow_model_check(tmp_path, monkeypatch):
    import json
    import httpx
    from server.tests.test_film_h8 import app, video

    catalog = tmp_path / "video-catalog.json"

    def change_rate():
        data = json.loads(catalog.read_bytes())
        data["models"][0]["perClipFen"] += 100
        catalog.write_text(json.dumps(data))

    class Model(VideoModel):
        checks = 0

        def respond(self, req):
            if req.url.path == '/v1/models':
                self.checks += 1
                if self.checks == 1:
                    change_rate()
                return httpx.Response(200, json={"data":[{"id":"user-video"}]})
            return super().respond(req)

    work = deferred(monkeypatch)
    model = Model(tmp_path)
    with TestClient(app(tmp_path, model)) as c:
        prefix, plan, *_ = seed_video(c, tmp_path, 1)
        video(c)
        url = prefix + '/video-plan'
        items = [i['id'] for i in plan['items']]
        assert len(items) > 1

        def preview():
            result = c.post(url + '/preview-api', json={'selectedItemIds': items})
            assert result.is_success, result.text
            return result.json()

        body = request(plan, requestId=str(uuid4()))
        old = preview()
        assert old['firstTest']['priceFen'] == 550 and old['firstTest']['itemId'] == items[0]
        assert "video.invalid" not in json.dumps(old)
        assert c.post(url + "/queue", json=body).status_code == 409
        change_rate()
        stale = c.post(url + "/queue", json={**body, 'quoteVersion':old['quoteVersion']})
        assert stale.status_code == 409 and '重新预检' in stale.text and model.checks == 0
        update = preview()
        assert update['firstTest']['priceFen'] == 650
        mismatched = c.post(url + "/queue", json={**body,'quoteVersion':update['quoteVersion'],'testClipCount':1})
        assert mismatched.status_code == 409 and model.checks == 0
        # A second change occurs inside the simulated model availability check.
        second = c.post(url + "/queue", json={**body, 'quoteVersion':update['quoteVersion']})
        assert second.status_code == 409 and '重新预检' in second.text and model.checks == 1
        assert not work
        with connect(tmp_path/'mingyan.sqlite3') as db:
            for table in ('video_queue_receipts','api_video_requests','video_generation_jobs','video_batch_submissions'):
                assert db.execute("SELECT COUNT(*) FROM " + table).fetchone()[0] == 0
        current = preview()
        assert current['firstTest']['priceFen'] == 750
        sample = {**body,'quoteVersion':current['firstTest']['quoteVersion'],'testClipCount':1}
        response = c.post(url + "/queue", json=sample)
        assert response.is_success and len(response.json()) == 1, response.text
        assert len(work) == 1
        with connect(tmp_path/'mingyan.sqlite3') as db:
            assert db.execute("SELECT SUM(estimate_fen) FROM api_video_requests").fetchone()[0] == 750
        change_rate()
        assert c.post(url + "/queue", json=sample).json() == response.json()
        assert len(work) == 1
