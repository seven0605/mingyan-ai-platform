"""Asset diagnostics share the exact image decision used at the director checkpoint."""
import base64
import json
import sqlite3
from uuid import uuid4

from fastapi.testclient import TestClient
from server.tests.test_director import VideoModel, app_for, setup, post
from server.tests.test_asset_automation import PNG


def image_path(root, pid, item):
    return root/"generated"/pid/item["id"]/(item["primaryReferenceImageId"]+".png")


def test_status_identifies_changed_missing_and_unmade_even_with_same_name(tmp_path):
    model = VideoModel(tmp_path)
    with TestClient(app_for(tmp_path, model)) as c:
        url, _ = setup(c, tmp_path)
        for _ in range(4):
            assert post(c, url).is_success
        before = c.get(url).json()
        calls = list(model.network)
        with sqlite3.connect(tmp_path/"mingyan.sqlite3") as db:
            data = json.loads(db.execute("SELECT payload FROM project_assets").fetchone()[0])
            one, two, three = data["items"][:3]
            one["name"] = two["name"] = three["name"]
            pid = url.split("/")[-2]
            image_path(tmp_path,pid,one).write_bytes(PNG+b"different")
            image_path(tmp_path,pid,two).unlink()
            three.update(referenceImages=[], primaryReferenceImageId=None)
            db.execute("UPDATE project_assets SET payload=?", (json.dumps(data),))
        after = c.get(url).json()
        assert after["current"] == 3 and after["revision"] == before["revision"]
        step = after["steps"][3]
        assert step["imageChecks"] == [
            dict(assetId=item["id"], primary=status, master="none")
            for item, status in [(one,"changed"), (two,"missing"), (three,"none")]
        ]
        assert not step["ready"] and post(c,url).status_code == 409
        assert model.network == calls


def test_bound_master_has_priority_over_latest_and_can_recover(tmp_path):
    with TestClient(app_for(tmp_path, VideoModel(tmp_path))) as c:
        url, _ = setup(c,tmp_path)
        with sqlite3.connect(tmp_path/"mingyan.sqlite3") as db:
            data = json.loads(db.execute("SELECT payload FROM project_assets").fetchone()[0])
            hero = data["items"][0]
            old, new = str(uuid4()), str(uuid4())
            folder = image_path(tmp_path,url.split("/")[-2],hero).parent
            (folder/f"identity-{new}.png").write_bytes(PNG)
            image = hero["referenceImages"][0]
            image["identityReferenceImageId"] = old
            hero.update(identityMasterId=new, identityMasters=[
                dict(id=k,sourceImageId=image["id"],url="/test",createdAt=image["createdAt"]) for k in [old,new]])
            db.execute("UPDATE project_assets SET payload=?", (json.dumps(data),))
        missing = c.get(url).json()["steps"][3]
        assert not missing["ready"]
        assert missing["imageChecks"][0] == dict(assetId=hero["id"], primary="ok", masterId=old, master="missing")
        assert c.put(image["url"]+"/primary").status_code == 409
        path = folder/f"identity-{old}.png"
        path.write_bytes(PNG)
        for _ in range(4):
            assert post(c,url).is_success
        path.write_bytes(PNG+b"change")
        state = c.get(url).json()
        assert state["current"] == 3 and state["steps"][3]["ready"]
        assert state["steps"][3]["imageChecks"][0]["master"] == "changed"
        path.write_bytes(PNG)
        assert c.get(url).json()["current"] == 4


def test_reject_old_edits_and_missing_primary_without_orphaning_files(tmp_path):
    with TestClient(app_for(tmp_path, VideoModel(tmp_path))) as c:
        url, _ = setup(c,tmp_path)
        base = url[:-9]+"/assets"
        lib = c.get(base).json()
        hero = lib["items"][0]
        image = hero["referenceImages"][0]
        path = image_path(tmp_path,url.split("/")[-2],hero)
        params = dict(expectedUpdatedAt=lib["updatedAt"])
        for item in lib["items"]:
            item.update(status="draft",description="手改保留")
        res = c.put(base, params=params, json=lib)
        assert res.is_success, res.text
        new = res.json()
        assert new["updatedAt"] != params["expectedUpdatedAt"]
        hero["description"] = "不该覆盖"
        assert c.put(base, params=params, json=lib).status_code == 409
        assert c.put(image["url"]+"/primary", params=params).status_code == 409
        master = dict(sourceImageId=image["id"], imageData="data:image/png;base64,"+base64.b64encode(PNG).decode())
        assert c.post(base+"/"+hero["id"]+"/identity-masters", params=params, json=master).status_code == 409
        assert not list(path.parent.glob("identity-*"))
        path.unlink()
        assert c.put(image["url"]+"/primary").status_code == 409
        assert c.post(base+"/"+hero["id"]+"/identity-masters", json=master).status_code == 409
        assert c.get(base).json() == new


def test_history_check_only_on_demand_and_never_invalidates_review(tmp_path):
    with TestClient(app_for(tmp_path, VideoModel(tmp_path))) as c:
        url, _ = setup(c,tmp_path)
        for _ in range(4):
            assert post(c,url).is_success
        before = c.get(url).json()
        key = str(uuid4())
        with sqlite3.connect(tmp_path/"mingyan.sqlite3") as db:
            data = json.loads(db.execute("SELECT payload FROM project_assets").fetchone()[0])
            images = data["items"][0]["referenceImages"]
            images.append(dict(images[0],id=key))
            db.execute("UPDATE project_assets SET payload=?", (json.dumps(data),))
        assert c.get(url).json() == before
        expanded = c.get(url, params=dict(inspectImages=True)).json()
        assert expanded["current"] == 4
        assert expanded["steps"][3]["imageChecks"][0]["missingHistory"] == [key]
        assert expanded["steps"][3]["version"] == before["steps"][3]["version"]
