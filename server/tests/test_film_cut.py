import json
import sqlite3

from fastapi.testclient import TestClient

from server.tests.test_film_h8 import Service, app, video
from server.tests.test_local_export import synthetic_media
from server.tests.test_one_click_video import request, seed_video


def setup_cut(c, root):
    base, plan, *_ = seed_video(c, root, 1)
    video(c)
    clips = c.get(base + "/film/cut").json()["clips"]
    assert len(clips) > 1
    first = c.post(base + "/video-plan/queue", json=request(plan, itemIds=clips[0]["ids"])).json()[0]
    cut = c.get(base + "/film/cut").json()
    assert cut["clips"][0]["takeId"] == first["id"]
    return base, plan, first, cut


def test_fill_then_render_once(tmp_path, synthetic_media):
    service = Service(synthetic_media)
    with TestClient(app(tmp_path, service)) as c:
        base, plan, first, cut = setup_cut(c, tmp_path)
        url = base + "/film/finish"
        opts = dict(fingerprint=cut["fingerprint"])
        assert c.post(url, json=opts).status_code == 409
        assert c.post(url, json=dict(fingerprint="outdated", acceptCharges=True)).status_code == 409
        assert len(service.created) == 1
        result = c.post(url, json=dict(**opts, acceptCharges=True))
        assert result.status_code == 200, result.text
        assert len(service.created) == len(cut["clips"])
        assert c.post(url, json=dict(**opts, acceptCharges=True)).status_code == 409
        done = c.get(base+"/film/cut").json()
        assert done["exportId"]
        export = c.get(base+"/exports").json()[0]
        assert export["status"] == "completed" and export["id"] == done["exportId"]
        assert export["clipCount"] == len(cut["clips"])
        assert c.get(export["downloadUrl"]).content[4:8] == b"ftyp"
        assert c.post(url, json=dict(fingerprint=done["fingerprint"])).json()["exportId"] == export["id"]
        assert len(service.created) == len(cut["clips"])


def test_local_only_cross_batch_and_recovery(tmp_path, synthetic_media, monkeypatch):
    from server import local_export
    service = Service(synthetic_media)
    with TestClient(app(tmp_path, service)) as c:
        base, plan, first, cut = setup_cut(c, tmp_path)
        remaining = [i for clip in cut["clips"][1:] for i in clip["ids"]]
        assert c.post(base + "/video-plan/queue", json=request(plan, itemIds=remaining)).is_success
        done = c.get(base + "/film/cut").json()
        assert all(clip["takeId"] for clip in done["clips"])
        opts = dict(fingerprint=done["fingerprint"])
        url = base + "/film/finish"
        with monkeypatch.context() as patch:
            def fail(*args):
                raise RuntimeError("simulation")
            patch.setattr(local_export, "render_clips", fail)
            assert c.post(url, json=opts).json()["local"]
            assert c.get(base + "/exports").json()[0]["status"] == "failed"
        result = c.post(url, json=opts).json()
        assert c.get(base + "/exports").json()[0]["status"] == "completed"
        assert c.post(url, json=opts).json()["exportId"] == result["exportId"]
        assert len(service.created) == len(cut["clips"])
        with sqlite3.connect(tmp_path/"mingyan.sqlite3") as db:
            db.execute("UPDATE video_generation_jobs SET prompt='changed' WHERE id=?", (first["id"],))
        assert c.post(url, json=opts).status_code == 409
        assert c.get(base+"/film/cut").json()["clips"][0]["takeId"] is None


def test_source_hold_blocks_reuse(tmp_path, synthetic_media):
    service = Service(synthetic_media)
    with TestClient(app(tmp_path, service)) as c:
        base, _, first, cut = setup_cut(c, tmp_path)
        url = base + "/film/finish"
        opts = dict(fingerprint=cut["fingerprint"], acceptCharges=True)
        with sqlite3.connect(tmp_path/"mingyan.sqlite3") as db:
            db.execute("INSERT INTO video_batch_holds VALUES (?,?,?,?)",
                       (first["batchId"], first["projectId"], "review", "now"))
        assert c.post(url, json=opts).status_code == 409
        assert c.get(base + "/film/cut").json()["clips"][0]["takeId"] is None
        assert len(service.created) == 1


def test_changed_quote_and_unknown_receipt_never_charge(tmp_path, synthetic_media):
    service = Service(synthetic_media)
    with TestClient(app(tmp_path, service)) as c:
        base, _, first, cut = setup_cut(c, tmp_path)
        url = base + "/film/finish"
        config = tmp_path/"video-catalog.json"
        catalog = json.loads(config.read_text(encoding='utf-8'))
        catalog["models"][0]["perClipFen"] += 1
        config.write_text(json.dumps(catalog), encoding='utf-8')
        assert c.post(url, json=dict(fingerprint=cut["fingerprint"], acceptCharges=True)).status_code == 409
        with sqlite3.connect(tmp_path/"mingyan.sqlite3") as db:
            db.execute("UPDATE video_generation_jobs SET status='failed',plan_item_id=? WHERE id=?",
                       ("+".join(cut["clips"][1]["ids"]), first["id"]))
            db.execute("UPDATE api_video_requests SET pending=1 WHERE job_id=?", (first["id"],))
        assert c.get(base + "/film/cut").json()["retryBatch"] == first["batchId"]
        assert len(service.created) == 1
