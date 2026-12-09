"""Saving edits must not silently approve a script or request another generation."""
import json
from fastapi.testclient import TestClient
from server.tests.test_longform import Model, app_for, configure, seed, prepare, confirm_outline, advance, revision, confirm_episode


def test_episode_edits_save_as_draft_and_resume_after_restart(tmp_path):
    model=Model()
    with TestClient(app_for(tmp_path,model)) as client:
        configure(client)
        prefix,state=seed(client,'第一章 来信\n值班员在站台等待来信。',2)
        state=confirm_outline(client,prefix,prepare(client,prefix,state))
        state=advance(client,prefix,state)
        item=json.loads(json.dumps(state['episodes'][-1]))
        item['episode']['scenes'][0]['beats'][0]['text']='值班员收起信件，继续等候。'
        count=len(model.calls)
        response=client.put(prefix+'/longform/episodes/1',json={**revision(state),'episode':item['episode'],
                            'continuity':item['continuity'],'approve':False})
        assert response.status_code==200,response.text
        state=response.json()
        assert state['phase']=='episodes' and state['episodes'][0]['approved'] is False
        assert client.post(prefix+'/longform/advance',json=revision(state)).status_code==409
        assert len(model.calls)==count
    with TestClient(app_for(tmp_path,model)) as client:
        state=client.get(prefix+'/longform').json()
        assert state['episodes'][0]['episode']['scenes'][0]['beats'][0]['text']=='值班员收起信件，继续等候。'
        assert state['episodes'][0]['approved'] is False
        state=confirm_episode(client,prefix,state)
        assert state['episodes'][0]['approved'] is True
        assert len(model.calls)==count  # approving only persists local state
        configure(client)  # New app instance intentionally starts with an empty synthetic credential store.
        state=advance(client,prefix,state)
        assert len(state['episodes'])==2


def test_last_episode_draft_does_not_finish_or_publish_batch(tmp_path):
    model=Model()
    with TestClient(app_for(tmp_path,model)) as client:
        configure(client);prefix,state=seed(client,'第一章 来信\n值班员在站台等待来信。',1)
        state=confirm_outline(client,prefix,prepare(client,prefix,state));state=advance(client,prefix,state)
        item=state['episodes'][-1];count=len(model.calls)
        response=client.put(prefix+'/longform/episodes/1',json={**revision(state),**item,'approve':False})
        assert response.status_code==200,response.text
        saved=response.json();assert saved['phase']=='episodes'
        assert client.post(prefix+'/longform/publish',json=revision(saved)).status_code==409
        assert len(model.calls)==count
        saved=confirm_episode(client,prefix,saved)
        assert saved['phase']=='complete' and saved['episodes'][0]['approved'] is True
