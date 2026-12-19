"""Video inspection should be able to point to the asset, even with no usable photo."""
import json
import sqlite3
from uuid import uuid4

from fastapi.testclient import TestClient
from server.tests.test_one_click_video import VideoModel, app_for, seed_video
from server.tests.test_video_inspection import inspection_fixture


def test_issue_uses_bound_id_for_identical_names_and_missing_images(tmp_path):
    model = VideoModel(tmp_path)
    with TestClient(app_for(tmp_path, model)) as c:
        prefix, plan, _, library = seed_video(c, tmp_path, 1)
        assert plan["assetIssues"] == {}
        calls = list(model.network)
        name = library["items"][0]["name"]
        copies = [dict(id=str(uuid4()), name=name, kind="character", status=status)
                  for status in ("draft", "draft", "confirmed")]
        library["items"].extend(copies)
        with sqlite3.connect(tmp_path/"mingyan.sqlite3") as db:
            db.execute("UPDATE project_assets SET payload=?", (json.dumps(library),))
        url = prefix+"/video-plan"
        checked = c.get(url).json()
        for item in checked["items"]:
            issues = checked["assetIssues"][item["id"]]
            assert [issue["assetId"] for issue in issues] == [a["id"] for a in copies]
            assert [issue["code"] for issue in issues] == ["unconfirmed", "unconfirmed", "noImage"]
            assert all(issue["message"] in item["blockingReasons"] for issue in issues)
            assert all(set(issue) == {"assetId", "name", "kind", "code", "message"} for issue in issues)
            assert sum(r["name"] == name for r in item["assetReferences"]) == 1
            assert not item["ready"] and "assetIssues" not in item
        assert c.post(url, json={"itemIds":["e1-g1"]}).status_code == 409
        assert c.get(url).json() == checked
        assert model.network == calls


def test_status_and_bound_file_issues_keep_distinct_shot_scope(tmp_path):
    model = VideoModel(tmp_path)
    with TestClient(app_for(tmp_path, model)) as c:
        prefix, aid, _, _ = inspection_fixture(c, tmp_path)
        calls = list(model.network)
        url = prefix+"/video-plan"
        original = c.get(url).json()
        issues = original["assetIssues"]
        assert set(issues) == {f"e3-g{i}" for i in range(1,5)}
        assert all(len(rows) == 1 and rows[0]["kind"] == "prop" and rows[0]["code"] == "noState"
                   for rows in issues.values())
        primary = next(ref for ref in original["items"][0]["assetReferences"] if ref["assetId"] == aid)
        image = tmp_path/"generated"/prefix.split("/")[-1]/aid/(primary["imageId"]+".png")
        image.rename(image.with_suffix(".fixture"))
        with sqlite3.connect(tmp_path/"mingyan.sqlite3") as db:
            library = json.loads(db.execute("SELECT payload FROM project_assets").fetchone()[0])
            master = str(uuid4())
            library["items"][0].update(identityMasterId=master, identityMasters=[
                dict(id=master, sourceImageId=primary["imageId"], url=f"{prefix}/assets/{aid}/identity-masters/{master}",
                     createdAt="2026-01-01T00:00:00Z")])
            db.execute("UPDATE project_assets SET payload=?", (json.dumps(library),))
            row = db.execute("SELECT rowid,decision FROM project_batch_asset_observations WHERE decision IS NOT NULL").fetchall()
            for rowid, data in row:
                record = json.loads(data)
                if record["assetId"] == issues["e3-g1"][0]["assetId"]:
                    record["imageId"] = str(uuid4())
                    db.execute("UPDATE project_batch_asset_observations SET decision=? WHERE rowid=?",
                               (json.dumps(record),rowid))
        result = c.get(url).json()
        details = result["assetIssues"]
        assert [r["code"] for r in details["e1-g1"]] == ["missingFile", "missingMaster"]
        assert all(r["assetId"] == aid for r in details["e1-g1"])
        assert any(r["code"] == "invalidState" and r["kind"] == "prop" for r in details["e3-g1"])
        assert model.network == calls and not result["confirmedAt"]


def test_missing_prop_is_only_required_for_explicit_director_bindings(tmp_path):
    model = VideoModel(tmp_path)
    with TestClient(app_for(tmp_path, model)) as c:
        prefix, _, _, library = seed_video(c, tmp_path, 1)
        prop = next(a for a in library["items"] if a["kind"] == "prop")
        prop.update(primaryReferenceImageId=None, referenceImages=[])
        calls = list(model.network)
        with sqlite3.connect(tmp_path/"mingyan.sqlite3") as db:
            db.execute("UPDATE project_assets SET payload=?", (json.dumps(library),))
            board = json.loads(db.execute("SELECT payload FROM project_storyboards").fetchone()[0])
            board["groups"][0]["authoredAssetIds"] = [asset["id"] for asset in library["items"]]
            db.execute("UPDATE project_storyboards SET payload=?", (json.dumps(board),))
        result = c.get(prefix+"/video-plan").json()
        assert set(result["assetIssues"]) == {"e1-g1"}
        assert result["assetIssues"]["e1-g1"][0]["assetId"] == prop["id"]
        assert result["assetIssues"]["e1-g1"][0]["code"] == "noImage"
        assert "导演稿参考图不完整，请核对图片版本" in result["items"][0]["blockingReasons"]
        assert not result["items"][0]["ready"] and result["items"][1]["ready"]
        assert model.network == calls and not result["confirmedAt"]


def test_unresolved_evidence_is_preview_only_without_bypassing_file_checks(tmp_path):
    model = VideoModel(tmp_path)
    with TestClient(app_for(tmp_path, model)) as c:
        prefix, original, state, library = seed_video(c, tmp_path, 1)
        name = original['items'][0]['assetReferences'][0]['name']
        calls = list(model.network)
        review = dict(issues=[dict(name=name, message='称呼待核对')]*2)
        with sqlite3.connect(tmp_path/'mingyan.sqlite3') as db:
            db.execute('INSERT INTO project_longform_evidence_reviews VALUES(?,?,?,?)',
                       (str(uuid4()),state['runId'],json.dumps(review),'pending'))
        plan=c.get(prefix+'/video-plan').json()
        assert plan['items']==original['items'] and all(item['ready'] for item in plan['items'])
        assert plan['sourceNotes']=={item['id']:[name] for item in plan['items']
                                     if any(a['name']==name for a in item['assetReferences'])}
        assert 'sourceNotes' not in plan['items'][0]
        assert plan['sourceNotes'] and c.get(prefix+'/video-plan').json()==plan
        assert c.post(prefix+'/video-plan',json={'itemIds':[plan['items'][0]['id']]}).is_success
        ref=plan['items'][0]['assetReferences'][0]
        image=tmp_path/'generated'/prefix.split('/')[-1]/ref['assetId']/(ref['imageId']+'.png')
        image.rename(image.with_suffix('.missing'))
        missing=c.get(prefix+'/video-plan').json()
        assert not missing['items'][0]['ready']
        assert any(x['code']=='missingFile' for x in missing['assetIssues'][plan['items'][0]['id']])
        assert model.network==calls
