from fastapi.testclient import TestClient
from server.tests.test_longform import Model,app_for,configure,seed,advance


def test_merge_progress_counts_saved_pairs_and_survives_read(tmp_path):
    model=Model()
    with TestClient(app_for(tmp_path,model)) as client:
        configure(client)
        prefix,state=seed(client,''.join(f'第{i}章 来信\n值班员等待来信。\n' for i in range(1,11)),1)
        for _ in range(10):state=advance(client,prefix,state)
        assert state['phase']=='bible' and state['bibleProgress']=={'completed':0,'total':9}
        state=advance(client,prefix,state)
        assert state['bibleProgress']=={'completed':1,'total':9}
        assert client.get(prefix+'/longform').json()['bibleProgress']==state['bibleProgress']
        for _ in range(30):
            if state['phase']!='bible':break
            before=state['bibleProgress']['completed']
            state=advance(client,prefix,state)
            if state['phase']=='bible':assert before<=state['bibleProgress']['completed']<=9
        assert state['phase']=='outline' and state['bibleProgress'] is None


def test_single_digest_needs_no_paid_merge(tmp_path):
    model=Model()
    with TestClient(app_for(tmp_path,model)) as client:
        configure(client);prefix,state=seed(client,'第一章 来信\n值班员等待来信。',1)
        state=advance(client,prefix,state)
        assert state['bibleProgress']=={'completed':0,'total':0}
        calls=len(model.calls);state=advance(client,prefix,state)
        assert state['phase']=='outline' and len(model.calls)==calls
