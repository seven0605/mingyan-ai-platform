import json
import sqlite3
import pytest
from fastapi.testclient import TestClient
from server.tests.test_asset_automation import AssetsModel, seed_assets
from server.tests.test_longform import app_for, Store


def setup_plan(client):
    prefix,_=seed_assets(client,1);script=client.get(prefix+'/screenplay').json()
    r=client.post(prefix+'/storyboards/quick-build/all',json={'screenplayUpdatedAt':script['updatedAt']});assert r.status_code==200,r.text
    return prefix,r.json()


def test_blank_model_preview_is_blocked_not_500_and_never_reads_credentials(tmp_path,monkeypatch):
    model=AssetsModel()
    with TestClient(app_for(tmp_path,model)) as client:
        prefix,boards=setup_plan(client);calls=len(model.calls)
        monkeypatch.setattr(Store,'get',lambda *a:(_ for _ in ()).throw(AssertionError('Preview must not read secrets')))
        result=client.get(prefix+'/video-plan');assert result.status_code==200,result.text
        items=result.json()['items'];assert items and all(i['targetModel']=='' and not i['ready'] for i in items)
        assert all(any('尚未设置视频模型或工作流' in reason for reason in i['blockingReasons']) for i in items)
        assert client.post(prefix+'/video-plan',json={'itemIds':[items[0]['id']]}).status_code==409
        assert client.get(prefix+'/storyboards').json()==boards
        assert len(model.calls)==calls and client.get(prefix+'/tasks').json()==[]


@pytest.mark.parametrize('backend',['api','comfyui'])
def test_late_configuration_supplies_preview_target_without_rewriting_shots(tmp_path,monkeypatch,backend):
    model=AssetsModel()
    with TestClient(app_for(tmp_path,model)) as client:
        prefix,boards=setup_plan(client);calls=len(model.calls)
        with sqlite3.connect(tmp_path/'mingyan.sqlite3') as c:
            c.execute("INSERT INTO model_settings(kind,base_url,model,updated_at) VALUES('video-backend','',?,'fixture')",(backend,))
            if backend=='api':
                c.execute("INSERT INTO model_settings(kind,base_url,model,updated_at) VALUES('video','https://not-called.invalid','user-video-choice','fixture')")
                label='user-video-choice'
            else:
                c.execute("INSERT INTO comfyui_video_settings(id,base_url,workflow_name,workflow_json,allow_insecure_tls,updated_at) VALUES(1,'https://not-called.invalid','用户选择的工作流','{}',0,'fixture')")
                label='用户选择的工作流'
        monkeypatch.setattr(Store,'get',lambda *a:(_ for _ in ()).throw(AssertionError('No secrets during preview')))
        result=client.get(prefix+'/video-plan');assert result.status_code==200,result.text
        assert all(i['targetModel']==label for i in result.json()['items'])
        assert not any('尚未设置视频模型或工作流' in reason for i in result.json()['items'] for reason in i['blockingReasons'])
        assert client.get(prefix+'/storyboards').json()==boards and len(model.calls)==calls
        with sqlite3.connect(tmp_path/'mingyan.sqlite3') as c:
            c.execute("UPDATE model_settings SET model='changed-choice' WHERE kind='video'")
        again=client.get(prefix+'/video-plan');assert again.status_code==200
        if backend=='api':assert all(i['targetModel']=='changed-choice' for i in again.json()['items'])
        assert client.get(prefix+'/tasks').json()==[]


def test_explicit_storyboard_model_kept_over_global_default(tmp_path):
    model=AssetsModel()
    with TestClient(app_for(tmp_path,model)) as client:
        prefix,boards=setup_plan(client)
        with sqlite3.connect(tmp_path/'mingyan.sqlite3') as c:
            c.execute("UPDATE project_storyboards SET target_model='project-specific-choice' WHERE project_id=?",(prefix.split('/')[-1],))
            c.execute("INSERT INTO model_settings(kind,base_url,model,updated_at) VALUES('video','','global-choice','fixture')")
        r=client.get(prefix+'/video-plan');assert r.status_code==200,r.text
        assert all(i['targetModel']=='project-specific-choice' for i in r.json()['items'])
