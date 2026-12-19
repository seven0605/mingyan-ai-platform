"""Single-episode handoff from the adopted board, with mock providers only."""
import sqlite3
import pytest
from uuid import uuid4
from fastapi.testclient import TestClient

from server.tests.test_film_h8 import app
from server.tests.test_one_click_video import deferred, request
from server.tests.test_video_prompt_review import PreviewModel, seed_prompts


def setup(c, root):
    p, *_ = seed_prompts(c, root)
    url = p+"/video-plan"
    boards = c.get(p+"/storyboards").json()
    plan = c.get(url).json()
    assert plan["episodeVersions"] == {str(b["episodeNumber"]):b["contentVersion"] for b in boards}
    focus = dict(projectId=plan["projectId"], episodeNumber=2, contentVersion=boards[1]["contentVersion"])
    ids = [i["id"] for i in plan["items"] if i["episodeNumber"]==2]
    refs = {i["id"]:{r["assetId"]:r["imageId"] for r in i["assetReferences"]} for i in plan["items"]}
    saved = c.post(url,json=dict(itemIds=["e1-g1"],referenceImageIds={"e1-g1":refs["e1-g1"]}))
    assert saved.is_success, saved.text
    return url,saved.json(),focus,ids,{i:refs[i] for i in ids}


def test_handoff_prevents_cross_episode_stale_board_and_implicit_selection(tmp_path,monkeypatch):
    pending = deferred(monkeypatch)
    model = PreviewModel(tmp_path)
    with TestClient(app(tmp_path,model)) as c:
        url,plan,focus,ids,refs=setup(c,tmp_path)
        calls = list(model.network)
        def blocked(source, selection):
            params=dict(episodeFocus=source,expectedPlanUpdatedAt=plan["confirmedAt"])
            assert c.post(url,json=dict(**params,itemIds=selection)).status_code==409
            assert c.post(url+"/preview-api",json=dict(episodeFocus=source,selectedItemIds=selection)).status_code==409
            assert c.post(url+"/queue",json=request(plan,**params,itemIds=selection,expectedScopeIds=selection)).status_code==409
        blocked(focus, ids+["e1-g1"])
        blocked({**focus,"projectId":str(uuid4())},ids)
        blocked({**focus,"episodeNumber":3,"contentVersion":plan["episodeVersions"]["3"]},["e3-g1"])
        body=request(plan,episodeFocus=focus,expectedPlanUpdatedAt=plan["confirmedAt"],expectedScopeIds=ids)
        assert c.post(url+"/queue",json=body).status_code==422
        assert c.post(url+"/queue",json=dict(body,itemIds=["e1-g1"])).status_code==409
        with sqlite3.connect(tmp_path/"mingyan.sqlite3") as db:
            db.execute("UPDATE project_storyboards SET payload=json_set(payload,'$.groups[0].videoPrompt','同时间戳的另一版') WHERE episode_number=2")
        blocked(focus,ids)
        assert c.get(url).json()["selectedItemIds"]==["e1-g1"]
        assert not pending and model.network==calls


def test_handoff_submission_preserves_other_plan_and_receipt(tmp_path,monkeypatch):
    pending=deferred(monkeypatch)
    model=PreviewModel(tmp_path)
    with TestClient(app(tmp_path,model)) as c:
        url,plan,focus,ids,refs=setup(c,tmp_path)
        preview=c.post(url+"/preview-api",json=dict(episodeFocus=focus,selectedItemIds=ids,referenceImageIds=refs))
        assert preview.is_success,preview.text
        payload=request(plan,requestId=str(uuid4()),expectedPlanUpdatedAt=plan["confirmedAt"],
            episodeFocus=focus,expectedScopeIds=ids,itemIds=ids,referenceImageIds=refs,quoteVersion=preview.json()["quoteVersion"])
        queued=c.post(url+"/queue",json=payload)
        assert queued.is_success,queued.text
        assert c.post(url+"/queue",json=payload).json()==queued.json()
        assert len(pending)==1 and len(queued.json())==len(preview.json()["clips"])>0
        with sqlite3.connect(tmp_path/"mingyan.sqlite3") as db:
            assert sorted(k for r in db.execute("SELECT plan_item_id FROM video_generation_jobs") for k in r[0].split("+"))==ids
        after=c.get(url).json()
        for key in ("selectedItemIds","confirmedAt","referenceImageIds","current"):
            assert after[key]==plan[key]
        assert not model.prompts and not model.compilations


