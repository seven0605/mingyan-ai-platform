"""All provider calls use MockTransport. No real credentials or cloud jobs."""
import json
import sqlite3
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from fastapi import BackgroundTasks
from fastapi.testclient import TestClient
from server.tests.owner import owner_headers
import server.app as app_module
from server.tests.test_longform import app_for, revision
from server.tests.test_quick_draft import DirectModel, start_direct
from server.tests.test_asset_automation import PNG


class VideoModel(DirectModel):
    def __init__(self, path):
        super().__init__(); self.path = path; self.compilations=[]; self.prompts=[]; self.network=[]; self.fail_compile=0
    def respond(self, request):
        self.network.append(request.url.path)
        if request.url.path == '/system_stats': return httpx.Response(200,json={'system':{}})
        if request.url.path == '/upload/image': return httpx.Response(200,json={'name':'synthetic.png','type':'input','subfolder':''})
        if request.url.path == '/prompt':
            self.prompts.append(json.loads(request.content));return httpx.Response(200,json={'prompt_id':f'mock-{len(self.prompts)}'})
        if request.url.path.startswith('/history/'):
            tid=request.url.path.rsplit('/',1)[1]
            return httpx.Response(200,json={tid:{'status':{'completed':True,'status_str':'success'},'outputs':{'out':{'gifs':[{'filename':'synthetic.mp4','type':'output','subfolder':''}]}}}})
        if request.url.path == '/view': return httpx.Response(200,content=b'synthetic-mp4',headers={'content-type':'video/mp4'})
        data=json.loads(request.content)
        if 'reference_lines' in data: raise AssertionError('Not a provider payload')
        if 'subject_definitions:' in data['messages'][0]['content']:
            # Queue is durable before the first paid call, not held in a SQL tx.
            with sqlite3.connect(self.path/'mingyan.sqlite3') as db:
                assert db.execute('select count(*) from video_prompt_snapshots').fetchone()[0] > 0
                assert db.execute('select count(*) from video_batch_submissions').fetchone()[0] > 0
            self.compilations.append(data)
            if len(self.compilations)==self.fail_compile: return httpx.Response(503)
            prompt='subject_definitions:\nSubject 1 = <Picture 1>\nsummary:\n[reference generation]\nretention_analysis:\nRetain motion.\ndetailed_description:\n'+''.join(f'[Shot {n}]'+(f' At 00:{(n-1)*3:02d}.000' if n>1 else '')+'\nKeep visual continuity.\n' for n in range(1,6))+'overall_soundscape:\nAmbient.\nnon_diegetic_music:\nNone.'
            return httpx.Response(200,json={'choices':[{'message':{'content':prompt}}]})
        return super().respond(request)


def seed_video(client, path, count=2):
    prefix,state=start_direct(client,count)
    while len(state['episodes'])<count:
        r=client.post(prefix+'/longform/advance',json={**revision(state),'batch':True});assert r.status_code==200,r.text;state=r.json()
    assert client.post(prefix+'/longform/publish',json={**revision(state),'asDraft':True}).status_code==200
    script=client.get(prefix+'/screenplay').json()
    assert client.post(prefix+'/screenplay/approve',json={'acceptCurrentDraft':True,'expectedUpdatedAt':script['updatedAt']}).status_code==200
    script=client.get(prefix+'/screenplay').json()
    assert client.post(prefix+'/storyboards/quick-build/all',json={'screenplayUpdatedAt':script['updatedAt']}).status_code==200
    lib=client.post(prefix+'/assets/extract').json()
    for item in lib['items']:
        iid=str(uuid4()); directory=path/'generated'/prefix.split('/')[-1]/item['id'];directory.mkdir(parents=True)
        (directory/(iid+'.png')).write_bytes(PNG)
        item.update(status='confirmed',primaryReferenceImageId=iid,referenceImages=[dict(id=iid,url=f'{prefix}/assets/{item["id"]}/images/{iid}',prompt='synthetic',model='fixture-image',taskId='fixture',aspectRatio='16:9',resolution='1K',createdAt='2026-01-01T00:00:00Z')])
    with sqlite3.connect(path/'mingyan.sqlite3') as db:
        db.execute('UPDATE project_assets SET payload=? WHERE project_id=?',(json.dumps(lib,ensure_ascii=False),prefix.split('/')[-1]))
    workflow={'1':{'class_type':'MiniMaxH3ReferenceToVideo','inputs':{'prompt':'{{prompt}}','length':'{{seconds}}','width':'{{width}}','height':'{{height}}','ref_images.ref_image_0':['2',0]}},'2':{'class_type':'LoadImage','inputs':{'image':'{{reference_1}}'}}}
    assert client.put('/api/settings/comfyui-video', headers=owner_headers(client),json={'baseUrl':'https://cloud.example.invalid','workflowName':'user-selected-workflow','workflowJson':json.dumps(workflow)}).status_code==200
    assert client.put('/api/settings/video-backend', headers=owner_headers(client),json={'activeBackend':'comfyui'}).status_code==200
    plan=client.get(prefix+'/video-plan').json()
    return prefix,plan,state,lib


