"""One embedded card should never round-trip the rest of an older library."""
from copy import deepcopy
import json
import sqlite3
from uuid import uuid4

from fastapi.testclient import TestClient
from server.tests.test_one_click_video import VideoModel, app_for, seed_video


def prepare(c, root):
    prefix, plan, _, _ = seed_video(c, root, 2)
    with sqlite3.connect(root/"mingyan.sqlite3") as db:
        library = json.loads(db.execute("SELECT payload FROM project_assets").fetchone()[0])
        hero = library["items"][0]
        # A same-named, incomplete card and unknown legacy metadata must survive.
        library["legacy"] = {"keep":42}
        hero["legacyNotes"] = ["旧备注"]
        library["items"].append(dict(id=str(uuid4()),name=hero["name"],kind="character",
                                     status="confirmed",extraVersion=9))
        db.execute("UPDATE project_assets SET payload=?", (json.dumps(library),))
    card = c.get(prefix+"/assets").json()["items"][0]
    request = {k:card[k] for k in ("description","visualAnchor","continuityNotes","referencePrompt",
                                   "promptStandardSignature","status")}
    request.update(expectedName=hero["name"], expectedKind=hero["kind"], episodeNumber=1,
                   contentVersion=plan["episodeVersions"]["1"],
                   expectedUpdatedAt=plan["assetLibraryUpdatedAt"],continuityNotes="雨夜保持衣领位置。")
    return prefix+"/assets/"+hero["id"]+"/video-card", request, library


def saved(root):
    with sqlite3.connect(root/"mingyan.sqlite3") as db:
        return json.loads(db.execute("SELECT payload FROM project_assets").fetchone()[0])


def test_only_targeted_text_changes_and_a_stale_tab_cannot_overwrite(tmp_path):
    model = VideoModel(tmp_path)
    with TestClient(app_for(tmp_path,model)) as c:
        url, body, library = prepare(c,tmp_path)
        calls = list(model.network)
        before = deepcopy(library)
        response = c.put(url,json=body)
        assert response.status_code == 200, response.text
        assert response.json()["updatedAt"] != body["expectedUpdatedAt"]
        before["items"][0].update(continuityNotes=body["continuityNotes"],confirmationSource="manual")
        assert saved(tmp_path) == before
        assert c.put(url,json=dict(body,continuityNotes="其他标签页")).status_code == 409
        assert saved(tmp_path) == before and model.network == calls


def test_rejects_foreign_fields_missing_or_ambiguous_targets_and_stale_board(tmp_path):
    model = VideoModel(tmp_path)
    with TestClient(app_for(tmp_path,model)) as c:
        url, body, library = prepare(c,tmp_path)
        calls = list(model.network)
        for extra, status in [
            (dict(referenceImages=[]),422), (dict(identityMasterId="other"),422),
            (dict(visualAnchor=" "),422), (dict(expectedName="同名"),409),
            (dict(expectedKind="prop"),409), (dict(episodeNumber=2),409),
            (dict(contentVersion="f"*64),409),
        ]:
            assert c.put(url,json={**body,**extra}).status_code == status
        assert saved(tmp_path) == library
        library["items"].append(deepcopy(library["items"][0]))
        with sqlite3.connect(tmp_path/"mingyan.sqlite3") as db:
            db.execute("UPDATE project_assets SET payload=?", (json.dumps(library),))
        assert c.put(url,json=body).status_code == 409
        assert saved(tmp_path) == library and model.network == calls
