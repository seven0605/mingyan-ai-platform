"""Offline regressions for auxiliary digest notes and resumable reply recovery."""
import json
import sqlite3

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from server.longform import Digest, validation_summary
from server.tests.test_longform import Model, app_for, configure, seed, advance, prepare, revision


@pytest.mark.parametrize('timeline', [[], None, '', {}, '  \n '])
def test_background_without_events_does_not_invent_a_timeline(timeline):
    assert Digest.model_validate({'summary': '背景介绍', 'timeline': timeline}).timeline == []
    assert Digest(summary='背景介绍').timeline == []


def test_auxiliary_notes_keep_all_facts_beyond_old_limits():
    notes = ['第%d章：' % i + '完整事件。' * 200 for i in range(75)]
    data = Digest(summary='故事摘要' * 1000, **{key: notes for key in
        ['characters', 'relationships', 'timeline', 'openThreads', 'worldRules']})
    assert len(data.summary) == 4000
    for key in ['characters', 'relationships', 'timeline', 'openThreads', 'worldRules']:
        assert getattr(data, key) == notes


def test_text_json_and_structured_events_preserve_order_and_metadata():
    record = {'chapter': 3, 'event': '收到来信', 'actor': '值班员', 'sourceRef': '第3章', 'extra': {'prop': '信件'}}
    data = Digest(summary='摘要', timeline=['第一章：出发\n第二章：等待', record,
        json.dumps(['第四章：归来'], ensure_ascii=False), {'第五章': '拆信', '第六章': '回信'}])
    assert data.timeline[:2] == ['第一章：出发', '第二章：等待']
    assert json.loads(data.timeline[2]) == record
    assert data.timeline[3] == '第四章：归来'
    assert [json.loads(value) for value in data.timeline[4:]] == [{'第五章': '拆信'}, {'第六章': '回信'}]


def test_invalid_scalar_reports_field_without_leaking_input():
    with pytest.raises(ValidationError) as caught:
        Digest.model_validate({'summary': '摘要', 'timeline': ['private-model-text', 123456789]})
    message = validation_summary(caught.value)
    assert '剧情时间线（timeline）' in message
    assert '内容不是可识别的文本记录' in message
    assert 'private-model-text' not in message and '123456789' not in message


class DigestModel(Model):
    def __init__(self):
        super().__init__()
        self.timeline = [{'chapter': i + 1, 'event': f'事件{i + 1}', 'sourceRef': f'第{i + 1}章'} for i in range(75)]

    def respond(self, request):
        response = super().respond(request)
        data = json.loads(response.json()['choices'][0]['message']['content'])
        target = data.get('digest', data)
        if 'summary' in target:
            target['timeline'] = self.timeline
        return httpx.Response(200, json={'choices': [{'finish_reason': 'stop', 'message': {'content': json.dumps(data, ensure_ascii=False)}}]})


def stored_run(path, run_id):
    with sqlite3.connect(path / 'mingyan.sqlite3') as db:
        return json.loads(db.execute('SELECT payload FROM project_longform_runs WHERE id=?', (run_id,)).fetchone()[0])


def test_fourth_chunk_recovers_cached_reply_without_restarting_or_model_call(tmp_path):
    model = DigestModel()
    content = ''.join(f'第{i}章 来信\n' + '值班员在站台等待来信。' * 850 + '\n' for i in range(1, 6))
    with TestClient(app_for(tmp_path, model)) as client:
        configure(client)
        prefix, state = seed(client, content, 5)
        assert len(state['batches']) > 3
        for _ in range(3):
            state = advance(client, prefix, state)
        previous = stored_run(tmp_path, state['runId'])['digests']
        assert len(previous) == 3
        model.timeline = 123456789
        failed = client.post(prefix + '/longform/advance', json=revision(state))
        assert failed.status_code == 502
        assert '剧情时间线（digest.timeline）' in failed.json()['detail']
        assert '回复已保留' in failed.json()['detail']
        assert '123456789' not in failed.text
        calls = len(model.calls)
        saved = client.get(prefix + '/longform').json()
        assert saved['revision'] == state['revision'] and saved['analyzedBatches'] == 3
        assert stored_run(tmp_path, state['runId'])['digests'] == previous
        # Emulate a response rejected by the previous compatibility parser.
        with sqlite3.connect(tmp_path / 'mingyan.sqlite3') as db:
            row = db.execute('SELECT request_key,payload,valid FROM longform_model_replies WHERE run_id=? AND revision=?',
                (state['runId'], state['revision'])).fetchone()
            assert row[2] == 0
            raw = json.loads(row[1]); raw['digest']['timeline'] = [{'chapter': i, 'event': f'保存事件{i}'} for i in range(75)]
            db.execute("UPDATE longform_model_replies SET payload=?,schema_version='older-parser' WHERE request_key=?", (json.dumps(raw, ensure_ascii=False), row[0]))
        state = advance(client, prefix, state)
        assert len(model.calls) == calls
        current = stored_run(tmp_path, state['runId'])['digests']
        assert current[:3] == previous and len(current) == 4
        assert len(current[3]['timeline']) == 75
        # Duplicate/stale click cannot consume another call.
        assert client.post(prefix + '/longform/advance', json=revision(saved)).status_code == 409
        assert len(model.calls) == calls
        model.timeline = []
        state = prepare(client, prefix, state)
        assert state['phase'] == 'outline_review' and len(state['outline']) == 5
        assert state['bible']['timeline'] == []
        assert client.get(prefix + '/source').json()['content'] == content
        other, second = seed(client, content, 5)
        calls = len(model.calls)
        advance(client, other, second)
        assert len(model.calls) == calls + 1
        with sqlite3.connect(tmp_path / 'mingyan.sqlite3') as db:
            rows = db.execute('SELECT project_id,run_id,payload FROM longform_model_replies').fetchall()
            assert len({row[0] for row in rows}) == 2
            assert len({row[1] for row in rows}) == 2
            assert all('synthetic-test-only' not in row[2] and 'Authorization' not in row[2] and 'apiKey' not in row[2] for row in rows)


def test_explicit_retry_of_still_invalid_reply_requests_once(tmp_path):
    model = DigestModel(); model.timeline = 42
    with TestClient(app_for(tmp_path, model)) as client:
        configure(client)
        prefix, state = seed(client, '第一章 等待\n值班员在站台等待来信。', 1)
        assert client.post(prefix + '/longform/advance', json=revision(state)).status_code == 502
        assert len(model.calls) == 1
        # Reading saved progress does not retry in the background.
        client.get(prefix + '/longform')
        assert len(model.calls) == 1
        model.timeline = []
        state = advance(client, prefix, state)
        assert len(model.calls) == 2 and state['analyzedBatches'] == 1