def request(plan,**extra):
    return dict(autoPrepare=True,storyboardUpdatedAt=plan['storyboardUpdatedAt'],assetLibraryUpdatedAt=plan['assetLibraryUpdatedAt'],**extra)


def deferred(monkeypatch):
    work=[]
    monkeypatch.setattr(BackgroundTasks,'add_task',lambda self,fn,*args,**kwargs:work.append((fn,args,kwargs)))
    monkeypatch.setattr(app_module,'extract_video_terminal_frame',lambda video,dest:dest.write_bytes(PNG))
    return work


def test_one_click_eight_episodes_no_manifest_or_raw_observation_confirmations_and_no_duplicates(tmp_path,monkeypatch):
    model=VideoModel(tmp_path);work=deferred(monkeypatch)
    with TestClient(app_for(tmp_path,model)) as client:
        prefix,plan,state,lib=seed_video(client,tmp_path,8)
        assert len({item['episodeNumber'] for item in plan['items']})==8
        assert all(item['ready'] for item in plan['items']) and not plan['current']
        with sqlite3.connect(tmp_path/'mingyan.sqlite3') as db:
            assert db.execute('select count(*) from project_batch_asset_observations where decision is null').fetchone()[0]>0
            decisions=db.execute('select * from project_batch_asset_observations').fetchall()
        before=list(model.network)
        assert client.get(prefix+'/video-plan').status_code==200
        assert model.network==before and not model.compilations and not model.prompts
        # Coarse clocks can give every job in this batch the same timestamp.
        with monkeypatch.context() as clock:
            timestamp = app_module.utc_now()
            clock.setattr(app_module, 'utc_now', lambda: timestamp)
            response=client.post(prefix+'/video-plan/queue',json=request(plan))
        assert response.status_code==200,response.text
        jobs=response.json();assert len(jobs)==len(plan['items']) and len({job['batchId'] for job in jobs})==1
        assert all(job['status']=='queued' for job in jobs)
        assert not model.compilations and not model.prompts and len(work)==1
        with sqlite3.connect(tmp_path/'mingyan.sqlite3') as db:
            assert db.execute('select * from project_batch_asset_observations').fetchall()==decisions
            assert db.execute("select count(*) from video_prompt_snapshots where status='pending'").fetchone()[0]==len(jobs)
        # Repeat while active returns exactly the original jobs; no network check.
        before=list(model.network)
        again=client.post(prefix+'/video-plan/queue',json=request(plan));assert again.status_code==200,again.text
        assert [job['id'] for job in again.json()]==[job['id'] for job in jobs] and model.network==before
        # Each next episode depends on its real last predecessor, then runs alone.
        fn,args,kwargs=work.pop();fn(*args,**kwargs)
        tasks=client.get(prefix+'/tasks').json();assert all(t['status']=='completed' for t in tasks if t['type']=='video'),tasks
        assert len(model.compilations)==len(jobs)==len(model.prompts)
        done=client.get(prefix+'/video-plan').json();assert done['batchSubmitted'] and done['current']
        assert client.post(prefix+'/video-plan/queue',json=request(done)).status_code==200
        assert not work and len(model.prompts)==len(jobs)
        assert (tmp_path/'generated'/prefix.split('/')[-1]/'videos'/f"{jobs[-1]['id']}-last-frame.png").is_file()


