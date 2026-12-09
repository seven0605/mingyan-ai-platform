"""Offline regressions for invalid Windows model replies and local, durable repair."""
import copy
import json
import sqlite3
import httpx
from fastapi.testclient import TestClient
from server.tests.test_longform import Model, app_for, configure, seed, revision
from server.character_catalog import evidence_issues


class AssetModel(Model):
    def respond(self, request):
        response = super().respond(request)
        payload = response.json()
        data = json.loads(payload['choices'][0]['message']['content'])
        if 'assets' in data:
            data['assets'] = [dict(kind='scene', name='主角的房间', state='桌边，外观待确认',
                                   evidence=['值班员来到主角的房间。'])]
        payload['choices'][0]['message']['content'] = json.dumps(data, ensure_ascii=False)
        return httpx.Response(200, json=payload)


RAW = '第一章 来信\n值班员在站台等待来信。\n  站台上放着一封信。'


def start(client):
    configure(client)
    prefix, state = seed(client, RAW, 1)
    result = client.post(prefix + '/longform/advance', json=revision(state))
    assert result.status_code == 200, result.text
    assert result.json()['pendingReview']['assetsOnly'] is True
    return prefix, client.get(prefix + '/longform').json()


def repair(state):
    review = state['pendingReview']
    return dict(**revision(state), reviewId=review['reviewId'], reviewVersion=review['reviewVersion'],
                characters=copy.deepcopy(review['data']['characters']), assets=[dict(kind='scene', name='站台',
                state='外观待确认', evidence=['值班员在站台等待来信。'])])


def test_invalid_asset_is_saved_without_partial_progress_and_retry_does_not_charge(tmp_path):
    model = AssetModel()
    with TestClient(app_for(tmp_path, model)) as client:
        prefix, state = start(client)
        assert state['analyzedBatches'] == state['characterBatches'] == 1
        assert state['pendingReview']['source'] == RAW
        assert state['pendingReview']['issues'][0]['category'] == 'assets'
        assert client.get(prefix + '/longform/batch-assets').json()['items'] == []
        count = len(model.calls)
        stale = {**revision(state), 'revision': state['revision'] - 1}
        assert client.post(prefix + '/longform/advance', json=stale).status_code == 409
        assert client.post(prefix + '/longform/characters/advance', json=revision(state)).status_code == 409
        assert len(model.calls) == count
    # Restart with no stored credentials: fixing a saved reply must work entirely offline.
    with TestClient(app_for(tmp_path, model)) as client:
        state = client.get(prefix + '/longform').json()
        request = repair(state)
        response = client.put(prefix + '/longform/evidence-review', json=request)
        assert response.status_code == 200, response.text
        saved = response.json()
        assert saved['pendingReview'] is None and saved['analyzedBatches'] == saved['characterBatches'] == 1
        assert saved['phase'] == 'bible'
        assert len(client.get(prefix + '/longform/batch-assets').json()['items']) == 1
        assert client.put(prefix + '/longform/evidence-review', json=request).status_code == 409
        assert len(model.calls) == count
    with sqlite3.connect(tmp_path / 'mingyan.sqlite3') as db:
        record, status = db.execute('SELECT payload,status FROM project_longform_evidence_reviews').fetchone()
        assert status == 'accepted'
        assert json.loads(record)['original']['assets'][0]['name'] == '主角的房间'
        assert json.loads(record)['data']['assets'][0]['name'] == '站台'


def test_invalid_local_edits_stay_pending_and_stale_review_is_rejected(tmp_path):
    model = AssetModel()
    with TestClient(app_for(tmp_path, model)) as client:
        prefix, state = start(client)
        request = repair(state)
        request['assets'][0]['evidence'] = ['站台上出现了原文没有的事件。']
        response = client.put(prefix + '/longform/evidence-review', json=request)
        assert response.status_code == 200, response.text
        saved = response.json()
        assert saved['analyzedBatches'] == 1 and saved['pendingReview']['reviewVersion'] == 1
        assert saved['pendingReview']['data']['assets'][0]['evidence'] == request['assets'][0]['evidence']
        assert client.put(prefix + '/longform/evidence-review', json=request).status_code == 409
        assert len(model.calls) == 1


def test_review_cannot_cross_project_or_changed_source(tmp_path):
    model = AssetModel()
    with TestClient(app_for(tmp_path, model)) as client:
        prefix, state = start(client)
        other, other_state = seed(client, RAW, 1)
        request = repair(state)
        request.update(revision(other_state))
        assert client.put(other + '/longform/evidence-review', json=request).status_code == 409
        request = repair(state)
        client.put(prefix + '/source', json={'title': '新原文', 'content': RAW + '改动。'})
        assert client.put(prefix + '/longform/evidence-review', json=request).status_code == 409
        assert len(model.calls) == 1


