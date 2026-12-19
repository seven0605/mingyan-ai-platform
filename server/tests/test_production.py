"""Offline dispatch, recovery and real local encoding. No external network."""
import json
import os
from time import monotonic, sleep
from uuid import uuid4

import httpx
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from server.tests.owner import owner_headers

from server import happywan, production, local_export
from server.app import connect, utc_now
from server.tests.test_api import FakeAssetTunnel
from server.tests.test_film_h8 import Service, app, video
from server.tests.test_local_export import synthetic_media


def prepare(c, root, count, status='interrupted'):
    video(c)
    profile = happywan.catalog(root).models[0]
    assert c.put('/api/settings/video-model', headers=owner_headers(c), json=dict(
        baseUrl=profile.baseUrl, model=profile.model, concurrency=12, apiKey='offline')).is_success
    pid = c.post('/api/projects', json={'name':'离线压力测试'}).json()['id']
    folder = root/'generated'/pid/'asset'
    folder.mkdir(parents=True)
    (folder/'still.png').write_bytes(b'offline')
    refs = json.dumps([dict(logicalId='ref',assetId='asset',imageId='still',name='参考图')])
    bid = str(uuid4())
    with connect(root/'mingyan.sqlite3') as db:
        production.register(db, pid, bid, utc_now())
        local_export.request_auto_export(db, pid, bid, utc_now)
        for n in range(count, 0, -1):
            for g in (2, 1):
                key = f"e{n}-g{g}"
                job = str(uuid4())
                db.execute("""INSERT INTO video_generation_jobs
                    (id,project_id,batch_id,plan_item_id,title,prompt,seconds,aspect_ratio,reference_assets,
                     model,backend,status,created_at,updated_at) VALUES(?,?,?,?,?,?,5,'16:9',?,?,'api',?,?,?)""",
                    (job,pid,bid,key,key,key,refs,profile.model,status,utc_now(),utc_now()))
                db.execute('INSERT INTO api_video_requests(job_id,profile,estimate_fen) VALUES(?,?,?)',
                           (job,profile.model_dump_json(),profile.price(5)))
    return '/api/projects/'+pid, bid


def wait_for_export(c, base):
    deadline = monotonic()+15
    while monotonic()<deadline:
        results=c.get(base+'/exports').json()
        if results and results[0]['status']=='completed':
            return results[0]
        sleep(.05)
    raise AssertionError(results)


@pytest.mark.parametrize("count", [2,10,30,100] if os.getenv("MINGYAN_STRESS")=="1" else [2])
def test_episode_queue(tmp_path, synthetic_media, count):
    service = Service(synthetic_media)
    with TestClient(app(tmp_path,service)) as c:
        base,bid = prepare(c,tmp_path,count)
        other = '/api/projects/'+c.post('/api/projects',json={'name':'隔离'}).json()['id']
        assert c.post(base+'/tasks/resume').is_success
        assert len(service.created)==len({j['prompt'] for j in service.created})==2*count
        progress = c.get(base+'/film/production').json()
        assert progress["done"]==progress["total"]==count*2 and progress["active"]==0
        assert progress["completedFen"]==progress["estimateFen"]==count*1100
        assert c.get(other+'/film/production').json() is None
        record=c.get(base+'/exports').json()[0]
        assert record['status']=='completed',record
        assert abs(record['result']['durationSeconds']-count*2)<.25
        assert [e['episodeNumber'] for e in record['episodes']]==list(range(1,count+1))
        for item in record['episodes']:
            assert item['clipCount']==2
            link=item['downloadUrl']
            assert c.get(link+'?download=true').content[4:8]==b'ftyp'
            assert c.get(link.replace(base,other)).status_code==404
        assert c.post(base+'/exports',json={'batchId':bid}).json()['id']==record['id']
        assert c.post(base+'/tasks/resume').status_code==409
        assert len(service.created)==2*count


def test_restart_receipts_no_post(tmp_path,synthetic_media):
    service=Service(synthetic_media)
    instance=app(tmp_path,service)
    with TestClient(instance) as c:
        base,bid=prepare(c,tmp_path,1,'running')
        with connect(tmp_path/'mingyan.sqlite3') as db:
            db.execute("UPDATE video_generation_jobs SET provider_task_id=id")
    with TestClient(instance) as c:
        assert wait_for_export(c,base)['batchId']==bid
        assert service.created==[]