def test_actual_missing_image_names_issue_without_starting_or_writing_a_manifest(tmp_path,monkeypatch):
    model=VideoModel(tmp_path);deferred(monkeypatch)
    with TestClient(app_for(tmp_path,model)) as client:
        prefix,plan,state,lib=seed_video(client,tmp_path)
        ref=plan['items'][0]['assetReferences'][0]
        (tmp_path/'generated'/prefix.split('/')[-1]/ref['assetId']/(ref['imageId']+'.png')).unlink()
        checked=client.get(prefix+'/video-plan').json();assert not checked['items'][0]['ready']
        result=client.post(prefix+'/video-plan/queue',json=request(checked));assert result.status_code==409 and ref['name'] in result.json()['detail']
        assert not model.compilations and not model.prompts
        with sqlite3.connect(tmp_path/'mingyan.sqlite3') as db:
            assert db.execute('select count(*) from video_generation_jobs').fetchone()[0]==0
            assert db.execute('select count(*) from video_production_plans').fetchone()[0]==0


def test_changed_state_missing_image_blocks_only_relevant_asset_and_cannot_bind_old_image(tmp_path,monkeypatch):
    model=VideoModel(tmp_path);deferred(monkeypatch)
    with TestClient(app_for(tmp_path,model)) as client:
        prefix,plan,state,lib=seed_video(client,tmp_path)
        ref=plan['items'][0]['assetReferences'][0]
        with sqlite3.connect(tmp_path/'mingyan.sqlite3') as db:
            row=db.execute('select id from project_batch_asset_observations where run_id=? and name=?',(state['runId'],ref['name'])).fetchone();assert row
            db.execute('update project_batch_asset_observations set decision=? where run_id=? and id=?',(json.dumps(dict(action='changed',assetId=ref['assetId'],imageId='',state='explicit new costume')),state['runId'],row[0]))
        checked=client.get(prefix+'/video-plan').json();assert any('缺少该状态图片' in reason for i in checked['items'] for reason in i['blockingReasons'])
        result=client.post(prefix+'/video-plan/queue',json=request(checked,referenceImageIds={plan['items'][0]['id']:{ref['assetId']:ref['imageId']}}))
        assert result.status_code==409 and not model.prompts


def test_stale_preview_or_foreign_reference_or_discontinuous_selection_cannot_queue(tmp_path,monkeypatch):
    model=VideoModel(tmp_path);deferred(monkeypatch)
    with TestClient(app_for(tmp_path,model)) as client:
        prefix,plan,_,_=seed_video(client,tmp_path)
        body=request(plan);body['assetLibraryUpdatedAt']='stale'
        assert client.post(prefix+'/video-plan/queue',json=body).status_code==409
        body=request(plan,referenceImageIds={plan['items'][0]['id']:{str(uuid4()):str(uuid4())}})
        assert client.post(prefix+'/video-plan/queue',json=body).status_code==422
        body=request(plan,itemIds=[plan['items'][0]['id'],plan['items'][-1]['id']])
        result=client.post(prefix+'/video-plan/queue',json=body);assert result.status_code in (409,422)
        assert not model.prompts and not model.compilations


