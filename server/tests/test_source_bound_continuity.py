"""Regression coverage for raw-source planning, compact changes and safe failures."""
import json
import re
import sqlite3
import httpx
from fastapi.testclient import TestClient
import pytest
from server.longform import Continuity, ContinuityChanges, merge_continuity
from server.tests.test_longform import Model, app_for, configure, seed, prepare, confirm_outline, revision, continuity
from server.tests.test_batch_screenplays import batch_step


class DeltaModel(Model):
    def __init__(self):
        super().__init__(); self.reply_override = None

    def respond(self, request):
        response = super().respond(request)
        user = self.calls[-1]['messages'][-1]['content']
        if '<script_plan>' not in user or not response.is_success: return response
        plan = json.loads(re.search(r'<script_plan>\s*(.*?)\s*</script_plan>', user, re.S).group(1))
        number = plan['currentOutline']['episodeNumber']; data = response.json()
        body = json.loads(data['choices'][0]['message']['content']); body.pop('continuity')
        body['continuityChanges'] = dict(timeAndPlace=f'第{number}集结束的站台',updates=[],additions=[],removals=[])
        if number == 1:
            body['continuityChanges']['additions'] = [dict(field=key,text=text)
                for key,values in continuity(number).items() if isinstance(values,list) for text in values]
        else:
            body['continuityChanges']['updates'] = [dict(field='characterStates',index=0,text='值班员：制服袖口已湿，未受伤')]
        if self.reply_override: self.reply_override(body)
        data['choices'][0]['message']['content'] = json.dumps(body,ensure_ascii=False)
        return httpx.Response(200,json=data)


def test_planning_receives_exact_slice_not_whole_chapter_digest(tmp_path):
    model = Model();raw = '第一章 来信\n' + ''.join(f'片段{i}：值班员在站台等待来信。\n' for i in range(1,31))
    with TestClient(app_for(tmp_path,model)) as client:
        configure(client);prefix,state=seed(client,raw,6);state=prepare(client,prefix,state);assigned=[]
        for call in model.calls:
            user=json.loads(call['messages'][-1]['content'])
            if 'assignedRanges' in user:
                assert 'sourceDigests' not in user;assigned.extend(user['assignedRanges'])
        assert len(assigned)==6 and ''.join(r['source'] for r in assigned)==raw
        assert all(entry['source']==raw[entry['start']:entry['end']] for entry in assigned)
        assert state['sourceBoundOutlineNumbers']==list(range(1,7))


def test_delta_keeps_human_fact_and_resumes_without_resending_diagnostics(tmp_path):
    model=DeltaModel()
    with TestClient(app_for(tmp_path,model)) as client:
        configure(client);prefix,state=seed(client,'第一章 来信\n值班员等待来信。\n第二章 雨\n值班员站在雨中。',2)
        state=confirm_outline(client,prefix,prepare(client,prefix,state));state=batch_step(client,prefix,state)
        item=state['episodes'][0];item['continuity']['knownInformation'].append('人工确认：站长不知道信件内容')
        item['episode']['qualityNotes']=['旧检查说明不应反复输入'*100]
        state=client.put(prefix+'/longform/episodes/1',json={**revision(state),**item,'approve':False}).json()
        original=json.loads(json.dumps(state['episodes'][0]))
    with TestClient(app_for(tmp_path,model)) as client:
        configure(client);state=client.get(prefix+'/longform').json();state=batch_step(client,prefix,state)
        assert state['episodes'][0]==original
        new=state['episodes'][1]['continuity']
        assert '人工确认：站长不知道信件内容' in new['knownInformation']
        assert new['props']==original['continuity']['props']
        assert new['characterStates']==['值班员：制服袖口已湿，未受伤']
        prompt=model.calls[-1]['messages'][-1]['content'];assert '旧检查说明不应反复输入' not in prompt
        plan=json.loads(re.search(r'<script_plan>\s*(.*?)\s*</script_plan>',prompt,re.S).group(1))
        assert 'scenes' not in plan['previousEpisode'] and 'lastScene' in plan['previousEpisode']
        assert plan['nextOutline']==[] and not state['episodes'][1]['episode']['qualityNotes']


def test_legacy_resume_ignores_misaligned_outline_without_overwriting_old_episodes(tmp_path):
    model=DeltaModel()
    with TestClient(app_for(tmp_path,model)) as client:
        configure(client);prefix,state=seed(client,'第一章 来信\n值班员等待来信。\n第二章 归途\n值班员离开站台。',2)
        state=confirm_outline(client,prefix,prepare(client,prefix,state));state=batch_step(client,prefix,state)
        first=json.loads(json.dumps(state['episodes'][0]))
        with sqlite3.connect(tmp_path/'mingyan.sqlite3') as c:
            raw=json.loads(c.execute('SELECT payload FROM project_longform_runs WHERE id=?',(state['runId'],)).fetchone()[0])
            raw.pop('sourceBoundOutlineNumbers');raw['outline'][1]['conflict']='不在本集原文的错误未来情节'
            c.execute('UPDATE project_longform_runs SET payload=? WHERE id=?',(json.dumps(raw),state['runId']))
        state=batch_step(client,prefix,state);prompt=model.calls[-1]['messages'][-1]['content']
        assert '错误未来情节' not in prompt and '旧规划未按本集原文切片' in prompt
        assert state['episodes'][0]==first


@pytest.mark.parametrize('fault,expected',[
    (lambda b:b.pop('episode'),'episode'),
    (lambda b:b['continuityChanges'].update(updates=[dict(field='props',index=999,text='不可应用')]),'props[999]'),
    (lambda b:b['continuityChanges'].update(timeAndPlace='敏感输入不得回显'*100),'continuityChanges.timeAndPlace'),
    (lambda b:b['episode']['scenes'][0]['beats'][0].pop('text'),'episode.scenes.0.beats.0.text'),
])
def test_bad_model_fields_are_named_without_echoing_input_or_losing_progress(tmp_path,fault,expected):
    model=DeltaModel()
    with TestClient(app_for(tmp_path,model)) as client:
        configure(client);prefix,state=seed(client,'第一章 来信\n值班员在站台等待来信。',1)
        state=confirm_outline(client,prefix,prepare(client,prefix,state));model.reply_override=fault
        failed=client.post(prefix+'/longform/advance',json={**revision(state),'batch':True})
        assert failed.status_code in [422,502] and expected in failed.json()['detail']
        assert '敏感输入不得回显' not in failed.text
        assert client.get(prefix+'/longform').json()['revision']==state['revision']


def test_continuity_changes_are_atomic_and_do_not_mutate_input():
    old=continuity(1);original=json.loads(json.dumps(old))
    delta=ContinuityChanges(timeAndPlace='雨后站台',updates=[dict(field='props',index=0,text='信件交给站长')],
        additions=[dict(field='knownInformation',text='站长知道列车晚点')],removals=[dict(field='unresolvedThreads',index=0)])
    merged=merge_continuity(old,delta)
    assert old==original and merged['props']==['信件交给站长']
    assert merged['unresolvedThreads']==[] and len(merged['knownInformation'])==2
    delta.removals.append(type(delta.removals[0])(field='props',index=0))
    with pytest.raises(ValueError,match='重复'): merge_continuity(old,delta)
    assert old==original


def test_legacy_snapshot_can_keep_long_fact_and_more_than_forty_items():
    old=continuity(1);old['knownInformation']=['累计事实。'*180]+[f'站长不知道第{i}封信的内容' for i in range(45)]
    assert Continuity.model_validate(old).model_dump()==old