@pytest.mark.parametrize("status,scope,allowed",[
    ("interrupted","e1-g1+e1-g2",True),
    ("interrupted","e20-g1",True),
    ("interrupted","e1-g1+e2-g1",False),
    ("interrupted","e2-g1",False),
    ("interrupted","legacy",False),
    ("running","e1-g1",False),
    ("queued","e1-g1",False),
])
def test_episode_isolation_preserves_old_jobs(tmp_path,monkeypatch,status,scope,allowed):
    pending=deferred(monkeypatch)
    model=PreviewModel(tmp_path)
    with TestClient(app(tmp_path,model)) as c:
        url,plan,focus,ids,refs=setup(c,tmp_path)
        preview=c.post(url+"/preview-api",json=dict(episodeFocus=focus,selectedItemIds=ids,referenceImageIds=refs))
        payload=request(plan,requestId=str(uuid4()),expectedPlanUpdatedAt=plan["confirmedAt"],
            episodeFocus=focus,expectedScopeIds=ids,itemIds=ids,referenceImageIds=refs,quoteVersion=preview.json()["quoteVersion"])
        old=str(uuid4())
        with sqlite3.connect(tmp_path/"mingyan.sqlite3") as db:
            db.execute("""INSERT INTO video_generation_jobs(id,project_id,batch_id,plan_item_id,title,prompt,seconds,aspect_ratio,reference_assets,model,backend,status,provider_task_id,created_at,updated_at)
                VALUES(?,?,?,?,'old','old',15,'16:9','[]','user-video','api',?,'','2026-01-01','2026-01-01')""",
                (old,focus["projectId"],str(uuid4()),scope,status))
            before=db.execute("SELECT * FROM video_generation_jobs WHERE id=?",(old,)).fetchone()
        result=c.post(url+"/queue",json=payload)
        assert result.status_code == (200 if allowed else 409),result.text
        assert len(pending)==int(allowed)
        with sqlite3.connect(tmp_path/"mingyan.sqlite3") as db:
            assert db.execute("SELECT * FROM video_generation_jobs WHERE id=?",(old,)).fetchone()==before
            assert sorted(k for r in db.execute("SELECT plan_item_id FROM video_generation_jobs WHERE id<>?",(old,)) for k in r[0].split("+"))==(ids if allowed else [])


@pytest.mark.parametrize("choice", ["middle", "disjoint", "all"])
def test_select_actual_segments_and_preserve_others(tmp_path, monkeypatch, choice):
    import json
    pending=deferred(monkeypatch)
    model=PreviewModel(tmp_path)
    with TestClient(app(tmp_path,model)) as c:
        url,plan,focus,ids,refs=setup(c,tmp_path)
        catalog=tmp_path/'video-catalog.json'
        config=json.loads(catalog.read_text())
        config['models'][0].update(maxSeconds=15,perSecondFen=28,perClipFen=0)
        catalog.write_text(json.dumps(config))
        plan=c.get(url).json()
        layout=[s for s in plan['segments'] if s['ids'][0] in ids]
        assert len(layout)>=3 and [i for s in layout for i in s['ids']]==ids
        selected={'middle':[layout[1]],'disjoint':[layout[0],layout[-1]],'all':layout}[choice]
        parts=[s['ids'] for s in selected]
        chosen=[i for part in parts for i in part]
        images={i:refs[i] for i in chosen}
        before=list(model.network)
        quote=c.post(url+'/preview-api',json=dict(episodeFocus=focus,selectedItemIds=chosen,referenceImageIds=images)).json()
        assert [{k:clip[k] for k in ('ids','seconds','priceFen')} for clip in quote['clips']]==selected
        body=request(plan,requestId=str(uuid4()),expectedPlanUpdatedAt=plan["confirmedAt"],
                     episodeFocus=focus,expectedScopeIds=chosen,itemIds=chosen,referenceImageIds=images,
                     quoteVersion=quote['quoteVersion'],expectedSegments=parts,autoExport=True)
        for invalid in [[],parts+parts[:1],[['e1-g1']]]:
            assert c.post(url+'/queue',json={**body,'expectedSegments':invalid}).status_code in (409,422)
        assert not pending and model.network==before
        queued=c.post(url+'/queue',json=body)
        assert queued.is_success,queued.text
        assert len(queued.json())==len(parts)
        assert c.post(url+'/queue',json=body).json()==queued.json() and len(pending)==1
        with sqlite3.connect(tmp_path/'mingyan.sqlite3') as db:
            rows=db.execute("SELECT plan_item_id FROM video_generation_jobs ORDER BY rowid").fetchall()
            assert [r[0].split('+') for r in rows]==parts
            assert db.execute("SELECT SUM(estimate_fen) FROM api_video_requests").fetchone()[0]==sum(s['priceFen'] for s in selected)
        assert c.get(url).json()['selectedItemIds']==plan['selectedItemIds']
        assert not model.prompts and not model.compilations


def test_layout_uses_combined_groups_and_keeps_nonadjacent_cuts():
    from types import SimpleNamespace
    from server.app import describe_video_segments
    from server.happywan import Profile
    profile=Profile(baseUrl='https://example.invalid', model='test',template='苏沐 H8',
                    minSeconds=4,maxSeconds=30,maxImages=10,perSecondFen=28,perClipFen=0)
    items=[SimpleNamespace(id=f'e1-g{n}',groupIndex=n,episodeNumber=1,sceneIndex=1,aspectRatio='16:9',durationSeconds=10) for n in range(1,13)]
    layout=describe_video_segments(items,False,profile)
    assert len(layout)==4 and all(len(s.ids)==3 and s.priceFen==840 for s in layout)
    assert describe_video_segments(items[:3]+items[6:9],False,profile)==layout[::2]