def test_unknown_and_held_excluded(tmp_path,synthetic_media):
    service=Service(synthetic_media)
    instance=app(tmp_path,service)
    with TestClient(instance) as c:
        base,bid=prepare(c,tmp_path,1,'running')
        pid=base.split('/')[-1]
        with connect(tmp_path/'mingyan.sqlite3') as db:
            db.execute("UPDATE api_video_requests SET pending=1")
            db.execute("INSERT INTO video_batch_holds VALUES(?,?,?,?)",(bid,pid,'检查',utc_now()))
            with pytest.raises(HTTPException):
                production.assert_known(db,pid,{'e1-g1'})
            production.assert_known(db,pid,{'e2-g1'})
    with TestClient(instance) as c:
        assert c.get(base+'/film/production').json()['unknown']==2
        assert c.post(base+'/tasks/resume').status_code==409
        assert not service.created


def test_resumable_output(tmp_path,synthetic_media,monkeypatch):
    service=Service(synthetic_media)
    instance=app(tmp_path,service)
    with TestClient(instance) as c:
        base,bid=prepare(c,tmp_path,2)
        assert c.post(base+'/tasks/resume').is_success
        with connect(tmp_path/'mingyan.sqlite3') as db:
            db.execute("""UPDATE local_video_exports SET status='running',
                payload=json_remove(payload,'$.episodes[1]','$.result')""")
    calls=[]
    original=local_export.render_clips
    def track(*args):
        calls.append(len(args[0]))
        return original(*args)
    monkeypatch.setattr(local_export,'render_clips',track)
    with TestClient(instance) as c:
        assert len(wait_for_export(c,base)['episodes'])==2
        assert calls==[2] and len(service.created)==4


def test_tunnel_and_download_recovery(tmp_path,synthetic_media,monkeypatch):
    waits=[]
    monkeypatch.setattr(production,'sleep',waits.append)
    class Tunnel(FakeAssetTunnel):
        limited=True
        def start(self,pid,files):
            if self.limited:
                self.limited=False
                raise RuntimeError("参考图通道被限流（429）")
            return super().start(pid,files)
    class ServiceOutage(Service):
        attempts=0
        def respond(self,req):
            if req.url.path.endswith('/content') and not self.attempts:
                self.attempts+=1
                return httpx.Response(200,headers={'content-length':'512','content-type':'video/mp4'},content=b'half')
            return super().respond(req)
    service=ServiceOutage(synthetic_media)
    with TestClient(app(tmp_path,service,tunnel=Tunnel())) as c:
        base,_=prepare(c,tmp_path,1)
        assert c.post(base+'/tasks/resume').is_success
        assert waits==[80,5]
        assert c.get(base+'/exports').json()[0]['status']=='completed'
        assert len(service.created)==2


@pytest.mark.parametrize('count', [10,30,100] if os.getenv('MINGYAN_STRESS')=='1' else [3])
def test_from_source_through_episode_exports(tmp_path,synthetic_media,count):
    from server.tests.test_film_h8 import configure, image_config, director_candidate, step
    service=Service(synthetic_media)
    with TestClient(app(tmp_path,service,limit=1000000)) as c:
        configure(c)
        image_config(c)
        video(c)
        pid=c.post('/api/projects',json={'name':'模拟连续制作'}).json()['id']
        base='/api/projects/'+pid
        text=''.join(f'第{n}章 来信\n'+('值班员在站台查看信件。\n'*100) for n in range(1,12))
        src=c.put(base+'/source',json={'title':'来信','content':text}).json()
        options=dict(sourceUpdatedAt=src["updatedAt"],acceptCharges=True,episodes=count,textFen=10,imageFen=10)
        assert c.post(base+'/film',json=dict(options,scriptOnly=True)).is_success
        assert c.get(base+'/film').json()['status']=='paused'
        assert not service.created and not service.assets.submissions
        assert not c.get(base+'/storyboards').json()
        run=director_candidate(c,base,service)
        assert len(service.director.shots)==count*4
        adopted=step(c,base,run,"adopt").json()
        assert len(adopted)==count and all(board["directorSkill"]["id"]=="h8" for board in adopted)
        options["boardToken"]=c.get(base+"/film/boards").json()["token"]
        assert c.post(base+'/film',json=options).is_success
        state=c.get(base+'/film').json()
        assert state['status']=='completed',state['message']
        record=c.get(base+'/exports').json()[0]
        assert len(record['episodes'])==count
        assert len(service.created)==2*count
        assert all('第11章' not in call['messages'][-1]['content'] for call in service.calls)
        assert c.post(base+'/film',json=options).is_success
        assert len(service.created)==2*count


