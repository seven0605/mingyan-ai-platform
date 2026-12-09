import re,json,sqlite3
import pytest,httpx
from fastapi.testclient import TestClient
from server.h3_execution import exact_dialogue,validate_speech_execution,EXECUTION_RULES
from server.tests.test_one_click_video import VideoModel,seed_video,request,deferred
from server.tests.test_longform import app_for

REFS=[dict(assetId='a',logicalId='a',name='值班员',assetKind='character',role='state'),
      dict(assetId='b',logicalId='b',name='站长',assetKind='character',role='state')]


def prompt(body,sound='Rain.',definitions='Supplied references.'):
    return f'subject_definitions:\n{definitions}\nsummary:\n[reference generation]\nretention_analysis:\nKeep design.\ndetailed_description:\n{body}\noverall_soundscape:\n{sound}\nnon_diegetic_music:\nNone.'


def test_single_shot_and_separate_subject_speaker_numbers_are_valid():
    validate_speech_execution(prompt('[Shot 1] <Subject 2> (S1) says <d>[Chinese] 请稍等。</d>'),[('站长','请稍等。')],REFS)
    validate_speech_execution(prompt('[Shot 1] <Subject 1> (S1) sobs. <Subject 2> (S2) says <d>[Chinese] 请稍等。</d>'),[('站长','请稍等。')],REFS)


@pytest.mark.parametrize('words',['请等。','请稍等。请稍等。','请稍等。再见。','稍请等。'])
def test_source_is_an_exact_sequence_not_a_substring(words):
    assert not exact_dialogue(f'<d>[Chinese] {words}</d>',['请稍等。'])


def test_silent_source_rejects_added_speech():
    with pytest.raises(ValueError,match='增删|加词'):
        validate_speech_execution(prompt('[Shot 1] <Subject 1> (S1) says <d>[Chinese] 再见。</d>'),[],REFS)


@pytest.mark.parametrize('body,sound,error',[
 ('[Shot 1] He speaks the words in overall_soundscape.','<d>[Chinese] 请稍等。</d>','对应镜头'),
 ('[Shot 1] <Subject 2> (S2) says <d>[Chinese] 请稍等。</d>','Rain.','从S1'),
 ('[Shot 1] <Subject 1> (S1) says <d>[Chinese] 请稍等。</d>','Rain.','原文角色'),
 ('[Shot 1] He says <d>[Chinese] 请稍等。</d>','Rain.','绑定'),
 ('<Subject 2> (S1) says <d>[Chinese] 请稍等。</d>\n[Shot 1] Action.','Rain.','具体镜头'),
])
def test_unsafe_native_placement_or_binding_is_rejected(body,sound,error):
    with pytest.raises(ValueError,match=error):
        validate_speech_execution(prompt(body,sound),[('站长','请稍等。')],REFS)


def test_cross_cut_chunks_require_paired_markers_without_repeating_words():
    body=('[Shot 1] <Subject 1> (S1) says <d>[Chinese] 请在这里等我，<scenetrans></d>\n'
          '[Shot 2] At 00:03.000 <Subject 1> (S1) off-screen continues <d>[Chinese] <scenetrans>我马上回来。</d>')
    entries=[('值班员','请在这里等我，我马上回来。')]
    validate_speech_execution(prompt(body),entries,REFS)
    with pytest.raises(ValueError,match='成对'):
        validate_speech_execution(prompt(body.replace('<scenetrans>','')),entries,REFS)


def test_two_separate_lines_across_cut_do_not_need_continuation_tokens():
    body=('[Shot 1] <Subject 1> (S1) says <d>[Chinese] 请稍等。</d>\n'
          '[Shot 2] At 00:03.000 <Subject 2> (S2) says <d>[Chinese] 好的。</d>')
    validate_speech_execution(prompt(body),[('值班员','请稍等。'),('站长','好的。')],REFS)
    with pytest.raises(ValueError,match='不同人物'):
        validate_speech_execution(prompt(body.replace('(S2)','(S1)')),[('值班员','请稍等。'),('站长','好的。')],REFS)


def test_exact_attributed_offscreen_voice_can_have_no_visual_subject():
    validate_speech_execution(prompt('[Shot 1] 播音员 (S1) says in an off-screen voiceover <d>[Chinese] 请稍等。</d>'),[('播音员','请稍等。')],REFS)


