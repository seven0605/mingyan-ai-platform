"""Bounded effect tests must never enqueue the rest of a production batch."""
import json,sqlite3
from fastapi.testclient import TestClient
from server.tests.test_longform import app_for
from server.tests.test_one_click_video import VideoModel,seed_video,deferred,request


def test_two_clip_replacement_creates_only_two_jobs_chains_them_and_deduplicates(tmp_path,monkeypatch):
    model=VideoModel(tmp_path);work=deferred(monkeypatch)
    with TestClient(app_for(tmp_path,model)) as client:
        prefix,plan,_,_=seed_video(client,tmp_path,3)
        old=client.post(prefix+'/video-plan/queue',json=request(plan));assert old.status_code==200,old.text
        old_batch=old.json()[0]['batchId'];assert len(old.json())>2
        assert client.post(prefix+'/video-plan/quality-hold',json={'batchId':old_batch,'reason':'合成质量暂停'}).status_code==200
        with sqlite3.connect(tmp_path/'mingyan.sqlite3') as db:old_jobs=db.execute('select * from video_generation_jobs where batch_id=? order by id',(old_batch,)).fetchall()
        body=request(plan,replaceRejectedBatch=old_batch,testClipCount=2)
        result=client.post(prefix+'/video-plan/queue',json=body);assert result.status_code==200,result.text
        jobs=result.json();assert len(jobs)==2 and all(j['title'].startswith('效果测试 · ') for j in jobs)
        expected=sorted(plan['items'],key=lambda i:(i['episodeNumber'],i['groupIndex']))[:2]
        with sqlite3.connect(tmp_path/'mingyan.sqlite3') as db:
            rows=db.execute('select plan_item_id,reference_assets from video_generation_jobs where batch_id=? order by created_at, rowid',(jobs[0]['batchId'],)).fetchall()
            assert [row[0] for row in rows]==[item['id'] for item in expected]
            assert not any(ref.get('role')=='continuity' for ref in json.loads(rows[0][1]))
            if expected[0]['sceneIndex']==expected[1]['sceneIndex'] and expected[0]['episodeNumber']==expected[1]['episodeNumber']:
                continuity=[r for r in json.loads(rows[1][1]) if r.get('role')=='continuity']
                assert len(continuity)==1 and continuity[0]['sourceJobId']==jobs[0]['id']
        calls=list(model.network);pending=len(work)
        repeated=client.post(prefix+'/video-plan/queue',json=body);assert repeated.status_code==200
        assert [j['id'] for j in repeated.json()]==[j['id'] for j in jobs] and model.network==calls and len(work)==pending
        assert not model.compilations and not model.prompts
        fn,args,kwargs=work[-1];fn(*args,**kwargs)
        assert len(model.compilations)==2 and len(model.prompts)==2
        with sqlite3.connect(tmp_path/'mingyan.sqlite3') as db:
            assert db.execute('select * from video_generation_jobs where batch_id=? order by id',(old_batch,)).fetchall()==old_jobs
            assert db.execute("select count(*) from video_generation_jobs where batch_id=? and status='completed'",(jobs[0]['batchId'],)).fetchone()[0]==2


def test_invalid_or_mixed_selection_and_stale_input_never_contact_provider(tmp_path,monkeypatch):
    model=VideoModel(tmp_path);deferred(monkeypatch)
    with TestClient(app_for(tmp_path,model)) as client:
        prefix,plan,_,_=seed_video(client,tmp_path,3);calls=list(model.network)
        assert client.post(prefix+'/video-plan/queue',json=request(plan,testClipCount=3)).status_code==422
        assert client.post(prefix+'/video-plan/queue',json=request(plan,testClipCount=2,itemIds=[plan['items'][-1]['id']])).status_code==422
        assert client.post(prefix+'/video-plan/queue',json={**request(plan,testClipCount=1),'storyboardUpdatedAt':'stale'}).status_code==409
        assert model.network==calls and not model.compilations and not model.prompts
        with sqlite3.connect(tmp_path/'mingyan.sqlite3') as db:assert db.execute('select count(*) from video_generation_jobs').fetchone()[0]==0


def test_one_clip_test_does_not_expand_to_batch(tmp_path,monkeypatch):
    model=VideoModel(tmp_path);deferred(monkeypatch)
    with TestClient(app_for(tmp_path,model)) as client:
        prefix,plan,_,_=seed_video(client,tmp_path,3)
        result=client.post(prefix+'/video-plan/queue',json=request(plan,testClipCount=1));assert result.status_code==200,result.text
        assert len(result.json())==1
        with sqlite3.connect(tmp_path/'mingyan.sqlite3') as db:
            assert db.execute('select plan_item_id from video_generation_jobs').fetchall()==[(plan['items'][0]['id'],)]
            assert db.execute('select count(*) from video_prompt_snapshots').fetchone()[0]==1
        assert not model.compilations and not model.prompts


def test_reference_constraints_are_frozen_and_only_referenced_assets_reach_compiler(tmp_path,monkeypatch):
    from copy import deepcopy
    from uuid import uuid4
    model=VideoModel(tmp_path);work=deferred(monkeypatch)
    with TestClient(app_for(tmp_path,model)) as client:
        prefix,plan,_,_=seed_video(client,tmp_path,3)
        lib=client.get(prefix+'/assets').json();aid=plan['items'][0]['assetReferences'][0]['assetId']
        for item in lib['items']:
            for field in ('description','visualAnchor','continuityNotes','referencePrompt'):
                item[field]=item[field] or '合成测试资产规范，仅供离线验证。'
        asset=next(a for a in lib['items'] if a['id']==aid)
        asset['continuityNotes']='已核验：只参考这个人的服装与体态，禁止将参考图落叶背景带入室内场景。'
        unused=deepcopy(asset);unused.update(id=str(uuid4()),name='未出镜角色',continuityNotes='UNRELATED_ASSET_MUST_NOT_LEAK',status='draft',referenceImages=[],primaryReferenceImageId=None)
        lib['items'].append(unused);saved=client.put(prefix+'/assets',json=lib);assert saved.status_code==200,saved.text
        fresh=client.get(prefix+'/video-plan').json();response=client.post(prefix+'/video-plan/queue',json=request(fresh,testClipCount=2));assert response.status_code==200,response.text
        with sqlite3.connect(tmp_path/'mingyan.sqlite3') as db:
            snapshots=[json.loads(r[0]) for r in db.execute('select payload from video_prompt_snapshots')]
            assert len(snapshots)==2 and all(aid in s['assetContracts'] for s in snapshots)
            assert all(unused['id'] not in s['assetContracts'] for s in snapshots)
        asset['continuityNotes']='CHANGED_AFTER_QUEUE_MUST_NOT_REPLACE_SNAPSHOT';assert client.put(prefix+'/assets',json=lib).status_code==200
        fn,args,kw=work.pop();fn(*args,**kw)
        assert len(model.compilations)==2
        for compilation in model.compilations:
            content=json.dumps(compilation['messages'],ensure_ascii=False)
            assert '禁止将参考图落叶背景带入室内场景' in content
            assert 'never import their incidental background into the scene' in content
            assert 'OUTPUT LENGTH BUDGET' in content and '850 English words' in content
            assert 'CHANGED_AFTER_QUEUE_MUST_NOT_REPLACE_SNAPSHOT' not in content and 'UNRELATED_ASSET_MUST_NOT_LEAK' not in content
