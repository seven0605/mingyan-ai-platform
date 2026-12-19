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
    rows = [dict(name='值班员', aliases=[], evidence=['站台上,值班员正在等待。'])]
    assert not evidence_issues(rows, source) and rows[0]['evidence'] == [source]
    for quote in ['站台上，值班员焦急地等待。', '值班员……等待。']:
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


def test_extra_outer_quotes_use_the_literal_span_and_preserve_inner_punctuation():
    raw = '“先等等，值班员在站台等信。别走。”\n“值班员，\n 来信了！”'
    for quote, expected in [
        ('“值班员在站台等信。”', '值班员在站台等信。'),
        ('「值班员在站台等信。」', '值班员在站台等信。'),
        ('"值班员在站台等信。"', '值班员在站台等信。'),
        ('“值班员,来信了！”', '“值班员，\n 来信了！”'),
        ('“值班员，来信了！”', '“值班员，\n 来信了！”'),
        ('“先等等，值班员在站台等信。别走。”', '“先等等，值班员在站台等信。别走。”'),
    ]:
        row = dict(name='值班员', evidence=[quote])
        assert evidence_issues([row], raw) == []
        assert row['evidence'] == [expected] and expected in raw
    for bad in ['“值班员在站台等信。', '“值班员在站台等信。』', '“值班员在站台等信！”',
                '“值班员在站台…别走。”', '“值班员在站台等信。来信了！”', '“  ”',
                '““值班员在站台等信。””', '“值班员在站台等车。”']:
        row = dict(name='值班员', evidence=[bad])
        assert any(i['field'] == 'evidence.0' for i in evidence_issues([row], raw))
        assert row['evidence'] == [bad]
    assert evidence_issues([dict(name='值班员', evidence=['“先等等”'])], raw)
    assert evidence_issues([dict(name='站长', evidence=['“值班员在站台等信。”'])], raw)


class WrappedQuotes(Model):
    def respond(self, request):
        payload = super().respond(request).json()
        message = payload['choices'][0]['message']
        data = json.loads(message['content'])
        if 'assets' in data:
            for field in ('characters', 'assets'):
                data[field][0]['evidence'] = ['“值班员在站台等待来信。”']
        message['content'] = json.dumps(data, ensure_ascii=False)
        return httpx.Response(200, json=payload)


def test_wrapped_excerpts_advance_one_step_without_second_model_request(tmp_path):
    model = WrappedQuotes()
    with TestClient(app_for(tmp_path, model)) as client:
        configure(client)
        prefix, state = seed(client, RAW + '\n第二章 返程\n值班员在站台等待来信。')
        reply = client.post(prefix + '/longform/advance', json=revision(state))
        assert reply.status_code == 200
        saved = reply.json()
        assert saved['pendingReview'] is None and saved['analyzedBatches'] == 1 and len(model.calls) == 1
        with sqlite3.connect(tmp_path / 'mingyan.sqlite3') as db:
            assert json.loads(db.execute("SELECT evidence FROM project_character_findings").fetchone()[0]) == ['值班员在站台等待来信。']
            asset = json.loads(db.execute("SELECT payload FROM project_batch_asset_observations").fetchone()[0])
            assert asset['sources'][0]['evidence'] == ['值班员在站台等待来信。']


def test_old_blocked_quotes_can_be_rechecked_without_writing_on_read(tmp_path, monkeypatch):
    model = WrappedQuotes()
    with TestClient(app_for(tmp_path, model)) as client:
        configure(client)
        prefix, state = seed(client, RAW)
        with monkeypatch.context() as m:
            m.setattr('server.character_catalog._QUOTE_PAIRS', set())
            assert client.post(prefix + '/longform/advance', json=revision(state)).status_code == 502
        def snapshot():
            with sqlite3.connect(tmp_path / 'mingyan.sqlite3') as db:
                return db.execute('SELECT payload,status FROM project_longform_evidence_reviews').fetchone()
        old = snapshot()
        saved = client.get(prefix + '/longform').json()
        review = saved['pendingReview']
        assert review['canNormalizeQuotes'] and saved['replyRecovery']['canReparse'] is False
        assert saved['analyzedBatches'] == 0 and snapshot() == old and len(review['issues']) == 2
        request = dict(**revision(saved), reviewId=review['reviewId'], reviewVersion=review['reviewVersion'],
                       characters=review['data']['characters'], assets=review['data']['assets'])
        assert request['characters'][0]['evidence'][0].startswith('“')
        path = prefix + '/longform/evidence-review'
        forged = copy.deepcopy(request)
        forged['characters'][0]['evidence'] = ['“值班员改乘汽车。”']
        pending = client.put(path, json=forged).json()['pendingReview']
        assert not pending.get('canNormalizeQuotes') and pending['issues']
        assert client.put(path, json=request).status_code == 409
        request['reviewVersion'] = pending['reviewVersion']
        reply = client.put(path, json=request).json()
        assert reply['pendingReview'] is None and reply['analyzedBatches'] == 1
        assert client.put(path, json=request).status_code == 409 and len(model.calls) == 1
        assert json.loads(snapshot()[0])['original'] == json.loads(old[0])['original']