def test_image_missing_receipt_cannot_replay_from_task_center(tmp_path):
    from server.tests.test_asset_automation import AssetsModel, app_for, seed_assets, image_config, start
    class UnknownImage(AssetsModel):
        def respond(self,request):
            if request.url.path.endswith('/media/generate'):
                self.submissions.append('unknown')
                return httpx.Response(200,json={'data':{'task_id':None}})
            return super().respond(request)
    model=UnknownImage()
    instance=app_for(tmp_path,model)
    with TestClient(instance) as c:
        base,lib=seed_assets(c,1)
        image_config(c)
        start(c,base,lib)
        assert len(model.submissions)==1
    with TestClient(instance) as c:
        result=c.post(base+'/tasks/resume')
        assert result.status_code==409 and '未知' in result.text
        assert len(model.submissions)==1


def test_stale_assets_during_backoff_no_posts(tmp_path,synthetic_media,monkeypatch):
    service=Service(synthetic_media)
    class Outage(FakeAssetTunnel):
        def start(self,pid,files):
            if not self.start_count:
                self.start_count=1
                raise RuntimeError('429')
            return super().start(pid,files)
    from server.tests.test_one_click_video import seed_video, request
    with TestClient(app(tmp_path,service,tunnel=Outage())) as c:
        base,plan,*_=seed_video(c,tmp_path,1)
        video(c)
        def change_assets(delay):
            with connect(tmp_path/'mingyan.sqlite3') as db:
                db.execute("UPDATE project_assets SET updated_at=?", (utc_now(),))
        monkeypatch.setattr(production,'sleep',change_assets)
        assert c.post(base+'/video-plan/queue',json=request(plan,autoExport=True)).is_success
        progress=c.get(base+'/film/production').json()
        assert not progress['active'] and progress['interrupted']==2
        assert not service.created


def test_batch_resume_scoped_price_checked_and_idempotent(tmp_path,synthetic_media):
    service=Service(synthetic_media)
    with TestClient(app(tmp_path,service)) as c:
        base,bid=prepare(c,tmp_path,1)
        other,_=prepare(c,tmp_path,1)
        suffix='/film/production/'+bid+'/resume'
        body=dict(expectedFen=1100,expectedCount=2)
        assert c.post(other+suffix,json=body).status_code==404
        assert c.post(base+suffix,json=dict(body,expectedFen=0)).status_code==409
        assert not service.created
        assert c.post(base+suffix,json=body).is_success
        assert c.post(base+suffix,json=body).status_code==409
        assert c.get(other+'/film/production').json()['interrupted']==2
        assert len(service.created)==2 and c.get(base+'/exports').json()[0]['status']=='completed'


def test_mixed_restart_only_fetches_receipt_before_explicit_resume(tmp_path,synthetic_media):
    service=Service(synthetic_media)
    instance=app(tmp_path,service)
    with TestClient(instance) as c:
        base,bid=prepare(c,tmp_path,1,'running')
        with connect(tmp_path/'mingyan.sqlite3') as db:
            db.execute("UPDATE video_generation_jobs SET provider_task_id='known' WHERE plan_item_id='e1-g1'")
    with TestClient(instance) as c:
        deadline=monotonic()+5
        while monotonic()<deadline:
            status=c.get(base+'/film/production').json()
            if status['done']==1:break
            sleep(.04)
        assert status['done']==status['unsent']==1 and not service.created
        response=c.post(base+'/film/production/'+bid+'/resume',json=dict(expectedCount=1,expectedFen=550))
        assert response.is_success and len(service.created)==1
        assert wait_for_export(c,base)['clipCount']==2