def test_compilation_failure_pauses_tail_and_successful_prompt_is_reused_on_retry(tmp_path,monkeypatch):
    model=VideoModel(tmp_path);work=deferred(monkeypatch)
    with TestClient(app_for(tmp_path,model)) as client:
        prefix,plan,_,_=seed_video(client,tmp_path)
        response=client.post(prefix+'/video-plan/queue',json=request(plan));assert response.status_code==200,response.text
        model.fail_compile=2
        fn,args,kwargs=work.pop();fn(*args,**kwargs)
        with sqlite3.connect(tmp_path/'mingyan.sqlite3') as db:
            rows=db.execute('select status from video_generation_jobs order by created_at, rowid').fetchall()
            assert rows[0][0]=='completed' and rows[1][0]=='failed' and all(r[0]=='interrupted' for r in rows[2:])
            assert db.execute("select count(*) from video_prompt_snapshots where status='compiled'").fetchone()[0]==1
        assert len(model.prompts)==1 and len(model.compilations)==2
        # Duplicate start retains failure history, never silently retries a paid call.
        assert client.post(prefix+'/video-plan/queue',json=request(plan)).status_code==200
        assert not work and len(model.compilations)==2


def test_successful_compilation_survives_upload_failure_and_explicit_retry(tmp_path,monkeypatch):
    model=VideoModel(tmp_path);work=deferred(monkeypatch);handler=model.respond;fail=[True]
    def respond(req):
        if req.url.path=='/upload/image' and fail[0]:return httpx.Response(503)
        return handler(req)
    model.respond=respond
    with TestClient(app_for(tmp_path,model)) as client:
        prefix,plan,_,_=seed_video(client,tmp_path,1)
        r=client.post(prefix+'/video-plan/queue',json=request(plan));assert r.status_code==200,r.text
        jobs=r.json();fn,args,kwargs=work.pop();fn(*args,**kwargs)
        assert len(model.compilations)==1 and not model.prompts
        with sqlite3.connect(tmp_path/'mingyan.sqlite3') as db:
            saved=db.execute('select prompt from video_generation_jobs where id=?',(jobs[0]['id'],)).fetchone()[0]
            assert saved.startswith('subject_definitions:')
        fail[0]=False
        retry=client.post(prefix+'/tasks/'+jobs[0]['id']+'/retry');assert retry.status_code==200,retry.text
        fn,args,kwargs=work.pop();fn(*args,**kwargs)
        assert len(model.compilations)==len(jobs)==len(model.prompts)  # first prompt compiled once, not twice
        assert all(t['status']=='completed' for t in client.get(prefix+'/tasks').json() if t['type']=='video')
        with sqlite3.connect(tmp_path/'mingyan.sqlite3') as db:
            assert db.execute('select prompt from video_generation_jobs where id=?',(jobs[0]['id'],)).fetchone()[0]==saved


def test_latest_batch_scope_keeps_old_episodes_and_reports_missing_new_boards(tmp_path,monkeypatch):
    model=VideoModel(tmp_path);deferred(monkeypatch)
    with TestClient(app_for(tmp_path,model)) as client:
        prefix,plan,state,_=seed_video(client,tmp_path,8)
        pid=prefix.split('/')[-1]
        with sqlite3.connect(tmp_path/'mingyan.sqlite3') as db:
            row=db.execute('select payload from project_longform_runs where id=?',(state['runId'],)).fetchone()
            current=json.loads(row[0]);current['episodeOffset']=4;current['settings']['episodeCount']=4
            db.execute('update project_longform_runs set payload=? where id=?',(json.dumps(current),state['runId']))
        later=client.get(prefix+'/video-plan').json()
        assert later['batchItemIds'] and all(int(i.split('-')[0][1:])>=5 for i in later['batchItemIds'])
        assert len(later['items'])==len(plan['items'])
        with sqlite3.connect(tmp_path/'mingyan.sqlite3') as db:db.execute('delete from project_storyboards where project_id=? and episode_number=8',(pid,))
        missing=client.get(prefix+'/video-plan').json();assert '第 8 集缺少分镜' in missing['batchIssue']
        result=client.post(prefix+'/video-plan/queue',json=request(missing));assert result.status_code==409 and not model.prompts