class MixedEvidenceModel(Model):
    """Quoted character excerpts plus a single extra word in a scene reference."""
    def respond(self, request):
        payload = super().respond(request).json()
        message = payload['choices'][0]['message']
        data = json.loads(message['content'])
        if 'assets' in data:
            data['characters'][0]['evidence'] = [
                '“值班员在站台等待来信。”', '“值班员在站台等待”', '“在站台等待来信。”',
                '“值班员在站台”', '“站台等待来信。”']
            if json.loads(json.loads(request.content)['messages'][-1]['content'])['batch']['index'] == 2:
                data['assets'].append(dict(kind='scene', name='站台', state='雨后的站台',
                    evidence=['就把这封信送到站台，交给等车的值班员！']))
        message['content'] = json.dumps(data, ensure_ascii=False)
        return httpx.Response(200, json=payload)


def ten_chapters():
    return ''.join(f'第{i}章 站台来信\n值班员在站台等待来信。\n把这封信送到站台，交给等车的值班员！\n'
                   + '列车在薄雾中穿行，汽笛声渐行渐远。\n' * 110 for i in range(1, 11))


def mixed_run(client):
    configure(client)
    pid = client.post('/api/projects', json={'name': '十章验收'}).json()['id']
    prefix = f'/api/projects/{pid}'
    assert client.put(prefix + '/source', json={'title': '站台来信', 'content': ten_chapters()}).is_success
    setup = dict(episodeCount=15, targetSeconds=90, workflow='chapter-batches', chaptersPerBatch=10,
                 generationMode='detailed')
    state = client.post(prefix + '/longform', json=setup).json()
    assert len(state['batches']) == 10
    return prefix, state


def test_only_one_edge_character_and_unique_contiguous_text_can_be_suggested():
    from server.character_catalog import excerpt_suggestion
    span = '把这封信送到站台，交给等车的值班员！'
    assert excerpt_suggestion('就' + span, '开车了！' + span) == span
    for altered, source in [('就' + span, span * 2), ('就' + span, '别' + span),
                            ('就把信送到站台', span), ('又要' + span, span),
                            (span.replace('等车', '等船'), span)]:
        assert excerpt_suggestion(altered, source) is None
    # A preview is never an automatic pass.
    assert evidence_issues([dict(name='站台', kind='scene', evidence=['就' + span])], span, 'assets')


def test_ten_chapters_keep_planning_with_one_unverified_asset(tmp_path):
    from server.tests.test_longform import prepare
    model = MixedEvidenceModel()
    with TestClient(app_for(tmp_path, model)) as client:
        prefix, state = mixed_run(client)
        state = prepare(client, prefix, state)
        assert state['phase'] == 'outline_review' and len(state['outline']) == 15
        assert state['analyzedBatches'] == state['characterBatches'] == 10
        assert state['pendingReviewCount'] == 1
        review = state['pendingReview']
        assert review['assetsOnly'] and review['chunk']['index'] == 2
        assert review['suggestion']['text'] in review['source']
        assert len([r for r in model.calls if '分章理解与人物枚举' in r['messages'][-1]['content']]) == 10
        assert not state['episodes']


