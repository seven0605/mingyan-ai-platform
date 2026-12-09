import sqlite3,json
from fastapi.testclient import TestClient
from server.tests.test_one_click_video import seed_video,VideoModel
from server.tests.test_longform import app_for


def version(client,prefix):
    script=client.get(prefix+'/screenplay').json();boards=client.get(prefix+'/storyboards').json()
    return dict(screenplayUpdatedAt=script['updatedAt'],storyboardUpdatedAt=max(x['updatedAt'] for x in boards))


def test_adopt_and_restore_keep_manual_board_assets_and_all_task_records(tmp_path):
    model=VideoModel(tmp_path)
    with TestClient(app_for(tmp_path,model)) as client:
        prefix,_,_,_=seed_video(client,tmp_path,1);pid=prefix.split('/')[-1]
        with sqlite3.connect(tmp_path/'mingyan.sqlite3') as db:
            row=db.execute('select payload from project_storyboards where project_id=?',(pid,)).fetchone();b=json.loads(row[0]);b['groups'][0]['purpose']='保留的人工修改';db.execute('update project_storyboards set payload=? where project_id=?',(json.dumps(b,ensure_ascii=False),pid))
            asset=db.execute('select payload from project_assets where project_id=?',(pid,)).fetchone()[0]
            tasks=db.execute('select * from video_generation_jobs').fetchall()
        before=client.get(prefix+'/storyboards').json();calls=list(model.network);request=version(client,prefix)
        adopted=client.post(prefix+'/storyboards/adopt-semantic',json=request);assert adopted.status_code==200,adopted.text
        assert adopted.json()['changed'] and adopted.json()['boards'][0]['segmentationVersion']=='semantic-v2'
        history=client.get(prefix+'/storyboards/revisions');assert history.status_code==200
        assert len(history.json())==1
        again=client.post(prefix+'/storyboards/adopt-semantic',json=version(client,prefix));assert again.status_code==200 and not again.json()['changed']
        restored=client.post(prefix+'/storyboards/revisions/'+history.json()[0]['id']+'/restore',json=version(client,prefix));assert restored.status_code==200,restored.text
        after=restored.json()['boards'];assert after[0]['groups']==before[0]['groups']
        assert len(client.get(prefix+'/storyboards/revisions').json())==2
        assert model.network==calls
        with sqlite3.connect(tmp_path/'mingyan.sqlite3') as db:
            assert db.execute('select payload from project_assets where project_id=?',(pid,)).fetchone()[0]==asset
            assert db.execute('select * from video_generation_jobs').fetchall()==tasks


def test_revision_switch_rejects_stale_versions_and_active_generation(tmp_path):
    model=VideoModel(tmp_path)
    with TestClient(app_for(tmp_path,model)) as client:
        prefix,_,_,_=seed_video(client,tmp_path,1);req=version(client,prefix)
        stale={**req,'storyboardUpdatedAt':'stale'}
        assert client.post(prefix+'/storyboards/adopt-semantic',json=stale).status_code==409
        with sqlite3.connect(tmp_path/'mingyan.sqlite3') as db:assert db.execute('select count(*) from storyboard_revisions').fetchone()[0]==0
        stale={**req,'screenplayUpdatedAt':'stale'}
        assert client.post(prefix+'/storyboards/adopt-semantic',json=stale).status_code==409
        other=client.post('/api/projects',json={'name':'另一个项目','description':''}).json()['id']
        adopted=client.post(prefix+'/storyboards/adopt-semantic',json=req).json()
        assert client.post('/api/projects/'+other+'/storyboards/revisions/'+adopted['backupRevisionId']+'/restore',json=req).status_code in (404,409)
        assert client.get('/api/projects/'+other+'/storyboards/revisions').json()==[]


def test_active_project_jobs_prevent_switch_without_any_revision_written(tmp_path,monkeypatch):
    from server.tests.test_one_click_video import deferred,request
    model=VideoModel(tmp_path);deferred(monkeypatch)
    with TestClient(app_for(tmp_path,model)) as client:
        prefix,plan,_,_=seed_video(client,tmp_path,1)
        queued=client.post(prefix+'/video-plan/queue',json=request(plan));assert queued.status_code==200,queued.text
        before=client.get(prefix+'/storyboards').json();calls=list(model.network)
        result=client.post(prefix+'/storyboards/adopt-semantic',json=version(client,prefix));assert result.status_code==409
        assert client.get(prefix+'/storyboards').json()==before
        assert client.get(prefix+'/storyboards/revisions').json()==[] and model.network==calls


def test_mixed_episode_formats_survive_adoption_and_restore(tmp_path):
    model=VideoModel(tmp_path)
    with TestClient(app_for(tmp_path,model)) as client:
        prefix,_,_,_=seed_video(client,tmp_path,2);pid=prefix.split('/')[-1]
        with sqlite3.connect(tmp_path/'mingyan.sqlite3') as db:
            db.execute("update project_storyboards set aspect_ratio='9:16',fps=30 where project_id=? and episode_number=2",(pid,))
        expected=client.get(prefix+'/storyboards/semantic-preview?aspectRatio=9:16').json()['boards'][1]
        calls=list(model.network)
        result=client.post(prefix+'/storyboards/adopt-semantic',json=version(client,prefix));assert result.status_code==200,result.text
        assert result.json()['boards'][1]['groups']==expected['groups']
        with sqlite3.connect(tmp_path/'mingyan.sqlite3') as db:
            assert db.execute('select aspect_ratio,fps from project_storyboards where project_id=? order by episode_number',(pid,)).fetchall()==[('16:9',24),('9:16',30)]
        restored=client.post(prefix+'/storyboards/revisions/'+result.json()['backupRevisionId']+'/restore',json=version(client,prefix));assert restored.status_code==200,restored.text
        assert model.network==calls


def test_changed_source_prevents_restoring_a_revision_from_stale_screenplay(tmp_path):
    model=VideoModel(tmp_path)
    with TestClient(app_for(tmp_path,model)) as client:
        prefix,_,_,_=seed_video(client,tmp_path,1);pid=prefix.split('/')[-1]
        result=client.post(prefix+'/storyboards/adopt-semantic',json=version(client,prefix));assert result.status_code==200,result.text
        before=client.get(prefix+'/storyboards').json();calls=list(model.network)
        with sqlite3.connect(tmp_path/'mingyan.sqlite3') as db:
            db.execute("update project_sources set updated_at='changed' where project_id=?",(pid,))
        restored=client.post(prefix+'/storyboards/revisions/'+result.json()['backupRevisionId']+'/restore',json=version(client,prefix));assert restored.status_code==409,restored.text
        assert client.get(prefix+'/storyboards').json()==before
        assert len(client.get(prefix+'/storyboards/revisions').json())==1 and model.network==calls