@pytest.mark.parametrize('old_status,expected', [('interrupted',200),('queued',409),('running',409)])
def test_other_project_interrupted_history_is_preserved_without_blocking_new_work(tmp_path,monkeypatch,old_status,expected):
    model=VideoModel(tmp_path);work=deferred(monkeypatch)
    with TestClient(app_for(tmp_path,model)) as client:
        prefix,plan,_,_=seed_video(client,tmp_path)
        other=client.post('/api/projects',json={'name':'另一独立项目'}).json()['id']
        ids=[str(uuid4()) for _ in range(3)]
        with sqlite3.connect(tmp_path/'mingyan.sqlite3') as db:
            for job_id in ids:
                db.execute("""INSERT INTO video_generation_jobs(id,project_id,batch_id,plan_item_id,title,prompt,seconds,aspect_ratio,reference_assets,model,backend,status,provider_task_id,created_at,updated_at)
                    VALUES(?,?,?,'e1-g1','历史任务','保留原提示词',15,'16:9','[]','old-user-choice','comfyui',?,'old-provider-id','2026-01-01','2026-01-01')""",(job_id,other,str(uuid4()),old_status))
            before=db.execute('select * from video_generation_jobs where project_id=? order by id',(other,)).fetchall()
        result=client.post(prefix+'/video-plan/queue',json=request(plan));assert result.status_code==expected,result.text
        with sqlite3.connect(tmp_path/'mingyan.sqlite3') as db:
            assert db.execute('select * from video_generation_jobs where project_id=? order by id',(other,)).fetchall()==before
            count=db.execute('select count(*) from video_generation_jobs where project_id=?',(prefix.split('/')[-1],)).fetchone()[0]
        assert count==(len(plan['items']) if expected==200 else 0)
        assert len(work)==(1 if expected==200 else 0)
        assert not model.compilations and not model.prompts


def test_h3_rejected_request_preserves_actionable_error_and_only_stops_original_batch(tmp_path,monkeypatch):
    model=VideoModel(tmp_path);work=deferred(monkeypatch);handler=model.respond;rejected=[]
    def respond(req):
        if req.url.path.endswith('/chat/completions'):
            body=json.loads(req.content)
            if 'subject_definitions:' in body['messages'][0]['content']:
                rejected.append(body)
                return httpx.Response(422,json={'error':{'code':'unsupported_param_combo','message':'temperature is not supported synthetic-test-only'}},headers={'x-request-id':'fixture-422'})
        return handler(req)
    model.respond=respond
    with TestClient(app_for(tmp_path,model)) as client:
        prefix,plan,_,_=seed_video(client,tmp_path,2)
        response=client.post(prefix+'/video-plan/queue',json=request(plan));assert response.status_code==200
        fn,args,kw=work.pop();fn(*args,**kw)
        videos=[task for task in client.get(prefix+'/tasks').json() if task['type']=='video'];failed=next(t for t in videos if t['status']=='failed')
        assert 'unsupported_param_combo' in failed['error'] and 'fixture-422' in failed['error'] and 'synthetic-test-only' not in failed['error']
        assert len(rejected)==1 and not model.prompts
        assert len(videos)==len(plan['items']) and all(t['status']=='interrupted' for t in videos if t['id']!=failed['id'])


