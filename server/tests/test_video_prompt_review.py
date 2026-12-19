"""Isolated API preview. No remote providers or live projects."""
import json
import sqlite3
from uuid import uuid4

import httpx
from fastapi.testclient import TestClient

from server.app import compile_api_clip, VideoProductionPlanItem
from server.happywan import Profile
from server.tests.test_film_h8 import app, video
from server.tests.test_one_click_video import VideoModel, PNG, deferred, request, seed_video


class PreviewModel(VideoModel):
    def respond(self, req):
        if req.url.path == "/v1/models":
            self.network.append(req.url.path)
            return httpx.Response(200, json={"data":[{"id":"user-video"}]})
        return super().respond(req)


def seed_prompts(c, root):
    prefix, _, _, lib = seed_video(c, root, 3)
    video(c)
    pid = prefix.split("/")[-1]
    hero = lib["items"][0]
    directory = root / "generated" / pid / hero["id"]
    mid, vid = str(uuid4()), str(uuid4())
    (directory / ("identity-"+mid+".png")).write_bytes(PNG)
    (directory / (vid+".png")).write_bytes(PNG)
    hero.update(identityMasterId=mid, identityMasters=[dict(
        id=mid, sourceImageId=hero["primaryReferenceImageId"], createdAt="2026-01-01T00:00:00Z",
        url=prefix+"/assets/"+hero["id"]+"/identity-masters/"+mid)])
    hero["referenceImages"].append(dict(hero["referenceImages"][0], id=vid,
        url=prefix+"/assets/"+hero["id"]+"/images/"+vid, role="state", stateLabel="雨夜"))
    for item in lib["items"]:
        item.update(description="服装细节", visualAnchor="灰色外衣")
    with sqlite3.connect(root/"mingyan.sqlite3") as db:
        db.execute("UPDATE project_assets SET payload=?", (json.dumps(lib),))
        for ep, payload in db.execute("SELECT episode_number,payload FROM project_storyboards WHERE episode_number<3").fetchall():
            board = json.loads(payload)
            board["directorSkill"] = dict(name="车站纪实", id="local-fixture", version="v1", builtin=False)
            for g in board["groups"]:
                g["videoPrompt"] = f"第{ep}集镜头{g['index']} · 雨水落在站台，焦点从车窗移向信件。\n只听脚步声。"
            db.execute("UPDATE project_storyboards SET payload=? WHERE episode_number=?", (json.dumps(board),ep))
    third = c.get(prefix+"/storyboards").json()[-1]
    third["groups"][0]["videoPrompt"] = "保留我的第一组手写版本。\n慢推值班员手中的信件。"
    third.update(expectedUpdatedAt=third["updatedAt"], editedPromptIndices=[2,3,4])
    saved = c.put(prefix+"/storyboards/3", json=third)
    assert saved.is_success and saved.json()["editedPromptIndices"] == [1], saved.text
    edit = saved.json()
    edit["groups"][1]["purpose"] = "只改目的"
    edit["expectedUpdatedAt"] = edit["updatedAt"]
    edit["editedPromptIndices"] = []
    assert c.put(prefix+"/storyboards/3", json=edit).json()["editedPromptIndices"] == [1]
    c.post(prefix+"/assets/extract").raise_for_status()
    return prefix, hero["id"], vid