def test_wrong_cached_compilation_never_reaches_upload_or_gpu_or_paid_text(tmp_path,monkeypatch):
    model=VideoModel(tmp_path);work=deferred(monkeypatch)
    with TestClient(app_for(tmp_path,model)) as client:
        prefix,plan,_,_=seed_video(client,tmp_path,1)
        response=client.post(prefix+'/video-plan/queue',json=request(plan));assert response.is_success
        with sqlite3.connect(tmp_path/'mingyan.sqlite3') as db:
            jobs=db.execute('SELECT id FROM video_generation_jobs WHERE project_id=?',(prefix.rsplit('/',1)[1],)).fetchall()
            for (jid,) in jobs:
                row=db.execute('SELECT payload FROM video_prompt_snapshots WHERE job_id=?',(jid,)).fetchone()
                frozen=json.loads(row[0]);frozen['items'][0]['prompt']+='\n【关键对白】值班员：请稍等。\n【禁止项】无'
                db.execute("UPDATE video_prompt_snapshots SET status='compiled',payload=? WHERE job_id=?",(json.dumps(frozen,ensure_ascii=False),jid))
                db.execute('UPDATE video_generation_jobs SET prompt=? WHERE id=?',(prompt('[Shot 1] Says the line.','<d>[Chinese] 请稍等。</d>'),jid))
        fn,args,kw=work.pop();fn(*args,**kw)
        assert not model.compilations and not model.prompts
        assert '/upload/image' not in model.network
        tasks=[x for x in client.get(prefix+'/tasks').json() if x['type']=='video']
        assert any(x['status']=='failed' and '对应镜头' in x['error'] for x in tasks)


def test_action_rules_do_not_claim_pixel_or_audio_verification():
    assert 'text compiler' in EXECUTION_RULES and 'cannot inspect pixels' in EXECUTION_RULES
    assert 'Showing an object is not handing it over' in EXECUTION_RULES
    assert 'specific support carrying a body/object' in EXECUTION_RULES


def test_valid_single_shot_speech_passes_real_compiler_binding_and_gpu_once(tmp_path,monkeypatch):
    from server.h3_references import authoritative_subject_definitions
    from server.h3_execution import subject_names
    class SpeechModel(VideoModel):
        refs=[]
        owner=''
        def respond(self,req):
            result=super().respond(req)
            if req.url.path.endswith('/chat/completions') and self.compilations and 'subject_definitions:' in json.loads(req.content)['messages'][0]['content']:
                n=subject_names(self.refs)[self.owner]
                content=prompt(f'[Shot 1] One continuous shot. <Subject {n}> (S1) says <d>[Chinese] 请稍等。</d> The camera remains fixed.',definitions=authoritative_subject_definitions(self.refs))
                return httpx.Response(200,json={'choices':[{'message':{'content':content},'finish_reason':'stop'}]})
            return result
    model=SpeechModel(tmp_path);work=deferred(monkeypatch)
    with TestClient(app_for(tmp_path,model)) as client:
        prefix,plan,_,_=seed_video(client,tmp_path,1)
        response=client.post(prefix+'/video-plan/queue',json=request(plan,testClipCount=1));assert response.is_success,response.text
        with sqlite3.connect(tmp_path/'mingyan.sqlite3') as db:
            jid,refs=db.execute('SELECT id,reference_assets FROM video_generation_jobs WHERE project_id=?',(prefix.rsplit('/',1)[1],)).fetchone()
            model.refs=json.loads(refs);model.owner=next(iter(subject_names(model.refs)))
            frozen=json.loads(db.execute('SELECT payload FROM video_prompt_snapshots WHERE job_id=?',(jid,)).fetchone()[0])
            text=frozen['items'][0]['prompt'];contract='【关键对白】'+model.owner+'：请稍等。\n'
            if '【关键对白】' in text:text=re.sub(r'【关键对白】.*?(?=\n\s*【|\Z)',lambda _:contract,text,flags=re.S)
            else:text+='\n'+contract
            frozen['items'][0]['prompt']=text
            db.execute('UPDATE video_prompt_snapshots SET payload=? WHERE job_id=?',(json.dumps(frozen,ensure_ascii=False),jid))
        fn,args,kw=work.pop();fn(*args,**kw)
        assert len(model.compilations)==1 and len(model.prompts)==1
        tasks=[x for x in client.get(prefix+'/tasks').json() if x['type']=='video']
        assert len(tasks)==1 and tasks[0]['status']=='completed',tasks