def test_unavailable_text_channel_is_free_checked_before_queue_and_preserves_failed_queue_on_retry(tmp_path,monkeypatch):
    model=VideoModel(tmp_path);work=deferred(monkeypatch);handler=model.respond;unavailable=[True];generate_attempts=[]
    def respond(req):
        if req.url.path=='/openapi.json':return httpx.Response(200,json={'paths':{'/v1/pricing-estimate':{}}})
        if req.url.path=='/v1/pricing-estimate':
            if unavailable[0]:return httpx.Response(422,json={'error':{'code':'pinned_channel_unavailable','message':'Selected channel is unavailable; no generation, no charge'}})
            return httpx.Response(200,json={'candidate_count':1})
        if req.url.path.endswith('/chat/completions') and 'subject_definitions:' in json.loads(req.content)['messages'][0]['content']:
            generate_attempts.append(1)
            return httpx.Response(422,json={'error':{'code':'pinned_channel_unavailable','message':'Channel became unavailable'}})
        return handler(req)
    model.respond=respond
    with TestClient(app_for(tmp_path,model)) as client:
        prefix,plan,_,_=seed_video(client,tmp_path,2)
        result=client.post(prefix+'/video-plan/queue',json=request(plan));assert result.status_code==409 and '渠道' in result.json()['detail']
        assert not work and not generate_attempts
        assert client.get('/api/settings/text-model/availability', headers=owner_headers(client)).json()['available'] is False
        assert not any(t['type']=='video' for t in client.get(prefix+'/tasks').json())
        # Once the channel is available, the same submission can be queued.
        unavailable[0]=False
        assert client.get('/api/settings/text-model/availability?refresh=true', headers=owner_headers(client)).json()['available'] is True
        response=client.post(prefix+'/video-plan/queue',json=request(plan));assert response.status_code==200
        fn,args,kw=work.pop();fn(*args,**kw)
        before=client.get(prefix+'/tasks').json();failed=next(t for t in before if t['status']=='failed')
        unavailable[0]=True
        retried=client.post(prefix+'/tasks/'+failed['id']+'/retry');assert retried.status_code==409
        assert client.get(prefix+'/tasks').json()==before and len(generate_attempts)==1 and not work


def test_saved_h3_reply_recovers_format_without_second_paid_format_request(tmp_path,monkeypatch):
    model=VideoModel(tmp_path);work=deferred(monkeypatch);handler=model.respond
    def respond(req):
        response=handler(req)
        if req.url.path.endswith('/chat/completions') and 'subject_definitions:' in json.loads(req.content)['messages'][0]['content']:
            body=response.json();body['choices'][0]['message']['content']='```text\n'+body['choices'][0]['message']['content'].replace('subject_definitions:','## **Subject Definitions:**').replace('summary:','**Summary:**')+'\n```'
            return httpx.Response(200,json=body)
        return response
    model.respond=respond
    with TestClient(app_for(tmp_path,model)) as client:
        prefix,plan,_,_=seed_video(client,tmp_path,1)
        assert client.post(prefix+'/video-plan/queue',json=request(plan)).status_code==200
        fn,args,kw=work.pop();fn(*args,**kw)
        assert len(model.compilations)==len(plan['items'])==len(model.prompts)
        with sqlite3.connect(tmp_path/'mingyan.sqlite3') as db:
            assert db.execute('select count(*) from video_prompt_replies').fetchone()[0]==len(plan['items'])
        assert all(t['status']=='completed' for t in client.get(prefix+'/tasks').json() if t['type']=='video')


def test_incomplete_h3_reply_is_durable_and_retry_reuses_it_without_more_text_calls(tmp_path,monkeypatch):
    model=VideoModel(tmp_path);work=deferred(monkeypatch);handler=model.respond;calls=[]
    def respond(req):
        if req.url.path.endswith('/chat/completions') and 'subject_definitions:' in json.loads(req.content)['messages'][0]['content']:
            calls.append(1)
            return httpx.Response(200,json={'choices':[{'finish_reason':'length','message':{'content':'summary:\nPartial answer','reasoning_content':'NEVER ARCHIVE THIS'}}],'usage':{'completion_tokens':6000}})
        return handler(req)
    model.respond=respond
    with TestClient(app_for(tmp_path,model)) as client:
        prefix,plan,_,_=seed_video(client,tmp_path,1)
        assert client.post(prefix+'/video-plan/queue',json=request(plan)).status_code==200
        fn,args,kw=work.pop();fn(*args,**kw)
        failed=next(t for t in client.get(prefix+'/tasks').json() if t['status']=='failed')
        assert '输出上限' in failed['error'] and len(calls)==1 and not model.prompts
        with sqlite3.connect(tmp_path/'mingyan.sqlite3') as db:
            payload=db.execute('select payload from video_prompt_replies').fetchone()[0]
            assert 'Partial answer' in payload and 'NEVER ARCHIVE' not in payload
        assert client.post(prefix+'/tasks/'+failed['id']+'/retry').status_code==200
        fn,args,kw=work.pop();fn(*args,**kw)
        assert len(calls)==1 and not model.prompts


