"""Free synthetic proof: reuse an accepted prefix, generate only one episode's tail."""
import json
import sqlite3

import pytest
from server.tests.link_support import make_test_link
from fastapi.testclient import TestClient

from server.local_export import file_hash
from server.tests.test_auto_export import MediaModel
from server.tests.test_local_export import synthetic_media
from server.tests.test_longform import app_for
from server.tests.test_one_click_video import deferred,request,seed_video


def execute(work):
    fn,args,kwargs=work.pop();fn(*args,**kwargs)


def completed_prefix(client,path,model,work,held=True):
    prefix,plan,_,_=seed_video(client,path,2)
    result=client.post(prefix+'/video-plan/queue',json=request(plan,testClipCount=2,autoExport=True))
    assert result.status_code==200,result.text
    jobs=result.json();execute(work)
    assert len(model.prompts)==2
    if held:
        assert client.post(prefix+'/video-plan/quality-hold',json={'batchId':jobs[0]['batchId'],'reason':'测试范围暂停；可以明确接受这些已完成片段'}).status_code==200
    fresh=client.get(prefix+'/video-plan').json()
    assert fresh['continuation'],fresh
    return prefix,jobs,fresh


def continue_request(plan,**extra):
    context=plan['continuation']
    return request(plan,autoExport=True,continuation={
        'sourceBatchId':context['sourceBatchId'],'sourceFingerprint':context['sourceFingerprint'],'acceptSourceClips':True},**extra)


def test_reuse_two_generate_only_episode_tail_and_auto_export_whole_episode(tmp_path,synthetic_media,monkeypatch):
    model=MediaModel(tmp_path,synthetic_media);work=deferred(monkeypatch)
    with TestClient(app_for(tmp_path,model)) as client:
        prefix,source,plan=completed_prefix(client,tmp_path,model,work)
        context=plan['continuation'];assert context['episodeNumber']==1 and context['reusedCount']==2
        assert context['remainingItemIds']==['e1-g3','e1-g4'] and context['remainingSeconds']==30
        with sqlite3.connect(tmp_path/'mingyan.sqlite3') as db:
            old_jobs=db.execute('select * from video_generation_jobs order by id').fetchall()
            old_exports=db.execute('select * from local_video_exports order by id').fetchall()
            old_holds=db.execute('select * from video_batch_holds').fetchall()
        old_media={p:file_hash(p) for p in (tmp_path/'generated').rglob('*') if p.is_file()}
        body=continue_request(plan)
        response=client.post(prefix+'/video-plan/queue',json=body);assert response.status_code==200,response.text
        jobs=response.json();assert len(jobs)==context['remainingCount']==2
        assert jobs[0]['batchId']!=source[0]['batchId'] and len(work)==1
        with sqlite3.connect(tmp_path/'mingyan.sqlite3') as db:
            rows=db.execute('select plan_item_id,reference_assets from video_generation_jobs where batch_id=? order by created_at, rowid',(jobs[0]['batchId'],)).fetchall()
            assert [r[0] for r in rows]==['e1-g3','e1-g4']
            first_continuity=[r for r in json.loads(rows[0][1]) if r.get('role')=='continuity']
            assert first_continuity[0]['sourceJobId']==source[-1]['id']
        before=list(model.network)
        repeated=client.post(prefix+'/video-plan/queue',json=body);assert repeated.status_code==200,repeated.text
        assert [j['id'] for j in repeated.json()]==[j['id'] for j in jobs] and model.network==before and len(work)==1
        execute(work)
        assert len(model.compilations)==len(model.prompts)==4  # two old + only two new, never episode 2
        batch=next(b for b in client.get(prefix+'/exports/batches').json() if b['batchId']==jobs[0]['batchId'])
        assert batch['clipCount']==4 and batch['reusedClipCount']==2 and batch['newClipCount']==2 and batch['ready']
        assert [c['planItemId'] for c in batch['clips']]==['e1-g1','e1-g2','e1-g3','e1-g4']
        exports=client.get(prefix+'/exports').json();assert len(exports)==2
        whole=next(e for e in exports if e['batchId']==jobs[0]['batchId'])
        assert whole['status']=='completed' and whole['clipCount']==4
        assert 3.95<whole['result']['durationSeconds']<4.1
        assert client.get(whole['downloadUrl']).status_code==200
        assert all(file_hash(p)==value for p,value in old_media.items())
        with sqlite3.connect(tmp_path/'mingyan.sqlite3') as db:
            assert db.execute('select * from video_generation_jobs where batch_id=? order by id',(source[0]['batchId'],)).fetchall()==old_jobs
            assert db.execute('select * from video_batch_holds').fetchall()==old_holds
            assert db.execute('select * from local_video_exports where batch_id=? order by id',(source[0]['batchId'],)).fetchall()==old_exports
    with TestClient(app_for(tmp_path,model)) as client:
        assert len(client.get(prefix+'/exports').json())==2
        assert client.get(whole['downloadUrl']).status_code==200
        assert client.get(prefix+'/video-plan').json()['continuation'] is None


