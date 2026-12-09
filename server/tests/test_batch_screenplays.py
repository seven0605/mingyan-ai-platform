import json
from concurrent.futures import ThreadPoolExecutor
from fastapi.testclient import TestClient
import pytest
from server.tests.test_longform import Model,app_for,configure,seed,prepare,confirm_outline,revision


def start(client,count=3):
    configure(client)
    raw=''.join(f'第{i}章 来信\n值班员在站台等待来信。\n' for i in range(1,count+1))
    prefix,state=seed(client,raw,count)
    return prefix,confirm_outline(client,prefix,prepare(client,prefix,state))


def batch_step(client,prefix,state):
    response=client.post(prefix+'/longform/advance',json={**revision(state),'batch':True})
    assert response.status_code==200,response.text
    return response.json()


@pytest.mark.parametrize('count',[3,10])
def test_all_episodes_generate_with_draft_continuity_and_one_final_approval(tmp_path,count):
    model=Model()
    with TestClient(app_for(tmp_path,model)) as client:
        prefix,state=start(client,count)
        other,_=seed(client,'第一章 另一项目\n无关原文。',1)
        for number in range(1,count+1):
            before=len(model.calls);state=batch_step(client,prefix,state)
            assert len(model.calls)==before+1
            assert all(not item['approved'] for item in state['episodes'])
            if number>1:
                prompt=model.calls[-1]['messages'][-1]['content']
                assert f'第{number-1}集结束的站台' in prompt
                assert 'batch-draft-pending-review' in prompt
        assert state['phase']=='episodes' and state['batchGeneration'] is True
        response=client.post(prefix+'/longform/publish',json={**revision(state),'asDraft':True})
        assert response.status_code==200,response.text
        state=response.json()
        assert state['phase']=='batch_review' and state['batchReviewPending'] is True
        assert all(not entry['approved'] for entry in state['episodes'])
        assert client.get(prefix+'/screenplay').json()['status']=='draft'
        assert client.post(prefix+'/screenplay/approve').status_code==409
        assert client.get(other+'/screenplay').json() is None
        for number in range(1,count+1):
            result=client.post(prefix+f'/screenplay/episodes/{number}/refine')
            assert result.status_code==200,result.text
        calls=len(model.calls)
        approved=client.post(prefix+'/screenplay/approve');assert approved.status_code==200,approved.text
        state=client.get(prefix+'/longform').json()
        assert state['phase']=='complete' and not state['batchReviewPending']
        assert all(entry['approved'] for entry in state['episodes'])
        assert len(model.calls)==calls  # One aggregate confirmation is purely local.
        assert state['revision']>response.json()['revision']


def test_batch_failure_restart_resumes_without_regenerating_saved_episodes(tmp_path):
    model=Model()
    with TestClient(app_for(tmp_path,model)) as client:
        prefix,state=start(client,3);state=batch_step(client,prefix,state)
        first=json.loads(json.dumps(state['episodes'][0]));calls=len(model.calls)
        model.fail=True
        failed=client.post(prefix+'/longform/advance',json={**revision(state),'batch':True})
        assert failed.status_code==502
        assert client.get(prefix+'/longform').json()['episodes']==[first]
    model.fail=False
    with TestClient(app_for(tmp_path,model)) as client:
        configure(client);state=client.get(prefix+'/longform').json()
        assert len(state['episodes'])==1
        state=batch_step(client,prefix,state)
        assert state['episodes'][0]==first and len(state['episodes'])==2
        assert state['episodes'][1]['episode']['episodeNumber']==2
        # A stale duplicate cannot submit another model request.
        count=len(model.calls)
        assert client.post(prefix+'/longform/advance',json={**revision(state),'revision':state['revision']-1,'batch':True}).status_code==409
        assert len(model.calls)==count
        # Partial results cannot be published as a complete batch.
        assert client.post(prefix+'/longform/publish',json={**revision(state),'asDraft':True}).status_code==409


def test_batch_draft_cannot_open_next_chapters_before_human_approval(tmp_path):
    model=Model()
    with TestClient(app_for(tmp_path,model)) as client:
        prefix,state=start(client,1)
        # Reconfigure before generating to exercise the chapter-batch production gate.
        state=client.post(prefix+'/longform',json={'workflow':'chapter-batches','chaptersPerBatch':1,'episodeCount':1,'targetSeconds':60}).json()
        state=confirm_outline(client,prefix,prepare(client,prefix,state));state=batch_step(client,prefix,state)
        state=client.post(prefix+'/longform/publish',json={**revision(state),'asDraft':True}).json()
        assert client.post(prefix+'/longform/next-batch',json={**revision(state),'episodeCount':1,'productionConfirmed':True}).status_code==409