def test_quality_hold_preserves_output_and_requires_explicit_same_project_fresh_batch(tmp_path,monkeypatch):
    model=VideoModel(tmp_path);work=deferred(monkeypatch)
    with TestClient(app_for(tmp_path,model)) as client:
        prefix,plan,_,_=seed_video(client,tmp_path,2)
        original=client.post(prefix+'/video-plan/queue',json=request(plan)).json()
        batch=original[0]['batchId']
        held=client.post(prefix+'/video-plan/quality-hold',json={'batchId':batch,'reason':'用户反馈人物不匹配'})
        assert held.status_code==200
        before=list(model.network)
        blocked=client.post(prefix+'/video-plan/queue',json=request(plan))
        assert blocked.status_code==409 and model.network==before
        assert client.post(prefix+'/video-plan/queue',json=request(plan,replaceRejectedBatch='other-project')).status_code==409
        assert client.post(prefix+'/video-plan/queue',json=request(plan,replaceRejectedBatch=batch,itemIds=[plan['items'][0]['id']])).status_code==409
        # Original rows and fingerprint remain intact while the new attempt is distinct.
        with sqlite3.connect(tmp_path/'mingyan.sqlite3') as db:
            oldrows=db.execute('select id,reference_assets,provider_task_id from video_generation_jobs where batch_id=?',(batch,)).fetchall()
        replacement=client.post(prefix+'/video-plan/queue',json=request(plan,replaceRejectedBatch=batch))
        assert replacement.status_code==200,replacement.text
        assert replacement.json()[0]['batchId']!=batch
        # Refresh and a repeated normal one-click action reuse the replacement.
        refreshed=client.get(prefix+'/video-plan');assert refreshed.status_code==200
        assert refreshed.json()['batchSubmitted']
        before=list(model.network)
        repeated=client.post(prefix+'/video-plan/queue',json=request(refreshed.json()))
        assert repeated.status_code==200,repeated.text
        assert [x['id'] for x in repeated.json()]==[x['id'] for x in replacement.json()]
        assert model.network==before
        with sqlite3.connect(tmp_path/'mingyan.sqlite3') as db:
            assert db.execute('select id,reference_assets,provider_task_id from video_generation_jobs where batch_id=?',(batch,)).fetchall()==oldrows
        assert not model.compilations and not model.prompts


def test_legacy_truncated_job_restores_snapshot_references_before_upload(tmp_path,monkeypatch):
    model=VideoModel(tmp_path);work=deferred(monkeypatch)
    with TestClient(app_for(tmp_path,model)) as client:
        prefix,plan,_,_=seed_video(client,tmp_path,1)
        queued=client.post(prefix+'/video-plan/queue',json=request(plan));assert queued.status_code==200
        first=queued.json()[0]
        with sqlite3.connect(tmp_path/'mingyan.sqlite3') as db:
            original=json.loads(db.execute('select reference_assets from video_generation_jobs where id=?',(first['id'],)).fetchone()[0]);assert len(original)>1
            # Reproduce a pre-fix job that persisted only one of its real references.
            db.execute('update video_generation_jobs set reference_assets=? where id=?',(json.dumps(original[:1]),first['id']))
        fn,args,kw=work.pop();fn(*args,**kw)
        with sqlite3.connect(tmp_path/'mingyan.sqlite3') as db:
            status,refs=db.execute('select status,reference_assets from video_generation_jobs where id=?',(first['id'],)).fetchone()
            audit=json.loads(db.execute('select payload from video_prompt_snapshots where job_id=?',(first['id'],)).fetchone()[0])['referenceAudit']
        assert status=='completed' and json.loads(refs)==original
        assert len(audit['assigned'])==len(original)
        nodes=model.prompts[0]['prompt']
        h3=next(node for node in nodes.values() if node['class_type']=='MiniMaxH3ReferenceToVideo')
        assert len([key for key in h3['inputs'] if key.startswith('ref_images.')])==len(original)
        assert model.network.count('/upload/image')>=len(original)