def test_prompt_and_material_slots_exactly_match_job_and_test(tmp_path, monkeypatch):
    work = deferred(monkeypatch)
    model = PreviewModel(tmp_path)
    with TestClient(app(tmp_path,model)) as c:
        prefix, aid, vid = seed_prompts(c,tmp_path)
        url = prefix+"/video-plan"
        plan = c.get(url).json()
        before = list(model.network)
        ids = [f"e2-g{n}" for n in range(1,5)]
        refs = {ids[0]:{aid:vid}}
        resp = c.post(url+"/preview-api", json=dict(selectedItemIds=ids,referenceImageIds=refs))
        assert resp.is_success, resp.text
        preview = resp.json()
        main, last = preview["clips"]
        test = preview["firstTest"]
        assert main["ids"] == ids[:3] and last["ids"] == ids[3:] and test["ids"] == ids[:1]
        assert main["seconds"] == 45 and test["seconds"] == 15
        assert test["slots"][0]["label"]=="身份母版" and test["slots"][1]["label"]=="V2 · 雨夜"
        assert main["slots"][1]["ids"] == ids[:1]
        assert main["slots"][0]["image"] == dict(reference=0,option=1,master=True)
        assert main["slots"][1]["image"] == dict(reference=0,option=1,master=False)
        assert main["slots"][-1]["image"] == dict(reference=0,option=0,master=False)
        for n, key in enumerate(ids):
            raw = plan["promptSources"][key]
            assert raw["skill"] == "车站纪实" and not raw["local"]
            assert test["prompt"].count(raw["text"]) == int(n == 0)
            assert (main["prompt"]+last["prompt"]).count(raw["text"]) == 1
        for private in [aid,vid,prefix,"video.invalid","local-fixture","logicalId","assetId","imageId"]:
            assert private not in resp.text
        assert model.network == before and not work
        body = request(plan, itemIds=ids, referenceImageIds=refs, requestId=str(uuid4()),
                       expectedScopeIds=ids, quoteVersion=preview["quoteVersion"])
        result = c.post(url+"/queue",json=body)
        assert result.is_success and len(work)==1, result.text
        with sqlite3.connect(tmp_path/"mingyan.sqlite3") as db:
            jobs = db.execute("SELECT prompt,seconds,reference_assets FROM video_generation_jobs ORDER BY rowid").fetchall()
            for clip, (prompt, seconds, stored) in zip(preview["clips"],jobs,strict=True):
                assert clip["prompt"] == prompt and clip["seconds"] == seconds
                for n,(slot, ref) in enumerate(zip(clip["slots"],json.loads(stored),strict=True),1):
                    assert slot["slot"] == f"@图片{n}" and slot["name"] == ref["name"] and slot["ids"] == ref["itemIds"]


def test_hand_edits_and_audio_labels_are_scoped_and_private(tmp_path):
    model = PreviewModel(tmp_path)
    with TestClient(app(tmp_path,model)) as c:
        prefix, *_ = seed_prompts(c,tmp_path)
        plan = c.get(prefix+"/video-plan").json()
        ids = ["e3-g1","e3-g2"]
        clip = c.post(prefix+"/video-plan/preview-api",json=dict(selectedItemIds=ids)).json()["clips"][0]
        assert clip["prompt"].count(plan["promptSources"][ids[0]]["text"]) == 1
        assert "镜头节拍" not in clip["prompt"]
        assert [i["id"] for i in plan["items"] if i.get("manualPrompt")] == ids[:1]
        item = VideoProductionPlanItem.model_validate(plan["items"][0])
        profile = Profile(baseUrl="https://video.invalid",model="user-video",template="苏沐 H8",
                          minSeconds=4,maxSeconds=45,maxImages=45,perSecondFen=0,perClipFen=550)
        group = {(1,1):dict(videoPrompt=plan["promptSources"][item.id]["text"])}
        track = dict(speaker="值班员", episode=1, scene=item.sceneIndex, id="private-line", key="private-audio")
        compiled, refs = compile_api_clip([item],group,profile,[track,dict(track,speaker="旁白")])
        assert [r["slot"] for r in compiled["slots"][-2:]] == ["@音频1","@音频2"]
        assert "private-" not in json.dumps(compiled)
        assert refs[-1]["imageId"] == "private-audio"


def test_preview_and_queue_refuse_stale_text_even_with_same_timestamp(tmp_path,monkeypatch):
    model = PreviewModel(tmp_path)
    work = deferred(monkeypatch)
    with TestClient(app(tmp_path,model)) as c:
        prefix, aid, _ = seed_prompts(c,tmp_path)
        url = prefix+"/video-plan"
        plan = c.get(url).json()
        before = list(model.network)
        first = "e1-g1"
        body = dict(selectedItemIds=[first])
        for invalid in (dict(storyboardUpdatedAt="old"), dict(assetLibraryUpdatedAt="old"),
                        dict(referenceImageIds={first:{aid:"missing"}})):
            assert c.post(url+"/preview-api",json={**body,**invalid}).status_code == 409
        old = c.post(url+"/preview-api",json=body).json()
        with sqlite3.connect(tmp_path/"mingyan.sqlite3") as db:
            db.execute("UPDATE project_storyboards SET payload=json_set(payload,'$.groups[0].videoPrompt','新版本') WHERE episode_number=1")
        changed = c.post(url+"/preview-api",json=body).json()
        assert old["quoteVersion"] != changed["quoteVersion"]
        result = c.post(url+"/queue",json=request(plan,itemIds=[first],quoteVersion=old["quoteVersion"]))
        assert result.status_code == 409 and "重新预检" in result.text
        assert model.network == before and not work
