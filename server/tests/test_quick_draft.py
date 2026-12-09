import json
import sqlite3

import httpx
from fastapi.testclient import TestClient

from server.tests.test_longform import Model, app_for, configure, seed, revision, episode, continuity
from server.quick_draft import direct_ranges


class DirectModel(Model):
    bad_number = None
    missing_last = False
    omit_continuity = False

    def respond(self, request):
        payload = json.loads(request.content)
        body = json.loads(payload['messages'][-1]['content'])
        assert body['task'] == '直接编写当前批剧本'
        self.calls.append(payload)
        if self.on_call:
            self.on_call()
        if self.fail:
            return httpx.Response(503)
        entries = []
        for assigned in body['assignments']:
            number = assigned['episodeNumber']
            draft = episode(number, assigned['allowedSourceRefs'][0], body['targetSeconds'])
            if number == self.bad_number:
                draft['scenes'][0]['sourceRefs'] = ['第999章 越界']
            entries.append(dict(episode=draft) if self.omit_continuity else dict(episode=draft, continuity=continuity(number)))
        if self.missing_last:
            entries.pop()
        return httpx.Response(200, json={'choices': [{'message': {'content': json.dumps({'episodes': entries}, ensure_ascii=False)}}]})


def start_direct(client, count=10):
    configure(client)
    raw = ''.join(f'第{i}章 来信\n值班员在站台查看信件。\n' for i in range(1, 12))
    prefix, _ = seed(client, raw, count)
    result = client.post(prefix + '/longform', json=dict(generationMode='direct', workflow='chapter-batches',
        episodeCount=count, chaptersPerBatch=10, targetSeconds=60))
    assert result.status_code == 200, result.text
    return prefix, result.json()


def test_direct_ten_episodes_need_four_requests_and_one_local_adoption(tmp_path):
    model = DirectModel()
    with TestClient(app_for(tmp_path, model)) as client:
        prefix, state = start_direct(client)
        assert state['phase'] == 'episodes' and not model.calls
        assert state['analyzedBatches'] == 0 and state['outline'] == []
        for expected in (3, 6, 9, 10):
            result = client.post(prefix + '/longform/advance', json={**revision(state), 'batch': True})
            assert result.status_code == 200, result.text
            state = result.json()
            assert len(state['episodes']) == expected
            assert all(not item['approved'] for item in state['episodes'])
        assert len(model.calls) == 4
        assert all('第11章' not in call['messages'][-1]['content'] for call in model.calls)
        assert json.loads(model.calls[1]['messages'][-1]['content'])['previousContinuity'] == continuity(3)
        published = client.post(prefix + '/longform/publish', json={**revision(state), 'asDraft': True})
        assert published.status_code == 200, published.text
        script = client.get(prefix + '/screenplay').json()
        adopted = client.post(prefix + '/screenplay/approve', json={'acceptCurrentDraft': True, 'expectedUpdatedAt': script['updatedAt']})
        assert adopted.status_code == 200, adopted.text
        assert len(model.calls) == 4
        assert client.get(prefix + '/longform/batch-assets').json()['items']


def test_partial_reply_saves_valid_prefix_and_restart_continues_only_remaining(tmp_path):
    model = DirectModel(); model.bad_number = 2
    with TestClient(app_for(tmp_path, model)) as client:
        prefix, old = start_direct(client, 3)
        result = client.post(prefix + '/longform/advance', json={**revision(old), 'batch': True})
        assert result.status_code == 502
        saved = client.get(prefix + '/longform').json()
        assert len(saved['episodes']) == 1
        assert len(model.calls) == 1
        assert client.post(prefix + '/longform/advance', json={**revision(old), 'batch': True}).status_code == 409
        assert len(model.calls) == 1
    with sqlite3.connect(tmp_path / 'mingyan.sqlite3') as db:
        assert db.execute("select count(*) from longform_model_replies where schema_version='direct-draft-1'").fetchone()[0] == 1
    model.bad_number = None
    with TestClient(app_for(tmp_path, model)) as client:
        configure(client)
        state = client.get(prefix + '/longform').json()
        result = client.post(prefix + '/longform/advance', json={**revision(state), 'batch': True})
        assert result.status_code == 200, result.text
        assert len(result.json()['episodes']) == 3
        assert [a['episodeNumber'] for a in json.loads(model.calls[-1]['messages'][-1]['content'])['assignments']] == [2, 3]


def test_old_run_switch_is_local_preserves_scope_history_and_isolation(tmp_path):
    model = DirectModel()
    with TestClient(app_for(tmp_path, model)) as client:
        prefix, state = seed(client, '第1章 来信\n值班员查看信件。\n第2章 回信\n值班员在站台等待。', 2)
        other, _ = seed(client, '第1章 他乡\n旅行者独自候车。', 1)
        switched = client.post(prefix + '/longform/direct-mode', json=revision(state))
        assert switched.status_code == 200, switched.text
        new = switched.json()
        assert new['runId'] != state['runId'] and new['ranges'] == state['ranges']
        assert new['phase'] == 'episodes' and not model.calls
        assert client.get(other + '/longform').json()['phase'] == 'analysis'
        assert client.post(other + '/longform/direct-mode', json=revision(state)).status_code == 409
        with sqlite3.connect(tmp_path / 'mingyan.sqlite3') as db:
            assert json.loads(db.execute('select payload from project_longform_runs where id=?', (state['runId'],)).fetchone()[0])['phase'] == 'analysis'


def test_direct_input_and_output_groups_are_bounded():
    state = dict(episodes=[], settings=dict(targetSeconds=180, inputBudget=24000), ranges=[
        dict(episodeNumber=n, start=(n-1)*15000, end=n*15000) for n in range(1, 5)])
    assert len(direct_ranges(state)) == 1
    state['settings']['inputBudget'] = 120000
    assert len(direct_ranges(state)) == 2
    assert len(direct_ranges(state, batch=False)) == 1


def test_optional_continuity_format_does_not_discard_valid_screenplay(tmp_path):
    model = DirectModel(); model.omit_continuity = True
    with TestClient(app_for(tmp_path, model)) as client:
        prefix, state = start_direct(client, 3)
        result = client.post(prefix + '/longform/advance', json={**revision(state), 'batch': True})
        assert result.status_code == 200, result.text
        assert len(result.json()['episodes']) == 3
        assert all(entry['episode']['qualityNotes'] for entry in result.json()['episodes'])
        assert all(not entry['approved'] for entry in result.json()['episodes'])
        assert len(model.calls) == 1


def test_direct_late_reply_cannot_overwrite_changed_source(tmp_path):
    model = DirectModel()
    with TestClient(app_for(tmp_path, model)) as client:
        prefix, state = start_direct(client, 3)
        model.on_call = lambda: client.put(prefix + '/source', json={'title': '新版本', 'content': '第1章 新来信\n新的值班员来到站台。'}).raise_for_status()
        result = client.post(prefix + '/longform/advance', json={**revision(state), 'batch': True})
        assert result.status_code == 409, result.text
        saved = client.get(prefix + '/longform').json()
        assert saved['stale'] and saved['episodes'] == []
        assert len(model.calls) == 1