def test_old_mixed_review_requires_one_explicit_local_correction(tmp_path, monkeypatch):
    model = MixedEvidenceModel()
    with TestClient(app_for(tmp_path, model)) as client:
        prefix, state = mixed_run(client)
        url = prefix + '/longform'
        state = client.post(url + '/advance', json=revision(state)).json()
        with monkeypatch.context() as m:
            m.setattr('server.character_catalog._QUOTE_PAIRS', set())
            m.setattr('server.longform.batch_review_enabled', lambda state: False)
            assert client.post(url + '/advance', json=revision(state)).status_code == 502
        saved = client.get(url).json()
        review = saved['pendingReview']
        assert saved['analyzedBatches'] == 1 and not review['assetsOnly']
        assert len(review['issues']) == 1 and review['normalizedCount'] == 5
        suggestion = review['suggestion']
        assert suggestion['text'] in review['source']
        req = dict(**revision(saved), reviewId=review['reviewId'], reviewVersion=review['reviewVersion'],
                   characters=review['data']['characters'], assets=review['data']['assets'])
        assert client.get(url).json() == saved
        assert client.post(url + '/advance', json=revision(saved)).status_code == 409
        # The unedited request cannot silently accept the suggestion.
        pending = client.put(url + '/evidence-review', json=req).json()
        assert pending['analyzedBatches'] == 1 and pending['pendingReview']['issues']
        assert client.put(url + '/evidence-review', json=req).status_code == 409
        req['reviewVersion'] = pending['pendingReview']['reviewVersion']
        quotes = req['assets'][suggestion['index']]['evidence']
        assert quotes[suggestion['quoteIndex']] == '就' + suggestion['text']
        quotes[suggestion['quoteIndex']] = suggestion['text']
        done = client.put(url + '/evidence-review', json=req).json()
        assert not done['pendingReview'] and done['analyzedBatches'] == 2
        assert client.put(url + '/evidence-review', json=req).status_code == 409
        assert len(model.calls) == 2


class DeferredEvidenceModel(Model):
    def respond(self, request):
        response = super().respond(request)
        payload = response.json()
        message = payload['choices'][0]['message']
        data = json.loads(message['content'])
        if 'assets' in data:
            index = json.loads(self.calls[-1]['messages'][-1]['content'])['batch']['index']
            if index == 4:
                data['assets'].append(dict(kind='scene', name='站台', state='雨天', evidence=['未写出的站台']))
            if index == 5:
                data['characters'][0]['evidence'] = ['“值班员在站台等待来信。”', '值班员在站台收到来信。']
                data['characters'].append(dict(name='虚构称呼', aliases=[], description='待核对',
                                               evidence=['值班员在站台等待来信。']))
        message['content'] = json.dumps(data, ensure_ascii=False)
        return httpx.Response(200, json=payload)


def test_deferred_characters_and_assets_survive_full_planning_and_late_edit(tmp_path):
    from server.tests.test_longform import prepare
    model = DeferredEvidenceModel()
    with TestClient(app_for(tmp_path, model)) as c:
        prefix, state = mixed_run(c)
        url = prefix+'/longform'
        state = prepare(c, prefix, state)
        assert state['analyzedBatches'] == 10 and len(state['outline']) == 15
        assert [r['index'] for r in state['reviewQueue']] == [4,5]
        calls = len(model.calls)
        selected = state['reviewQueue'][1]['reviewId']
        review = c.get(url, params={'reviewId': selected}).json()['pendingReview']
        assert review['deferred'] and not review['assetsOnly']
        assert [r['name'] for r in review['data']['characters']] == ['虚构称呼']
        catalog = c.get(url+'/characters').json()['items']
        assert [(r['name'],r['findingCount']) for r in catalog] == [('值班员',10)]
        details = c.get(url+'/characters/detail',params={'name':'值班员'}).json()['items']
        assert next(r for r in details if r['batch']==5)['evidence'] == ['值班员在站台等待来信。']
        req = dict(**revision(state),reviewId=selected, reviewVersion=review['reviewVersion'],
                   characters=[dict(name='列车员', evidence=['列车员在站台等候。'])], assets=[])
        rejected = c.put(url+'/evidence-review',json=req).json()
        assert rejected['pendingReview']['issues'] and rejected['pendingReview']['reviewId']==selected
        assert rejected['analyzedBatches'] == 10
        req['characters'] = [dict(name='值班员',evidence=['交给等车的值班员！'])]
        req['reviewVersion'] = rejected['pendingReview']['reviewVersion']
        done = c.put(url+'/evidence-review',json=req).json()
        assert done['pendingReviewCount']==1 and done['pendingReview']['chunk']['index']==4
        assert done['analyzedBatches']==done['characterBatches']==10
        assert done['phase']=='outline_review' and done['outline']==state['outline']
        assert c.get(url+'/characters').json()['items'][0]['findingCount']==11
        assert c.put(url+'/evidence-review',json=req).status_code==409
        assert c.get(url,params={'reviewId':selected}).status_code==409
        assert len(model.calls)==calls


