"""Automatic assembly uses synthetic local media and fake provider transports."""
import json
import sqlite3
import time

import httpx
import pytest
from fastapi.testclient import TestClient

import server.local_export as exporter
from server.local_export import request_auto_export
from server.tests.test_local_export import app, seed, synthetic_media
from server.tests.test_longform import app_for
from server.tests.test_one_click_video import VideoModel, deferred, request, seed_video


def opt_in(path, prefix, batch):
    with sqlite3.connect(path/'mingyan.sqlite3') as db:
        request_auto_export(db,prefix.rsplit('/',1)[1],batch,lambda:'2026-01-01T00:00:00Z')


def settled(client, prefix):
    deadline=time.monotonic()+15
    while time.monotonic()<deadline:
        rows=client.get(prefix+'/exports').json()
        if rows and rows[0]['status'] not in ('queued','running'):
            return rows
        time.sleep(.03)
    raise AssertionError('Local automatic export did not settle')


class MediaModel(VideoModel):
    def __init__(self,path,media):
        super().__init__(path)
        self.media=(media/'red.mp4').read_bytes()

    def respond(self,req):
        if req.url.path=='/view':
            self.network.append('/view')
            return httpx.Response(200,content=self.media,headers={'content-type':'video/mp4'})
        return super().respond(req)


def test_bounded_two_clip_queue_automatically_renders_once_without_more_provider_calls(tmp_path,synthetic_media,monkeypatch):
    model=MediaModel(tmp_path,synthetic_media);work=deferred(monkeypatch)
    with TestClient(app_for(tmp_path,model)) as client:
        prefix,plan,_,_=seed_video(client,tmp_path,3)
        body=request(plan,testClipCount=2,autoExport=True)
        jobs=client.post(prefix+'/video-plan/queue',json=body).json()
        assert len(jobs)==2 and client.get(prefix+'/exports').json()==[]
        batch=client.get(prefix+'/exports/batches').json()[0]
        assert batch['autoExportRequested'] and batch['autoExportPending']
        fn,args,kwargs=work.pop();fn(*args,**kwargs)
        rows=client.get(prefix+'/exports').json()
        assert len(rows)==1 and rows[0]['status']=='completed',rows
        assert rows[0]['batchId']==jobs[0]['batchId'] and rows[0]['clipCount']==2
        assert 1.95<rows[0]['result']['durationSeconds']<2.1
        before=list(model.network)
        assert client.post(prefix+'/video-plan/queue',json=body).status_code==200
        assert client.post(prefix+'/exports',json={'batchId':jobs[0]['batchId']}).json()['id']==rows[0]['id']
        assert model.network==before and len(model.compilations)==len(model.prompts)==2
        assert len(client.get(prefix+'/exports').json())==1
        assert not client.get(prefix+'/exports/batches').json()[0]['autoExportPending']
        other=client.post('/api/projects',json={'name':'独立项目','description':''}).json()['id']
        assert client.get('/api/projects/'+other+'/exports').json()==[]
        assert client.get('/api/projects/'+other+rows[0]['downloadUrl'].split(prefix)[1]).status_code==404


def test_failed_video_waits_then_retry_finishes_original_batch_and_auto_exports(tmp_path,synthetic_media,monkeypatch):
    model=MediaModel(tmp_path,synthetic_media);work=deferred(monkeypatch)
    with TestClient(app_for(tmp_path,model)) as client:
        prefix,plan,_,_=seed_video(client,tmp_path,2)
        jobs=client.post(prefix+'/video-plan/queue',json=request(plan,testClipCount=2,autoExport=True)).json()
        model.fail_compile=2
        fn,args,kwargs=work.pop();fn(*args,**kwargs)
        assert client.get(prefix+'/exports').json()==[]
        failed=next(task for task in client.get(prefix+'/tasks').json() if task['status']=='failed')
        assert not client.get(prefix+'/exports/batches').json()[0]['autoExportPending']
        assert client.post(prefix+'/tasks/'+failed['id']+'/retry').status_code==200
        fn,args,kwargs=work.pop();fn(*args,**kwargs)
        rows=client.get(prefix+'/exports').json();assert len(rows)==1 and rows[0]['status']=='completed'
        assert rows[0]['batchId']==jobs[0]['batchId'] and len(model.prompts)==2


