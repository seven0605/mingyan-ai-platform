from copy import deepcopy
import json,sqlite3
import pytest
from fastapi.testclient import TestClient
from server.semantic_storyboard import semantic_blueprints,spoken_parts,visible_body_findings
from server.app import ScreenplayEpisode,StoryboardGroup,compile_storyboard_group_prompt
from server.tests.legacy_boards import compile_quick_groups
from server.tests.test_longform import episode,app_for
from server.tests.test_one_click_video import seed_video,VideoModel


def scene(beats):
    return dict(index=1,heading='日 内 站务室',characters=['值班员'],props=[],objective='查明来信内容',estimatedSeconds=sum(b['estimatedSeconds'] for b in beats),sourceRefs=['第1章'],beats=beats)


def beat(text,seconds,kind='action'):
    return dict(text=text,estimatedSeconds=seconds,kind=kind,speaker='值班员' if kind=='dialogue' else '',sourceRef='第1章')


def test_complete_dialogue_moves_to_next_unit_without_chopping_words_or_time():
    line='这封信并不是请假条，是调令。明天开始，你去北站报到。'
    draft={'scenes':[scene([beat('值班员展开信件。',10),beat(line,12,'dialogue')])]}
    bps=semantic_blueprints(draft)
    assert [g['durationSeconds'] for g in bps]==[10,12]
    assert bps[1]['sourceUnits'][0]['text']==line
    assert bps[-1]['endSeconds']==22
    groups=compile_quick_groups(draft,bps,aspect_ratio='16:9')
    assert groups[0]['keyDialogue']=='' and groups[1]['keyDialogue']=='值班员：'+line


def test_long_speech_splits_only_at_punctuation_and_preserves_every_character():
    text='来信已经收到，请你先在这里等候。等我核对完名单，就一起去站台。'
    parts=spoken_parts(text,26,15)
    assert ''.join(t for t,_ in parts)==text and sum(d for _,d in parts)==26
    assert all(0<d<=15 for _,d in parts)
    assert all(t[-1] in '，。' for t,_ in parts[:-1])
    with pytest.raises(ValueError,match='自然句读'):spoken_parts('一段没有句读也不允许按字符切断的完整说明',25,15)


def test_action_chunks_are_balanced_instead_of_creating_one_second_tail():
    bps=semantic_blueprints({'scenes':[scene([beat('值班员整理信件。',16)])]})
    assert [g['durationSeconds'] for g in bps]==[8,8]
    assert not bps[0]['sourceUnits'][0]['continuation'] and bps[1]['sourceUnits'][0]['continuation']


def test_nonspeaking_body_evidence_is_action_only_and_does_not_invent_predicate_names():
    s=scene([beat('医师挑开林守仁尸体的衣物。医师从尸体旁拿起信封，点出尸体受伤的位置。',10),beat('林守仁尸体还在屋里。',5,'dialogue')])
    findings=visible_body_findings(s)
    assert [x['name'] for x in findings]==['林守仁尸体']
    assert findings[0]['evidence']==s['beats'][0]['text']
    assert not visible_body_findings(scene([beat('旁白提到林守仁尸体。',5,'voiceover')]))


def test_compiler_is_idempotent_and_preserves_custom_execution_text():
    draft={'scenes':[scene([beat('值班员展开信件。',10)])]};group=StoryboardGroup.model_validate(compile_quick_groups(draft,semantic_blueprints(draft),aspect_ratio='16:9')[0])
    group.videoPrompt=compile_storyboard_group_prompt(group)
    assert compile_storyboard_group_prompt(group)==group.videoPrompt
    group.videoPrompt='【首帧锁定】用户指定的拍法与构图'
    assert '【模型执行主提示词】'+group.videoPrompt in compile_storyboard_group_prompt(group)


def test_preview_has_no_writes_or_provider_calls_and_reports_missing_visual_body(tmp_path):
    model=VideoModel(tmp_path)
    with TestClient(app_for(tmp_path,model)) as client:
        prefix,plan,_,_=seed_video(client,tmp_path,1);pid=prefix.split('/')[-1]
        with sqlite3.connect(tmp_path/'mingyan.sqlite3') as db:
            row=db.execute('select payload from project_screenplays where project_id=?',(pid,)).fetchone();script=json.loads(row[0]);script['episodes'][0]['scenes'][0]['beats'][0]['text']+='医师查看林守仁尸体。';db.execute('update project_screenplays set payload=? where project_id=?',(json.dumps(script,ensure_ascii=False),pid))
            before={name:db.execute('select * from '+name).fetchall() for name in ('project_screenplays','project_storyboards','project_assets','video_generation_jobs')}
        calls=list(model.network);result=client.get(prefix+'/storyboards/semantic-preview');assert result.status_code==200,result.text
        assert result.json()['persisted'] is False and result.json()['paidCalls']==0
        assert any(x['name']=='林守仁尸体' for x in result.json()['missingCharacters'])
        assert model.network==calls
        with sqlite3.connect(tmp_path/'mingyan.sqlite3') as db:
            assert all(db.execute('select * from '+name).fetchall()==rows for name,rows in before.items())