def test_one_time_import_keeps_old_reply_and_does_not_auto_advance(tmp_path, monkeypatch):
    from server.tests.test_longform import advance
    model = DeferredEvidenceModel()
    with TestClient(app_for(tmp_path, model)) as c:
        prefix, state = mixed_run(c)
        url = prefix+'/longform'
        for _ in range(4):
            state = advance(c,prefix,state)
        with monkeypatch.context() as m:
            m.setattr('server.longform.batch_review_enabled',lambda _:False)
            assert c.post(url+'/advance', json=revision(state)).status_code==502
        state = c.get(url).json()
        review = state['pendingReview']
        assert state['analyzedBatches']==4 and review['importPreview']==dict(
            characters=1, assets=1, heldCharacters=1, heldAssets=0)
        req = dict(**revision(state),reviewId=review['reviewId'],reviewVersion=review['reviewVersion'],
                   characters=review['data']['characters'],assets=review['data']['assets'],deferUnverified=True)
        assert c.put(url+'/evidence-review',json=dict(req,characters=[])).status_code==409
        assert state == c.get(url).json()
        after=c.put(url+'/evidence-review',json=req).json()
        assert after['analyzedBatches']==5 and after['pendingReviewCount']==2
        assert c.put(url+'/evidence-review',json=req).status_code==409
        assert after==c.get(url).json() and len(model.calls)==5


def test_clipped_character_excerpt_recovers_exact_span_without_guessing_identity():
    quote='咧开的嘴里露出尖利的牙齿，带着一丝癫狂。'
    context='说着，猴子嘎嘎嘎地冷笑了起来，'+quote
    for name,aliases in [('猴子', []), ('悟空',['猴子'])]:
        source='悟空上山。\n“走吧！”'+context
        row=dict(name=name,aliases=aliases,evidence=[quote])
        assert not evidence_issues([row],source)
        assert row['evidence']==[context] and row['name']==name
        assert not evidence_issues([row],source)
    row=dict(name='猴子',kind='character',evidence=['猴子站在路边。'])
    assert not evidence_issues([row],'猴\r\n  子站在路边。','assets')
    assert row['evidence']==['猴\r\n  子站在路边。']


def test_clipped_excerpt_declines_other_speakers_duplicates_and_new_sentences():
    quote='慢慢举起了双手。'
    for source in ['猴子走了。'+quote,'猴子停下，和尚转身，'+quote,'猴子跑开，他'+quote,
                   '猴子说：“'+quote+'”','猴子停下，'+quote+'猴子又停下，'+quote,
                   '老猴子停下，'+quote,'猴子抬头，\n'+quote,'猴子看向和尚，'+quote]:
        item=dict(name='猴子',kind='character',evidence=[quote])
        assert evidence_issues([item],source,'assets')
        assert item['evidence']==[quote]


def test_auto_recovery_on_new_batch_stores_literal_and_skips_review(tmp_path):
    class Clipped(Model):
        def respond(self, request):
            payload=super().respond(request).json()
            msg=payload['choices'][0]['message']
            data=json.loads(msg['content'])
            if 'assets' in data:
                data['assets']=[dict(kind='character',name='值班员',state='等待',
                                     evidence=['抬头望着远处的站台。'])]
                msg['content']=json.dumps(data,ensure_ascii=False)
            return httpx.Response(200,json=payload)
    model=Clipped()
    with TestClient(app_for(tmp_path,model)) as c:
        configure(c)
        span='值班员放下报纸，抬头望着远处的站台。'
        prefix,state=seed(c,RAW+'\n'+span,1)
        r=c.post(prefix+'/longform/advance',json=revision(state))
        assert r.status_code==200 and r.json()['pendingReview'] is None,r.text
        with sqlite3.connect(tmp_path/'mingyan.sqlite3') as db:
            payload=db.execute('SELECT payload FROM project_batch_asset_observations WHERE name=?',('值班员',)).fetchone()
            assert json.loads(payload[0])['sources'][0]['evidence']==[span]
        assert len(model.calls)==1