def test_legacy_queue_does_not_enroll_in_automatic_export(tmp_path,monkeypatch):
    model=VideoModel(tmp_path);deferred(monkeypatch)
    with TestClient(app_for(tmp_path,model)) as client:
        prefix,plan,_,_=seed_video(client,tmp_path,2)
        result=client.post(prefix+'/video-plan/queue',json=request(plan,testClipCount=1))
        assert result.status_code==200
        assert not client.get(prefix+'/exports/batches').json()[0]['autoExportRequested']
        with sqlite3.connect(tmp_path/'mingyan.sqlite3') as db:
            assert db.execute('select count(*) from video_auto_exports').fetchone()[0]==0


def test_restart_finishes_only_opted_in_complete_local_batch_and_accepts_packed_groups(tmp_path,synthetic_media):
    with TestClient(app(tmp_path)) as client:
        prefix,batch,jobs=seed(client,tmp_path,synthetic_media,items=('e1-g10+e1-g11','e1-g2+e1-g3'))
        opt_in(tmp_path,prefix,batch)
        old,old_batch,_=seed(client,tmp_path,synthetic_media)
    with TestClient(app(tmp_path)) as client:
        rows=settled(client,prefix);assert rows[0]['status']=='completed',rows
        ordered=client.get(prefix+'/exports/batches').json()[0]['clips']
        assert [c['planItemId'] for c in ordered]==['e1-g2+e1-g3','e1-g10+e1-g11']
        assert client.get(old+'/exports').json()==[]
        assert not client.get(old+'/exports/batches').json()[0]['autoExportRequested']
        assert client.get(rows[0]['downloadUrl']).status_code==200
    with TestClient(app(tmp_path)) as client:
        assert [r['id'] for r in client.get(prefix+'/exports').json()]==[rows[0]['id']]


def test_automatic_render_failure_is_preserved_and_only_free_explicit_retry_runs(tmp_path,synthetic_media,monkeypatch):
    original=exporter.render_clips
    with TestClient(app(tmp_path)) as client:
        prefix,batch,_=seed(client,tmp_path,synthetic_media);opt_in(tmp_path,prefix,batch)
    def fail(*args):raise RuntimeError('模拟本地磁盘故障')
    monkeypatch.setattr(exporter,'render_clips',fail)
    with TestClient(app(tmp_path)) as client:
        rows=settled(client,prefix);assert rows[0]['status']=='failed'
        failed_id=rows[0]['id']
    monkeypatch.setattr(exporter,'render_clips',original)
    with TestClient(app(tmp_path)) as client:
        assert client.get(prefix+'/exports').json()[0]['status']=='failed'
        assert client.post(prefix+'/exports/'+failed_id+'/retry').status_code==200
        rows=client.get(prefix+'/exports').json()
        assert len(rows)==2 and rows[0]['status']=='completed' and rows[0]['retryOf']==failed_id
        assert rows[1]['status']=='failed'


def test_incomplete_held_and_missing_media_never_export_automatically(tmp_path,synthetic_media):
    with TestClient(app(tmp_path)) as client:
        incomplete,ib,_=seed(client,tmp_path,synthetic_media,statuses=['completed','interrupted']);opt_in(tmp_path,incomplete,ib)
        held,hb,_=seed(client,tmp_path,synthetic_media);opt_in(tmp_path,held,hb)
        missing,mb,jobs=seed(client,tmp_path,synthetic_media);opt_in(tmp_path,missing,mb)
        with sqlite3.connect(tmp_path/'mingyan.sqlite3') as db:
            db.execute('insert into video_batch_holds values(?,?,?,?)',(hb,held.rsplit('/',1)[1],'待检查','2026-01-01'))
        (tmp_path/'generated'/missing.rsplit('/',1)[1]/'videos'/(jobs[0]+'.mp4')).unlink()
    with TestClient(app(tmp_path)) as client:
        deadline=time.monotonic()+5
        while not client.get(missing+'/exports/batches').json()[0]['autoExportError']:
            assert time.monotonic()<deadline;time.sleep(.03)
        for prefix in (incomplete,held,missing):
            assert client.get(prefix+'/exports').json()==[]
            assert not client.get(prefix+'/exports/batches').json()[0]['autoExportPending']


@pytest.mark.parametrize('items',[('e1-g1+e1-g2','e1-g2'),('e1-g1+e2-g2',),('e1-g1+e1-g3',)])
def test_packed_group_overlap_cross_episode_or_gap_is_rejected(tmp_path,synthetic_media,items):
    with TestClient(app(tmp_path)) as client:
        prefix,batch,_=seed(client,tmp_path,synthetic_media,items=items)
        result=client.post(prefix+'/exports',json={'batchId':batch})
        assert result.status_code==409 and '编号' in result.json()['detail']
