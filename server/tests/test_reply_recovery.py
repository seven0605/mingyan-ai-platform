import json
import sqlite3
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from server.app import create_app
from server.model_reply import decode_chat_response, retain_chat_response, ModelReplyError
from server.tests.test_longform import Model, Store, app_for, configure, seed, revision
from server.tests.test_quick_draft import DirectModel, start_direct


class ReplyModel(Model):
    mode = 'broken'

    def respond(self, request):
        response = super().respond(request)
        self.valid = response.json()
        body = json.loads(json.dumps(self.valid))
        choice = body['choices'][0]
        text = choice['message']['content']
        if self.mode == 'broken':
            choice['message']['content'] = '{"digest":"synthetic-test-only", unfinished'
        elif self.mode == 'limited':
            choice['message']['content'] = '{"digest":{"summary":"未完成'
            choice['finish_reason'] = 'length'
        elif self.mode == 'blocks':
            middle = len(text) // 2
            choice['message']['content'] = [{'type': 'text', 'text': text[:middle]},
                {'type': 'thinking', 'text': 'must-not-be-archived'}, {'type': 'text', 'text': text[middle:]}]
        elif self.mode == 'empty':
            choice['message'] = {'content': None, 'reasoning_content': 'must-not-be-archived'}
        elif self.mode == 'envelope':
            return httpx.Response(200, text='upstream did not return JSON')
        elif self.mode == 'http':
            return httpx.Response(429, text='rate limit; synthetic-test-only')
        return httpx.Response(200, json=body)


@pytest.mark.parametrize('mode,code,notice', [
    ('broken', 'json_format', 'JSON格式不完整'), ('limited', 'output_limit', '输出长度上限'),
    ('empty', 'empty', '没有返回正文'), ('envelope', 'envelope', '未返回可识别'),
    ('http', 'http_429', 'HTTP 429'),
])
def test_failures_archive_before_parse_report_reason_and_never_retry(tmp_path, mode, code, notice):
    model = ReplyModel(); model.mode = mode
    with TestClient(app_for(tmp_path, model)) as client:
        configure(client)
        prefix, state = seed(client, '第1章 来信\n值班员在站台等待来信。', 1)
        response = client.post(prefix + '/longform/advance', json=revision(state))
        assert response.status_code == 502 and notice in response.json()['detail'], response.text
        assert 'ValueError' not in response.text
        saved = client.get(prefix + '/longform').json()
        assert saved['revision'] == state['revision'] and saved['analyzedBatches'] == 0
        assert saved['replyRecovery']['errorCode'] == code
        assert len(model.calls) == 1
        with sqlite3.connect(tmp_path / 'mingyan.sqlite3') as db:
            rows = db.execute('select response from longform_reply_journal').fetchall()
            assert len(rows) == 1
            assert all('synthetic-test-only' not in row[0] and 'must-not-be-archived' not in row[0] for row in rows)
        client.get(prefix + '/longform')
        assert len(model.calls) == 1


def test_text_blocks_are_joined_and_hidden_reasoning_is_not_archived(tmp_path):
    model = ReplyModel(); model.mode = 'blocks'
    with TestClient(app_for(tmp_path, model)) as client:
        configure(client)
        prefix, state = seed(client, '第1章 来信\n值班员在站台等待来信。', 1)
        response = client.post(prefix + '/longform/advance', json=revision(state))
        assert response.status_code == 200, response.text
        assert response.json()['analyzedBatches'] == 1
        with sqlite3.connect(tmp_path / 'mingyan.sqlite3') as db:
            assert 'must-not-be-archived' not in db.execute('select response from longform_reply_journal').fetchone()[0]


class TrappedStore(Store):
    forbidden = False

    def get(self, name):
        assert not self.forbidden, 'A local-only recovery must not read credentials'
        return super().get(name)


def test_free_reparse_uses_saved_reply_without_credentials_or_model_call(tmp_path):
    model = ReplyModel(); store = TrappedStore()
    app = create_app(data_dir=tmp_path, static_dir=Path('/missing'), credential_store=store,
                     model_transport=httpx.MockTransport(model.respond))
    with TestClient(app) as client:
        configure(client)
        prefix, state = seed(client, '第1章 来信\n值班员在站台等待来信。', 1)
        assert client.post(prefix + '/longform/advance', json=revision(state)).status_code == 502
        with sqlite3.connect(tmp_path / 'mingyan.sqlite3') as db:
            # Simulate an existing saved reply made readable by a parser update.
            db.execute('update longform_reply_journal set response=?', (json.dumps(retain_chat_response(json.dumps(model.valid))),))
            db.execute('delete from model_settings')
        store.forbidden = True
        recovered = client.post(prefix + '/longform/advance', json={**revision(state), 'localOnly': True})
        assert recovered.status_code == 200, recovered.text
        assert recovered.json()['analyzedBatches'] == 1
        assert len(model.calls) == 1
        # A stale replay cannot overwrite already advanced progress.
        assert client.post(prefix + '/longform/advance', json={**revision(state), 'localOnly': True}).status_code == 409


def test_local_only_without_saved_reply_does_not_fall_back_to_a_paid_call(tmp_path):
    model = ReplyModel()
    with TestClient(app_for(tmp_path, model)) as client:
        prefix, state = seed(client, '第1章 等待\n值班员站在站台。', 1)
        response = client.post(prefix + '/longform/advance', json={**revision(state), 'localOnly': True})
        assert response.status_code == 409 and '没有可重读' in response.text
        assert model.calls == []


class PartialDirect(DirectModel):
    def respond(self, request):
        response = super().respond(request)
        body = response.json(); choice = body['choices'][0]
        data = json.loads(choice['message']['content'])
        prefix = ','.join(json.dumps(item, ensure_ascii=False) for item in data['episodes'][:2])
        choice['message']['content'] = '{"episodes":[' + prefix + ',{"episode":{"episodeNumber":3,"title":"截断'
        choice['finish_reason'] = 'length'
        return httpx.Response(200, json=body)


def test_truncated_group_keeps_only_complete_valid_episodes(tmp_path):
    model = PartialDirect()
    with TestClient(app_for(tmp_path, model)) as client:
        prefix, state = start_direct(client, 3)
        response = client.post(prefix + '/longform/advance', json={**revision(state), 'batch': True})
        assert response.status_code == 502 and '已保存2集' in response.text, response.text
        saved = client.get(prefix + '/longform').json()
        assert [e['episode']['episodeNumber'] for e in saved['episodes']] == [1, 2]
        assert len(model.calls) == 1
        with sqlite3.connect(tmp_path / 'mingyan.sqlite3') as db:
            retained = json.loads(db.execute('select response from longform_reply_journal').fetchone()[0])
            assert retained['finishReason'] == 'length' and '截断' in retained['content']


def test_direct_array_reply_and_code_fences_are_accepted_without_repair():
    data = [{'episode': {'episodeNumber': 1}}]
    for text in [json.dumps(data), '```json\n' + json.dumps(data) + '\n```']:
        assert decode_chat_response({'content': text}, episode_list=True) == {'episodes': data}
    with pytest.raises(ModelReplyError):
        decode_chat_response({'content': '{"episodes":[{"episode":{"episodeNumber":1'}, episode_list=True)
