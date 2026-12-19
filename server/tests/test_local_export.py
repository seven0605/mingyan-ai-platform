"""Synthetic local video only. No credentials, model calls, or paid media."""
import json
import sqlite3
import subprocess
from pathlib import Path
from uuid import uuid4

import httpx
import imageio_ffmpeg
import pytest
from server.tests.link_support import make_test_link
from fastapi import BackgroundTasks
from fastapi.testclient import TestClient
from server.app import create_app
from server.tests.test_longform import Store
from server.local_export import file_hash,inspect_clip
import server.local_export as exporter


@pytest.fixture(scope='module')
def synthetic_media(tmp_path_factory):
    root=tmp_path_factory.mktemp('export-synthetic-media');ff=imageio_ffmpeg.get_ffmpeg_exe()
    for name,color,size,fps,audio in [('red','red','160x90',24,True),('blue','blue','320x180',30,False)]:
        args=[ff,'-hide_banner','-loglevel','error','-nostdin','-y','-f','lavfi','-i',f'color=c={color}:s={size}:r={fps}:d=1']
        if audio:args+=['-f','lavfi','-i','sine=frequency=440:sample_rate=44100:duration=1','-c:a','aac']
        subprocess.run([*args,'-c:v','libx264','-pix_fmt','yuv420p',str(root/(name+'.mp4'))],check=True,timeout=30)
    return root


def app(path):
    def deny(request):raise AssertionError('Export must not contact a provider')
    return create_app(data_dir=path,credential_store=Store(),model_transport=httpx.MockTransport(deny))


