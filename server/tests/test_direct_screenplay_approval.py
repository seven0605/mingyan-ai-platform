"""AI refinement is optional; one explicit human choice can adopt a whole draft."""
import json
import sqlite3

from fastapi.testclient import TestClient
import httpx
import pytest
from server.screenplay_generation import canonical_source_reference
from server.tests.test_longform import Model, app_for, configure, seed, prepare, confirm_outline, revision
from server.tests.test_batch_screenplays import batch_step


def draft(client,count=3):
    configure(client)
    prefix,state=seed(client,''.join(f'第{i}章 来信\n值班员在站台等待来信。\n' for i in range(1,count+1)),count)
    state=confirm_outline(client,prefix,prepare(client,prefix,state))
    for _ in range(count):state=batch_step(client,prefix,state)
    r=client.post(prefix+'/longform/publish',json={**revision(state),'asDraft':True});assert r.status_code==200
    return prefix,client.get(prefix+'/screenplay').json()


@pytest.mark.parametrize('count',[1,30])
def test_one_human_approval_adopts_entire_draft_without_ai_calls_or_false_ai_pass(tmp_path,count):
    model=Model()
    with TestClient(app_for(tmp_path,model)) as client:
        prefix,script=draft(client,count)
        script['episodes'][0]['scenes'][0]['beats'][0]['estimatedSeconds']=150
        saved=client.put(prefix+'/screenplay',json=script);assert saved.status_code==200,saved.text
        script=saved.json();calls=len(model.calls)
        # Old clients without an explicit draft acceptance still cannot silently approve.
        assert client.post(prefix+'/screenplay/approve').status_code==409
        approved=client.post(prefix+'/screenplay/approve',json={'acceptCurrentDraft':True,'expectedUpdatedAt':script['updatedAt']})
        assert approved.status_code==200,approved.text
        body=approved.json();assert body['status']=='approved' and body['approvalBasis']=='human'
        assert all(e['fidelityStatus']=='unchecked' for e in body['episodes'])
        assert body['episodes'][0]['estimatedSeconds']>body['targetSeconds']+10
        assert len(model.calls)==calls
        state=client.get(prefix+'/longform').json()
        assert state['phase']=='complete' and all(e['approved'] for e in state['episodes'])
        assert len(state['episodes'])==count


def test_human_acceptance_cannot_approve_stale_version_or_other_project(tmp_path):
    model=Model()
    with TestClient(app_for(tmp_path,model)) as client:
        prefix,script=draft(client,1);calls=len(model.calls)
        response=client.post(prefix+'/screenplay/approve',json={'acceptCurrentDraft':True,'expectedUpdatedAt':'an-old-version'})
        assert response.status_code==409 and '其他页面更新' in response.json()['detail']
        other,_=seed(client,'第一章 另一项目\n车站的另一封信。',1)
        assert client.post(other+'/screenplay/approve',json={'acceptCurrentDraft':True}).status_code==409
        client.put(prefix+'/source',json={'title':'改过的原文','content':'第一章 来信\n新增事实。'})
        assert client.post(prefix+'/screenplay/approve',json={'acceptCurrentDraft':True}).status_code==409
        assert len(model.calls)==calls


def test_missing_body_cannot_be_approved_even_by_human(tmp_path):
    model=Model()
    with TestClient(app_for(tmp_path,model)) as client:
        prefix,script=draft(client,1)
        with sqlite3.connect(tmp_path/'mingyan.sqlite3') as c:
            row=c.execute('SELECT payload FROM project_screenplays WHERE project_id=?',(script['projectId'],)).fetchone()
            bad=json.loads(row[0]);bad['episodes'][0]['scenes'][0]['beats']=[]
            c.execute('UPDATE project_screenplays SET payload=? WHERE project_id=?',(json.dumps(bad),script['projectId']))
        response=client.post(prefix+'/screenplay/approve',json={'acceptCurrentDraft':True})
        assert response.status_code==409


class RefModel(Model):
    label='不存在的章节'
    def respond(self,request):
        response=super().respond(request);user=self.calls[-1]['messages'][-1]['content']
        if '当前单集剧本' not in user:return response
        body=response.json();reply=json.loads(body['choices'][0]['message']['content'])
        assert '允许的章节标注：' in user and '第1章 来信' in user
        reply['episode']['scenes'][0]['sourceRefs']=[self.label]
        reply['episode']['scenes'][0]['beats'][0]['sourceRef']=self.label
        body['choices'][0]['message']['content']=json.dumps(reply,ensure_ascii=False)
        return httpx.Response(200,json=body)


def test_failed_optional_refinement_keeps_draft_and_does_not_block_confirmation(tmp_path):
    model=RefModel()
    with TestClient(app_for(tmp_path,model)) as client:
        prefix,script=draft(client,1);calls=len(model.calls)
        failed=client.post(prefix+'/screenplay/episodes/1/refine')
        assert failed.status_code==502 and '第1集' in failed.json()['detail']
        assert '可直接确认进入分镜' in failed.json()['detail']
        assert client.get(prefix+'/screenplay').json()==script
        approved=client.post(prefix+'/screenplay/approve',json={'acceptCurrentDraft':True,'expectedUpdatedAt':script['updatedAt']})
        assert approved.status_code==200 and len(model.calls)==calls+1
        assert approved.json()['episodes'][0]['fidelityStatus']=='unchecked'


def test_unique_shortened_chapter_label_is_resolved_without_another_model_call(tmp_path):
    model=RefModel();model.label='第１章'
    with TestClient(app_for(tmp_path,model)) as client:
        prefix,script=draft(client,1);calls=len(model.calls)
        refined=client.post(prefix+'/screenplay/episodes/1/refine')
        assert refined.status_code==200,refined.text
        scene=refined.json()['episodes'][0]['scenes'][0]
        assert scene['sourceRefs']==['第1章 来信'] and scene['beats'][0]['sourceRef']=='第1章 来信'
        assert len(model.calls)==calls+1


def test_reference_repairs_are_unique_and_do_not_guess_unknown_or_ambiguous_titles():
    assert canonical_source_reference('第１章', ['第1章 来信'])=='第1章 来信'
    assert canonical_source_reference('第1章', ['第1章 来信','第1章 另一卷']) is None
    assert canonical_source_reference('第2章', ['第1章 来信']) is None
    assert canonical_source_reference(' ', ['第1章 来信']) is None
