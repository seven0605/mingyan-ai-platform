import hashlib
from pathlib import Path
import httpx
import pytest
from fastapi.testclient import TestClient
from server.h3_user_template import TEMPLATE_PATH,USER_LIVE_ACTION_TEMPLATE,user_h3_template_info
from server.h3_prompting import build_h3_reference_messages
from server.tests.test_longform import app_for
from server.tests.test_one_click_video import VideoModel,seed_video,request,deferred


def messages(style='live-action',continuity=False,seconds=15):
    return build_h3_reference_messages(reference_lines=['<Picture 1>: 值班员'],source_timeline='值班员：请站到黄线后。',literal_lock_block='',has_continuity=continuity,seconds=seconds,aspect_ratio='9:16',visual_standard=style,costume_era='auto',director_skill='LEGACY_DIRECTOR_SENTINEL',user_template=USER_LIVE_ACTION_TEMPLATE)


def test_original_template_bytes_are_pinned_and_visible_without_credentials(tmp_path):
    assert hashlib.sha256(TEMPLATE_PATH.read_bytes()).hexdigest()=='adf72469ddf130c558f1097d63ef29b9b2e9b35a428bbe115c6e051dc25f2a4f'
    class NoNetwork:
        def respond(self,req):raise AssertionError('No provider access allowed')
    with TestClient(app_for(tmp_path,NoNetwork())) as client:
        response=client.get('/api/prompt-templates/h3');assert response.status_code==200
        assert response.json()==user_h3_template_info()
        assert response.json()['content']==USER_LIVE_ACTION_TEMPLATE


def test_live_action_uses_selected_template_and_maps_seven_modules_to_h3_once():
    system,user=[x['content'] for x in messages()]
    assert USER_LIVE_ACTION_TEMPLATE in system and system.count(USER_LIVE_ACTION_TEMPLATE)==1
    assert 'LEGACY_DIRECTOR_SENTINEL' not in system
    assert 'Do not use a fixed shot count' in system and 'one continuous shot' in system
    assert 'Put literal dialogue ONLY' in system and 'starting at S1' in system
    assert 'six native H3 sections' in system and 'return two parallel copies' not in system
    assert '15-second' in user and '9:16' in user and 'Story period is unspecified' in user
    assert '值班员：请站到黄线后。' in user


def test_animation_and_first_frame_contract_remain_project_scoped():
    animated=messages('guofeng-3d')[0]['content']
    assert 'LEGACY_DIRECTOR_SENTINEL' in animated and USER_LIVE_ACTION_TEMPLATE not in animated
    continued=messages(continuity=True)[0]['content']
    assert 'Only <Picture 1> is the exact prior terminal frame' in continued
    assert 'opening exception' in continued and '0.8-1.0 seconds' in continued
    fresh=messages()[0]['content']
    assert 'NO exact first-frame anchor is supplied' in fresh
    assert 'Only <Picture 1> is the exact prior terminal frame' not in fresh


def test_actual_video_compiler_injects_user_template_without_paid_calls(tmp_path,monkeypatch):
    import server.app as app_module
    model=VideoModel(tmp_path);work=deferred(monkeypatch)
    with TestClient(app_for(tmp_path,model)) as client:
        prefix,plan,_,_=seed_video(client,tmp_path,1)
        response=client.post(prefix+'/video-plan/queue',json=request(plan));assert response.status_code==200,response.text
        # Changing the current template after queueing must not alter this batch.
        monkeypatch.setattr(app_module,'USER_LIVE_ACTION_TEMPLATE','A_LATER_VERSION')
        fn,args,kw=work.pop();fn(*args,**kw)
        assert model.compilations
        assert all(USER_LIVE_ACTION_TEMPLATE in x['messages'][0]['content'] for x in model.compilations)
        assert all(t['status']=='completed' for t in client.get(prefix+'/tasks').json() if t['type']=='video')