@pytest.mark.parametrize('change',['missing_acceptance','false_acceptance','mixed_items','mixed_test','mixed_replacement','stale_signature','foreign_project'])
def test_invalid_continuation_never_contacts_provider(tmp_path,synthetic_media,monkeypatch,change):
    model=MediaModel(tmp_path,synthetic_media);work=deferred(monkeypatch)
    with TestClient(app_for(tmp_path,model)) as client:
        prefix,source,plan=completed_prefix(client,tmp_path,model,work)
        body=continue_request(plan);target=prefix
        if change=='missing_acceptance':del body['continuation']['acceptSourceClips']
        if change=='false_acceptance':body['continuation']['acceptSourceClips']=False
        if change=='mixed_items':body['itemIds']=['e1-g3']
        if change=='mixed_test':body['testClipCount']=1
        if change=='mixed_replacement':body['replaceRejectedBatch']=source[0]['batchId']
        if change=='stale_signature':body['continuation']['sourceFingerprint']='stale'
        if change=='foreign_project':
            target,other,_,_=seed_video(client,tmp_path,2)
            body['storyboardUpdatedAt']=other['storyboardUpdatedAt'];body['assetLibraryUpdatedAt']=other['assetLibraryUpdatedAt']
        before=list(model.network)
        result=client.post(target+'/video-plan/queue',json=body)
        assert result.status_code in (409,422),result.text
        assert model.network==before and not work
        with sqlite3.connect(tmp_path/'mingyan.sqlite3') as db:
            assert db.execute('select count(*) from video_batch_continuations').fetchone()[0]==0


@pytest.mark.parametrize('change',['video','terminal','assets','hold','missing_video','symlink'])
def test_changed_sources_versions_and_cross_project_links_are_rejected_before_preflight(tmp_path,synthetic_media,monkeypatch,change):
    model=MediaModel(tmp_path,synthetic_media);work=deferred(monkeypatch)
    with TestClient(app_for(tmp_path,model)) as client:
        prefix,source,plan=completed_prefix(client,tmp_path,model,work)
        video=tmp_path/'generated'/prefix.rsplit('/',1)[1]/'videos'/(source[0]['id']+'.mp4')
        if change=='video':video.write_bytes(b'changed')
        if change=='terminal':video.with_name(source[0]['id']+'-last-frame.png').write_bytes(b'changed')
        if change=='missing_video':video.unlink()
        if change=='symlink':
            other=tmp_path/'generated'/'other-project.mp4';other.write_bytes(video.read_bytes());video.unlink();make_test_link(video, other)
        if change=='assets':
            with sqlite3.connect(tmp_path/'mingyan.sqlite3') as db:db.execute("update project_assets set updated_at='changed' where project_id=?",(prefix.rsplit('/',1)[1],))
        if change=='hold':client.post(prefix+'/video-plan/quality-hold',json={'batchId':source[0]['batchId'],'reason':'新的验收问题'})
        before=list(model.network)
        result=client.post(prefix+'/video-plan/queue',json=continue_request(plan))
        assert result.status_code==409,result.text
        assert model.network==before and not work


def test_change_after_queue_stops_before_text_or_gpu_and_preserves_original_export(tmp_path,synthetic_media,monkeypatch):
    model=MediaModel(tmp_path,synthetic_media);work=deferred(monkeypatch)
    with TestClient(app_for(tmp_path,model)) as client:
        prefix,source,plan=completed_prefix(client,tmp_path,model,work)
        result=client.post(prefix+'/video-plan/queue',json=continue_request(plan));assert result.status_code==200,result.text
        video=tmp_path/'generated'/prefix.rsplit('/',1)[1]/'videos'/(source[0]['id']+'.mp4')
        video.write_bytes(b'changed after enqueue')
        before=list(model.network);execute(work)
        assert model.network==before and len(model.prompts)==2
        tasks=client.get(prefix+'/tasks').json()
        failed=next(t for t in tasks if t['batchId']==result.json()[0]['batchId'] and t['status']=='failed')
        assert '沿用视频已变化' in failed['error']
        assert len(client.get(prefix+'/exports').json())==1