def test_whitespace_only_quotes_become_literal_source_spans_but_words_stay_strict():
    source = '站台上，\r\n  值班员正在等待。'
    rows = [dict(name='值班员', aliases=[], evidence=['站台上，值班员正在等待。'])]
    assert evidence_issues(rows, source) == []
    assert rows[0]['evidence'] == [source]
    for quote in ['站台上,值班员正在等待。', '站台上，值班员焦急地等待。', '值班员……等待。']:
        rows = [dict(name='值班员', aliases=[], evidence=[quote])]
        assert evidence_issues(rows, source)
    rows = [dict(kind='prop', name='信件', evidence=['值班员正在等待。'])]
    issues = evidence_issues(rows, source + '信件', 'assets')
    assert any('包含' in item['message'] for item in issues)


def test_manually_removed_hallucination_keeps_original_audit(tmp_path):
    with TestClient(app_for(tmp_path, AssetModel())) as client:
        prefix, state = start(client)
        request = repair(state); request['assets'] = []
        saved = client.put(prefix + '/longform/evidence-review', json=request).json()
        assert saved['analyzedBatches'] == 1 and saved['pendingReview'] is None
        assert client.get(prefix + '/longform/batch-assets').json()['items'] == []
    with sqlite3.connect(tmp_path / 'mingyan.sqlite3') as db:
        record = json.loads(db.execute('SELECT payload FROM project_longform_evidence_reviews').fetchone()[0])
        assert len(record['original']['assets']) == 1 and record['data']['assets'] == []


def test_bad_assets_do_not_block_chapter_analysis_or_outline_and_keep_production_gate(tmp_path):
    from server.tests.test_longform import prepare, confirm_outline
    from server.batch_assets import ready_choices
    model = AssetModel()
    with TestClient(app_for(tmp_path, model)) as client:
        configure(client)
        raw = ''.join(f'第{i}章 来信\n值班员在站台等待来信。\n' for i in range(1, 11))
        prefix, state = seed(client, raw, 1)
        state = prepare(client, prefix, state)
        assert state['phase'] == 'outline_review' and state['analyzedBatches'] == 10
        assert state['pendingReviewCount'] == 10
        state = confirm_outline(client, prefix, state)
        assert state['phase'] == 'episodes'
        db = sqlite3.connect(tmp_path / 'mingyan.sqlite3'); db.row_factory = sqlite3.Row
        with db:
            assert ready_choices(db, {**state, 'projectId': prefix.split('/')[-1]}) is False
        for _ in range(10):
            request = repair(state)
            saved = client.put(prefix + '/longform/evidence-review', json=request)
            assert saved.status_code == 200, saved.text
            state = saved.json()
        assert state['pendingReviewCount'] == 0 and state['pendingReview'] is None
        assert state['analyzedBatches'] == 10 and state['characterBatches'] == 10
        assert state['phase'] == 'episodes'  # repair never rewinds or replays completed analysis


def test_fabricated_character_is_retained_for_blocking_review(tmp_path):
    class CharacterModel(AssetModel):
        def respond(self, request):
            payload = super().respond(request).json()
            data = json.loads(payload['choices'][0]['message']['content'])
            data['characters'] = [dict(name='虚构称呼', aliases=[], description='', evidence=['虚构称呼站在站台。'])]
            payload['choices'][0]['message']['content'] = json.dumps(data, ensure_ascii=False)
            return httpx.Response(200, json=payload)
    model = CharacterModel()
    with TestClient(app_for(tmp_path, model)) as client:
        configure(client); prefix, state = seed(client, RAW, 1)
        assert client.post(prefix + '/longform/advance', json=revision(state)).status_code == 502
        saved = client.get(prefix + '/longform').json()
        assert saved['analyzedBatches'] == 0 and saved['pendingReview']['assetsOnly'] is False
        assert client.post(prefix + '/longform/advance', json=revision(state)).status_code == 409
        request = repair(saved)
        request['characters'] = [dict(name='值班员', aliases=[], description='原文称呼', evidence=['值班员在站台等待来信。'])]
        accepted = client.put(prefix + '/longform/evidence-review', json=request).json()
        assert accepted['analyzedBatches'] == accepted['characterBatches'] == 1
        assert accepted['pendingReview'] is None and len(model.calls) == 1
