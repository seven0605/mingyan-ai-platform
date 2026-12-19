"""Three synthetic episodes with multiple states and an unavailable historical image."""
import json
import sqlite3
from uuid import uuid4
from fastapi.testclient import TestClient
from server.tests.test_one_click_video import VideoModel, app_for, seed_video, PNG
from server.tests.test_director import post


def inspection_fixture(c, root):
    prefix, _, state, lib = seed_video(c, root, 3)
    c.post(prefix+"/analysis", json={}).raise_for_status()
    pid = prefix.split("/")[-1]
    hero, _, prop = lib["items"]
    aid = hero["id"]
    image = hero["referenceImages"][0]
    folder = root/"generated"/pid/aid
    variant, lost = str(uuid4()), str(uuid4())
    for key, label in ((variant,"雨夜"), (lost,"晨雾")):
        hero["referenceImages"].append(dict(image, role="state", stateLabel=label, id=key,
            url=f"{prefix}/assets/{aid}/images/{key}"))
    (folder/f"{variant}.png").write_bytes(PNG)
    with sqlite3.connect(root/"mingyan.sqlite3") as db:
        db.execute("UPDATE project_assets SET payload=? WHERE project_id=?", (json.dumps(lib),pid))
        for asset, chapter, key in [(hero,4,image["id"]), (hero,4,variant), (prop,8,"")]:
            source = dict(sources=[dict(chapter=f"第{chapter}章 来信")])
            choice = dict(assetId=asset["id"], imageId=key)
            db.execute("INSERT INTO project_batch_asset_observations VALUES(?,?,?,?,?,?,?)",
                (state["runId"],str(uuid4()),asset["kind"],asset["name"],"状态",
                 json.dumps(source),json.dumps(choice)))
    for _ in range(4):
        post(c,prefix+"/director").raise_for_status()
    post(c,prefix+"/director","original").raise_for_status()
    post(c,prefix+"/director").raise_for_status()
    assert c.get(prefix+"/director").json()["current"] == 5
    return prefix, aid, variant, lost


def test_status_is_read_only_unavailable_version_never_substituted(tmp_path):
    model = VideoModel(tmp_path)
    with TestClient(app_for(tmp_path,model)) as c:
        prefix, aid, variant, lost = inspection_fixture(c,tmp_path)
        url = prefix+"/video-plan"
        calls = list(model.network)
        plan = c.get(url).json()
        assert plan["unavailableImages"] == {aid:{lost:"参考图文件丢失"}}
        assert not plan["current"] and not plan["confirmedAt"]
        assert len([i for i in plan["items"] if not i["ready"]]) == 4
        pending = [i["id"] for i in plan["items"] if any(r["requiresStateSelection"] for r in i["assetReferences"])]
        assert pending == ["e2-g1","e2-g2","e2-g3","e2-g4"]
        assert c.post(url,json=dict(itemIds=pending)).status_code == 409
        body = dict(itemIds=pending, referenceImageIds={k:{aid:lost} for k in pending})
        assert c.post(url,json=body).status_code == 409
        assert c.get(url).json() == plan
        body["referenceImageIds"] = {k:{aid:variant} for k in pending}
        saved = c.post(url,json=body).json()
        assert saved["current"] and saved["selectedItemIds"] == pending
        assert saved["referenceImageIds"] == body["referenceImageIds"]
        file = tmp_path/"generated"/prefix.split("/")[-1]/aid/(variant+".png")
        file.rename(file.with_suffix(".fixture"))
        stale = c.get(url).json()
        assert set(stale["unavailableImages"][aid]) == {variant,lost}
        assert stale["referenceImageIds"] == saved["referenceImageIds"]
        assert c.post(url,json=body).status_code == 409
        assert c.get(url).json()["confirmedAt"] == saved["confirmedAt"]
        assert model.network == calls


def test_missing_bound_master_does_not_block_unrelated_choices(tmp_path):
    model = VideoModel(tmp_path)
    with TestClient(app_for(tmp_path,model)) as c:
        prefix, aid, variant, lost = inspection_fixture(c,tmp_path)
        url = prefix+"/video-plan"
        calls = list(model.network)
        folder = tmp_path/"generated"/prefix.split("/")[-1]/aid
        active, bound = str(uuid4()), str(uuid4())
        with sqlite3.connect(tmp_path/"mingyan.sqlite3") as db:
            lib=json.loads(db.execute("SELECT payload FROM project_assets").fetchone()[0])
            asset=lib["items"][0]
            asset["referenceImages"][1]["identityReferenceImageId"] = bound
            asset.update(identityMasterId=active,identityMasters=[
                dict(id=key,sourceImageId=variant,url=f"{prefix}/assets/{aid}/identity-masters/{key}",
                     createdAt="2026-01-01T00:00:00Z") for key in [active,bound]])
            (folder/f"identity-{active}.png").write_bytes(PNG)
            db.execute("UPDATE project_assets SET payload=?", (json.dumps(lib),))
        plan=c.get(url).json()
        assert plan["unavailableImages"][aid][variant] == "绑定的身份母版丢失"
        assert plan["items"][0]["ready"]
        assert c.post(url,json=dict(itemIds=["e1-g1"])).is_success
        (folder/f"identity-{bound}.png").write_bytes(PNG)
        assert c.get(url).json()["unavailableImages"] == {aid:{lost:"参考图文件丢失"}}
        assert model.network == calls