def seed(client,path,media,items=('e1-g1','e1-g2'),statuses=None):
    pid=client.post('/api/projects',json={'name':'本地导出测试','description':''}).json()['id'];batch=str(uuid4());jobs=[]
    directory=path/'generated'/pid/'videos';directory.mkdir(parents=True)
    for index,item in enumerate(items):
        job=str(uuid4());jobs.append(job);(directory/(job+'.mp4')).write_bytes((media/('red.mp4' if item.endswith('g2') else 'blue.mp4')).read_bytes())
        with sqlite3.connect(path/'mingyan.sqlite3') as db:
            db.execute('''INSERT INTO video_generation_jobs(id,project_id,batch_id,plan_item_id,title,prompt,seconds,aspect_ratio,reference_assets,model,status,created_at,updated_at)
                          VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                       (job,pid,batch,item,item,'synthetic-only',1,'16:9','[]','synthetic-only',(statuses or ['completed']*len(items))[index],'2026-01-01T00:00:00Z','2026-01-01T00:00:00Z'))
    return '/api/projects/'+pid,batch,jobs


def test_real_mp4_assembly_numeric_order_mixed_fps_audio_and_project_isolation(tmp_path,synthetic_media):
    with TestClient(app(tmp_path)) as client:
        prefix,batch,jobs=seed(client,tmp_path,synthetic_media,items=('e1-g10','e1-g2'))
        with sqlite3.connect(tmp_path/'mingyan.sqlite3') as db:old_jobs=db.execute('select * from video_generation_jobs').fetchall()
        sources={p:file_hash(p) for p in (tmp_path/'generated').rglob('*.mp4')}
        ready=client.get(prefix+'/exports/batches');assert ready.status_code==200 and ready.json()[0]['ready']
        assert [c['planItemId'] for c in ready.json()[0]['clips']]==['e1-g2','e1-g10']
        started=client.post(prefix+'/exports',json={'batchId':batch});assert started.status_code==200,started.text
        record=client.get(prefix+'/exports').json()[0];assert record['status']=='completed',record
        result=record['result'];assert 1.95<result['durationSeconds']<2.1 and (result['width'],result['height'])==(160,90)
        content=client.get(record['downloadUrl']+'?download=true');assert content.status_code==200 and 'attachment;' in content.headers['content-disposition']
        output=tmp_path/'generated'/record['projectId']/'exports'/(record['id']+'.mp4')
        reader=imageio_ffmpeg.read_frames(str(output));next(reader);frame=next(reader);reader.close()
        assert frame[0]>200 and frame[1]<30 and frame[2]<30  # red g2 before blue g10
        from array import array
        pcm=subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(),'-v','error','-i',str(output),'-f','s16le','-ac','1','-ar','8000','-'],capture_output=True,check=True,timeout=30).stdout
        samples=array('h',pcm)
        first=sum(abs(x) for x in samples[1600:5600])/4000
        second=sum(abs(x) for x in samples[10400:14400])/4000
        assert first>100 and second<5  # original tone retained, absent audio stays silent
        assert record['completedSteps']==record['stepCount']==4
        assert client.post(prefix+'/exports',json={'batchId':batch}).json()['id']==record['id']
        other=client.post('/api/projects',json={'name':'另一项目','description':''}).json()['id']
        assert client.get('/api/projects/'+other+'/exports').json()==[]
        assert client.get('/api/projects/'+other+'/exports/'+record['id']+'/content').status_code==404
        assert client.post('/api/projects/'+other+'/exports',json={'batchId':batch}).status_code==404
        assert all(file_hash(p)==digest for p,digest in sources.items())
        with sqlite3.connect(tmp_path/'mingyan.sqlite3') as db:assert db.execute('select * from video_generation_jobs').fetchall()==old_jobs


def test_unfinished_missing_and_quality_held_batches_cannot_export(tmp_path,synthetic_media):
    with TestClient(app(tmp_path)) as client:
        prefix,batch,jobs=seed(client,tmp_path,synthetic_media,statuses=['completed','failed'])
        assert client.post(prefix+'/exports',json={'batchId':batch}).status_code==409
        with sqlite3.connect(tmp_path/'mingyan.sqlite3') as db:
            db.execute("update video_generation_jobs set status='completed'")
            db.execute('insert into video_batch_holds values(?,?,?,?)',(batch,prefix.split('/')[-1],'待验收','2026-01-01'))
        assert client.post(prefix+'/exports',json={'batchId':batch}).status_code==409
        with sqlite3.connect(tmp_path/'mingyan.sqlite3') as db:db.execute('delete from video_batch_holds')
        (tmp_path/'generated'/prefix.split('/')[-1]/'videos'/(jobs[0]+'.mp4')).unlink()
        assert client.post(prefix+'/exports',json={'batchId':batch}).status_code==409
        assert client.get(prefix+'/exports').json()==[]


def test_failed_export_retry_keeps_original_record_and_media(tmp_path,synthetic_media,monkeypatch):
    original=exporter.render_clips
    with TestClient(app(tmp_path)) as client:
        prefix,batch,jobs=seed(client,tmp_path,synthetic_media)
        def fail(*args):raise RuntimeError('模拟磁盘故障')
        monkeypatch.setattr(exporter,'render_clips',fail)
        client.post(prefix+'/exports',json={'batchId':batch});failed=client.get(prefix+'/exports').json()[0]
        assert failed['status']=='failed' and failed['error']=='模拟磁盘故障' and failed['downloadUrl'] is None
        monkeypatch.setattr(exporter,'render_clips',original)
        result=client.post(prefix+'/exports/'+failed['id']+'/retry');assert result.status_code==200,result.text
        rows=client.get(prefix+'/exports').json();assert len(rows)==2
        assert rows[0]['status']=='completed' and rows[0]['retryOf']==failed['id']
        assert rows[1]['status']=='failed'


def test_restart_marks_export_interrupted_and_changed_input_is_not_published(tmp_path,synthetic_media,monkeypatch):
    work=[];monkeypatch.setattr(BackgroundTasks,'add_task',lambda self,fn,*args,**kwargs:work.append((fn,args,kwargs)))
    with TestClient(app(tmp_path)) as client:
        prefix,batch,jobs=seed(client,tmp_path,synthetic_media)
        row=client.post(prefix+'/exports',json={'batchId':batch}).json();assert row['status']=='queued'
        assert client.post(prefix+'/exports',json={'batchId':batch}).json()['id']==row['id'] and len(work)==1
        (tmp_path/'generated'/prefix.split('/')[-1]/'videos'/(jobs[0]+'.mp4')).write_bytes(b'changed-video')
        fn,args,kwargs=work.pop();fn(*args,**kwargs)
        failed=client.get(prefix+'/exports').json()[0];assert failed['status']=='failed' and '输入视频已变化' in failed['error']
        with sqlite3.connect(tmp_path/'mingyan.sqlite3') as db:db.execute("update local_video_exports set status='running'")
    with TestClient(app(tmp_path)) as client:
        interrupted=client.get(prefix+'/exports').json()[0];assert interrupted['status']=='interrupted'
        assert interrupted['id']==row['id'] and interrupted['downloadUrl'] is None


def test_corrupt_video_fails_locally_without_creating_a_download(tmp_path,synthetic_media):
    with TestClient(app(tmp_path)) as client:
        prefix,batch,jobs=seed(client,tmp_path,synthetic_media)
        (tmp_path/'generated'/prefix.split('/')[-1]/'videos'/(jobs[0]+'.mp4')).write_bytes(b'not-a-video')
        assert client.post(prefix+'/exports',json={'batchId':batch}).status_code==200
        row=client.get(prefix+'/exports').json()[0]
        assert row['status']=='failed' and '第1条本地视频无法读取' in row['error'] and not row['downloadUrl']


def test_cross_project_symlink_is_rejected_before_reading_or_exporting(tmp_path,synthetic_media):
    with TestClient(app(tmp_path)) as client:
        prefix,batch,jobs=seed(client,tmp_path,synthetic_media)
        other,_,other_jobs=seed(client,tmp_path,synthetic_media)
        path=tmp_path/'generated'/prefix.split('/')[-1]/'videos'/(jobs[0]+'.mp4')
        path.unlink();make_test_link(path, tmp_path/'generated'/other.split('/')[-1]/'videos'/(other_jobs[0]+'.mp4'))
        assert client.post(prefix+'/exports',json={'batchId':batch}).status_code==409
        assert client.get(prefix+'/exports').json()==[]
