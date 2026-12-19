"""Temporary SQLite profiles, no real services."""
from concurrent.futures import ThreadPoolExecutor
import json
import sqlite3
from uuid import uuid4

from fastapi.testclient import TestClient

from server.tests.test_director import app_for, VideoModel, setup, post
from server.tests.test_local_export import app


def test_parallel_project_retry_restart_and_recycle(tmp_path):
    key = str(uuid4())
    request = dict(creationId=key, name=" 新建测试 ", description=" 测试文本 ")
    with TestClient(app(tmp_path)) as c:
        with ThreadPoolExecutor(max_workers=6) as pool:
            attempts = list(pool.map(lambda _: c.post("/api/projects", json=request), range(12)))
        assert all(r.status_code == 201 and r.json() == attempts[0].json() for r in attempts)
        assert attempts[0].json()["id"] == key
        assert len(c.get("/api/projects").json()) == 1
        assert c.post("/api/projects", json=dict(request, description="不可覆盖")).status_code == 409
        assert c.post("/api/projects", json=dict(request, creationId="invalid")).status_code == 422
        assert c.patch("/api/projects/" + key + "/stage", json={"stage": "script"}).is_success
    with TestClient(app(tmp_path)) as c:
        retry = c.post("/api/projects", json=request)
        assert retry.status_code == 201 and retry.json()["stage"] == "script"
        assert c.delete("/api/projects/" + key).is_success
        assert c.post("/api/projects", json=request).status_code == 409
        assert c.get("/api/projects").json() == []
        assert c.post("/api/project-trash/" + key + "/restore").is_success
        assert c.post("/api/projects", json=request).json() == retry.json()
        another = c.post("/api/projects", json=dict(request, creationId=str(uuid4())))
        assert another.json()["id"] != key
        assert len(c.get("/api/projects").json()) == 2


def test_picker_only_reports_requested_active_progress_and_rechecks_media(tmp_path):
    model = VideoModel(tmp_path)
    with TestClient(app_for(tmp_path, model)) as c:
        url, plan = setup(c, tmp_path)
        pid = url.split("/")[3]
        other, hidden, removed = [c.post("/api/projects", json={"name": name}).json()["id"]
                                  for name in ("空白", "其他项目", "已删除")]
        assert c.delete("/api/projects/" + removed).is_success
        route = "/api/director/progress"
        assert c.get(route).status_code == 422
        assert c.get(route, params={"ids": [pid] * 13}).status_code == 422
        assert c.get(route, params={"ids": ["../" + pid]}).status_code == 422

        def progress():
            r = c.get(route, params={"ids": [pid, other, pid, removed, str(uuid4())]})
            assert r.status_code == 200 and "no-store" in r.headers["cache-control"]
            assert set(r.json()) == {pid, other} and hidden not in r.text
            assert "私密" not in r.text and "值班员" not in r.text
            assert r.json()[other] == dict(current=0, started=False, recheck=False)
            return r.json()[pid]

        model.network.clear()
        assert progress() == dict(current=0, started=False, recheck=False)
        for index in range(4):
            assert post(c, url, note="私密记录").is_success
            assert progress() == dict(current=index + 1, started=True, recheck=False)
        assert post(c, url, "original").is_success and post(c, url).is_success
        assert progress() == dict(current=5, started=True, recheck=False)
        # Identical preview requests must not invalidate the five approvals.
        before = c.get(url).json()
        assert c.post(url[:-9] + "/analysis", json={}).is_success
        assert c.get(url).json() == before
        assert progress() == dict(current=5, started=True, recheck=False)
        ref = plan["items"][0]["assetReferences"][0]
        path = tmp_path / "generated" / pid / ref["assetId"] / (ref["imageId"] + ".png")
        raw = path.read_bytes()
        path.write_bytes(b"")
        assert progress() == dict(current=3, started=True, recheck=True)
        path.write_bytes(raw)
        assert progress()["current"] == 5
        with sqlite3.connect(tmp_path / "mingyan.sqlite3") as db:
            row = db.execute("SELECT revision,payload FROM director_reviews").fetchone()
            assert json.loads(row[1])["notes"]["3"] == "私密记录"
            db.execute("UPDATE director_reviews SET payload='broken' WHERE project_id=?", (pid,))
        assert progress() is None
        assert not model.network


def test_analysis_retry_does_not_revoke_approval_or_overwrite_newer_scope(tmp_path):
    with TestClient(app(tmp_path)) as c:
        pid = c.post("/api/projects", json={"name": "范围"}).json()["id"]
        url = "/api/projects/" + pid
        source = {"title": "小说", "content": "".join(f"第{i}章\n林安说道，雨停了。\n" for i in range(1,13))}
        stamp = c.put(url + "/source", json=source).json()["updatedAt"]
        params = dict(expectedSourceUpdatedAt=stamp, expectedAnalysisUpdatedAt="")
        def analyze(**kw):
            return c.post(url + "/analysis", json={**params, **kw})
        with ThreadPoolExecutor(max_workers=4) as pool:
            attempts = list(pool.map(lambda _: analyze(), range(6)))
        first = attempts[0].json()
        assert first["coverage"]["chapterEnd"] == 10
        assert all(r.status_code == 200 and r.json() == first for r in attempts)
        assert analyze(startChapter=11).status_code == 409
        params["expectedAnalysisUpdatedAt"] = first["updatedAt"]
        second = analyze(startChapter=11).json()
        assert second["coverage"]["processedChapters"] == 2
        assert analyze(startChapter=11).json() == second
        assert analyze().status_code == 409
        assert analyze(startChapter=13).status_code == 422
        assert c.put(url + "/source", json={**source, "title":"另一本"}).is_success
        assert analyze(startChapter=11).status_code == 409
        assert c.get(url + "/analysis").json() == second


def test_source_change_during_index_is_detected_without_holding_write_lock(tmp_path, monkeypatch):
    import importlib
    module = importlib.import_module("server.app")
    original = module.analyze_story
    with TestClient(app(tmp_path)) as c:
        url = "/api/projects/" + c.post("/api/projects", json={"name": "解析期间"}).json()["id"]
        source = dict(title="小说", content="第一章\n林安说道，雨停了。")
        assert c.put(url + "/source", json=source).is_success

        def concurrent(*args):
            data = original(*args)
            assert c.put(url + "/source", json={**source, "content":"第一章\n林安说道，天亮了。"}).is_success
            return data

        monkeypatch.setattr(module, "analyze_story", concurrent)
        assert c.post(url + "/analysis", json={}).status_code == 409
        assert c.get(url + "/analysis").json() is None