def test_existing_board_with_omitted_body_is_blocked_before_generation(tmp_path):
    model=VideoModel(tmp_path)
    with TestClient(app_for(tmp_path,model)) as client:
        prefix,_,_,_=seed_video(client,tmp_path,1);pid=prefix.split('/')[-1]
        with sqlite3.connect(tmp_path/'mingyan.sqlite3') as db:
            row=db.execute('select payload from project_storyboards where project_id=?',(pid,)).fetchone();board=json.loads(row[0]);board['groups'][0]['segments'][0]['action']+='医师查看林守仁尸体。';db.execute('update project_storyboards set payload=? where project_id=?',(json.dumps(board,ensure_ascii=False),pid))
        before=list(model.network);plan=client.get(prefix+'/video-plan');assert plan.status_code==200
        assert not plan.json()['items'][0]['ready']
        assert any('林守仁尸体' in reason for reason in plan.json()['items'][0]['blockingReasons'])
        assert model.network==before


def test_h3_jobs_and_cloud_request_follow_semantic_lengths_not_fixed_fifteen(tmp_path,monkeypatch):
    import httpx,re
    from server.tests.test_one_click_video import request,deferred
    from server.app import StoryboardPayload
    class VariableModel(VideoModel):
        def respond(self,req):
            if req.url.path.endswith('/chat/completions'):
                data=json.loads(req.content)
                if 'subject_definitions:' in data['messages'][0]['content']:
                    self.compilations.append(data);seconds=int(re.search(r'Compile the supplied (\d+)-second',data['messages'][-1]['content'])[1])
                    spoken=''
                    user=data['messages'][-1]['content']
                    if '值班员：请等一下。' in user:
                        subject=re.search(r'<Subject (\d+)> = 值班员',user)[1]
                        spoken=f'<Subject {subject}> (S1) says <d>[Chinese] 请等一下。</d>\n'
                    definitions=re.search(r'MANDATORY SUBJECT MAP[^\n]*\n(.*)',user,re.S)[1]
                    prompt='subject_definitions:\n'+definitions+'\nsummary:\n[reference generation]\nretention_analysis:\nfully_preserved\ndetailed_description:\n'+''.join('[Shot '+str(i+1)+']'+(' At 00:'+f'{i*seconds/5:06.3f}' if i else '')+'\nContinue the assigned action.\n'+(spoken if i==0 else '') for i in range(5))+'overall_soundscape:\nAmbient room tone.\nnon_diegetic_music:\nNone.'
                    return httpx.Response(200,json={'choices':[{'message':{'content':prompt}}]})
            return super().respond(req)
    model=VariableModel(tmp_path);work=deferred(monkeypatch)
    with TestClient(app_for(tmp_path,model)) as client:
        prefix,_,_,_=seed_video(client,tmp_path,1);pid=prefix.split('/')[-1]
        with sqlite3.connect(tmp_path/'mingyan.sqlite3') as db:
            script=json.loads(db.execute('select payload from project_screenplays where project_id=?',(pid,)).fetchone()[0]);ep=script['episodes'][0];sc=ep['scenes'][0];sc['beats']=[beat('值班员整理原有信件。',10),beat('请等一下。',12,'dialogue')];sc['estimatedSeconds']=22;ep['estimatedSeconds']=22;ep['scenes']=[sc]
            bps=semantic_blueprints(ep);groups=[StoryboardGroup.model_validate(x) for x in compile_quick_groups(ep,bps,aspect_ratio='16:9')]
            for g in groups:g.videoPrompt=compile_storyboard_group_prompt(g)
            board=StoryboardPayload(segmentationVersion='semantic-v2',episodeNumber=1,episodeTitle=ep['title'],styleBible='synthetic',groups=groups,continuityNotes=['原话连续'])
            db.execute('update project_storyboards set payload=?,total_seconds=22 where project_id=?',(board.model_dump_json(),pid))
        plan=client.get(prefix+'/video-plan').json();response=client.post(prefix+'/video-plan/queue',json=request(plan));assert response.status_code==200,response.text
        with sqlite3.connect(tmp_path/'mingyan.sqlite3') as db:assert [x[0] for x in db.execute('select seconds from video_generation_jobs order by created_at, rowid')]==[10,12]
        fn,args,kw=work.pop();fn(*args,**kw)
        assert len(model.prompts)==2
        assert [x['prompt']['1']['inputs']['length'] for x in model.prompts]==[10,12]


def test_terminal_frame_is_actual_final_frame_not_first_frame_of_tail_window(tmp_path):
    import subprocess,imageio_ffmpeg
    from server.app import extract_video_terminal_frame
    ff=imageio_ffmpeg.get_ffmpeg_exe();video=tmp_path/'last-frame.mp4';image=tmp_path/'actual-terminal.png'
    subprocess.run([ff,'-hide_banner','-loglevel','error','-nostdin','-f','lavfi','-i','color=red:s=64x64:r=24:d=1',
                    '-vf',"drawbox=color=blue:t=fill:enable='eq(n,23)'",'-c:v','libx264','-crf','0','-pix_fmt','yuv420p',str(video)],check=True,timeout=30)
    extract_video_terminal_frame(video,image)
    decoded=subprocess.run([ff,'-hide_banner','-loglevel','error','-nostdin','-i',str(image),'-frames:v','1','-pix_fmt','rgb24','-f','rawvideo','-'],capture_output=True,check=True,timeout=30).stdout
    assert len(decoded)==64*64*3 and decoded[0]<30 and decoded[1]<30 and decoded[2]>200
