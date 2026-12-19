"""The preview may only queue a bounded prefix of the requested episode."""
import hashlib
import json
import sqlite3
from uuid import uuid4

import httpx
from fastapi.testclient import TestClient

from server.app import VideoQueueRequest
from server.tests.test_film_h8 import app, video
from server.tests.test_one_click_video import VideoModel, app_for, deferred, request, seed_video
from server.video_submission import queue_digest


def test_reopening_keeps_exact_selection_and_identifies_unedited_legacy_only(tmp_path):
    model = VideoModel(tmp_path)
    with TestClient(app_for(tmp_path, model)) as c:
        prefix, plan, *_ = seed_video(c, tmp_path, 3)
        calls = list(model.network)
        url = prefix + "/video-plan"
        assert plan["legacyEpisodeNumbers"] == [1, 2, 3]
        with sqlite3.connect(tmp_path / "mingyan.sqlite3") as db:
            db.execute("UPDATE project_storyboards SET payload=json_set(payload,'$.manuallyEdited',json('true')) WHERE episode_number=2")
            db.execute("UPDATE project_storyboards SET payload=json_set(payload,'$.directorSkill',json(?)) WHERE episode_number=3",
                       (json.dumps(dict(id="h8", name="fixture")),))
        ids = [f"e2-g{n}" for n in range(1, 5)]
        saved = c.post(url, json=dict(itemIds=ids)).json()
        assert saved["current"] and saved["selectedItemIds"] == ids
        assert saved["legacyEpisodeNumbers"] == [1]
        assert c.get(url).json() == saved
        with sqlite3.connect(tmp_path / "mingyan.sqlite3") as db:
            db.execute("UPDATE video_production_plans SET payload=json_set(payload,'$.selectedItemIds[0]','e8-g1')")
        stale = c.get(url).json()
        assert not stale["current"] and stale["confirmedAt"] == saved["confirmedAt"]
        assert model.network == calls


def test_invalid_episode_preview_never_expands_or_bypasses_hold(tmp_path, monkeypatch):
    work = deferred(monkeypatch)
    model = VideoModel(tmp_path)
    with TestClient(app_for(tmp_path, model)) as c:
        prefix, plan, *_ = seed_video(c, tmp_path, 3)
        calls = list(model.network)
        url = prefix + "/video-plan/queue"
        body = request(plan, testEpisodeNumber=2, testClipCount=2, expectedScopeIds=["e2-g1","e2-g2"],
                       expectedPlanUpdatedAt=None)
        for change in (dict(testClipCount=0), dict(testEpisodeNumber=1), dict(testEpisodeNumber=99),
                       dict(expectedScopeIds=None), dict(expectedScopeIds=["e2-g1","e3-g1"]),
                       dict(testEpisodeNumber=True), dict(itemIds=["e2-g1","e2-g2"]),
                       dict(replaceRejectedBatch="held"), dict(expectedPlanUpdatedAt="old")):
            assert c.post(url, json={**body, **change}).status_code in (409,422)
        missing = dict(body)
        del missing["expectedPlanUpdatedAt"]
        assert c.post(url, json=missing).status_code == 422
        # H3 still requires a completed previous episode.
        denied = c.post(url, json=body)
        assert denied.status_code == 409 and "前序" in denied.text
        assert model.network == calls and not work
        assert c.get(prefix + "/video-plan").json() == plan


def test_episode_preview_matches_quote_preserves_plan_and_recovers_receipt(tmp_path, monkeypatch):
    class Model(VideoModel):
        def respond(self, req):
            if req.url.path == "/v1/models":
                return httpx.Response(200, json={"data":[{"id":"user-video"}]})
            return super().respond(req)

    work = deferred(monkeypatch)
    model = Model(tmp_path)
    with TestClient(app(tmp_path, model)) as c:
        prefix, plan, *_ = seed_video(c, tmp_path, 3)
        video(c)
        url = prefix + "/video-plan"
        ids = [f"e2-g{n}" for n in range(1,5)]
        refs = {i["id"]:{r["assetId"]:r["imageId"] for r in i["assetReferences"]}
                for i in plan["items"] if i["id"] in ids}
        saved = c.post(url, json=dict(itemIds=ids, referenceImageIds=refs)).json()
        def preview(chosen):
            return c.post(url+"/preview-api", json=dict(selectedItemIds=chosen)).json()["firstTest"]
        preview2 = preview(ids)
        assert preview2["itemId"] == ids[0]
        key = str(uuid4())
        body = request(plan, requestId=key, testClipCount=1, testEpisodeNumber=2,
                       expectedScopeIds=ids[:1], expectedPlanUpdatedAt=saved["confirmedAt"],
                       referenceImageIds={ids[0]:refs[ids[0]]}, quoteVersion=preview2["quoteVersion"])
        bad = c.post(url+"/queue", json={**body,"quoteVersion":preview(["e1-g1"])["quoteVersion"]})
        assert bad.status_code == 409 and not work
        queued = c.post(url+"/queue", json=body)
        assert queued.is_success, queued.text
        assert len(queued.json()) == len(work) == 1
        assert c.get(url+"/receipts/"+key).json() == dict(state="accepted", count=1)
        assert c.post(url+"/queue", json=body).json() == queued.json() and len(work) == 1
        for change in [dict(testEpisodeNumber=1),dict(testEpisodeNumber=None)]:
            assert c.post(url+"/queue", json={**body,**change}).status_code == 409
        assert c.get(url).json() == saved
        with sqlite3.connect(tmp_path / "mingyan.sqlite3") as db:
            assert db.execute("SELECT plan_item_id FROM video_generation_jobs").fetchall() == [(ids[0],)]
            assert db.execute("SELECT SUM(estimate_fen) FROM api_video_requests").fetchone()[0] == preview2["priceFen"]
        assert not model.prompts and not model.compilations


def test_old_receipt_hash_unchanged():
    req = VideoQueueRequest(autoPrepare=True, storyboardUpdatedAt="a", assetLibraryUpdatedAt="b",
                            expectedPlanUpdatedAt=None, expectedScopeIds=["e1-g1"], testClipCount=1)
    before = req.model_dump(mode="json", exclude={"requestId", "testEpisodeNumber"})
    assert queue_digest(req) == hashlib.sha256(json.dumps(before,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
