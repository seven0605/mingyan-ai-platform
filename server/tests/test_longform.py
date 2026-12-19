from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import re
import sqlite3
import threading

import httpx
from fastapi.testclient import TestClient
from server.tests.owner import owner_headers
import pytest

from server.app import split_source_into_episode_segments
from server.tests.legacy_boards import create_fixture_app
from server.chapters import CHAPTER_HEADING, chapter_index, source_chunks, episode_ranges
from server.story_analysis import split_chapters


class Store:
    def __init__(self): self.values = {}
    def get(self, name): return self.values.get(name)
    def set(self, name, value): self.values[name] = value


class Model:
    def __init__(self):
        self.calls = []
        self.fail = False
        self.on_call = None

    def respond(self, request):
        payload = json.loads(request.content)
        self.calls.append(payload)
        if self.on_call: self.on_call()
        if self.fail: return httpx.Response(503)
        user = payload['messages'][-1]['content']
        if '<script_plan>' in user:
            plan = json.loads(re.search(r'<script_plan>\s*(.*?)\s*</script_plan>', user, re.S).group(1))
            number = plan['currentOutline']['episodeNumber']
            refs = plan['allowedSourceRefs']
            seconds = int(re.search(r'每集目标时长：(\d+)', user).group(1))
            data = {'episode': episode(number, refs[0], seconds), 'continuity': continuity(number)}
        elif '当前单集剧本' in user:
            current = json.loads(re.search(r'<episode>\s*(.*?)\s*</episode>', user, re.S).group(1))
            data = {'episode': current, 'fidelityStatus': 'passed', 'fidelityNotes': ['原文支持'], 'revisionNotes': []}
        else:
            body = json.loads(user)
            if 'assignedRanges' in body:
                data = {'episodes': [dict(episodeNumber=r['episodeNumber'], title=f"第{r['episodeNumber']}集",
                            objective='找到来信', conflict='通行受阻', turn='获得许可', hook='信尚未打开')
                            for r in body['assignedRanges']]}
            else:
                data = dict(summary='值班员沿线寻找来信。', characters=['值班员：寻找来信'],
                            relationships=['值班员与站长合作'], timeline=['第1章：接到线索'],
                            openThreads=['信件内容尚未公开'], worldRules=['按站台时刻运行'])
        if '<script_plan>' not in user and '当前单集剧本' not in user:
            body = json.loads(user)
            if body.get('task') in ['分章理解与人物枚举', '分章人物枚举']:
                raw = body['source']
                findings=[]; assets=[]
                if '值班员' in raw:
                    start=raw.index('值班员');quote=raw[start:start+80]
                    findings=[dict(name='值班员',aliases=[],description='在站台等待来信',evidence=[quote])]
                    assets=[dict(kind='character',name='值班员',state='制服状态，外观待人工确认',evidence=[quote])]
                data={'characters':findings} if body['task']=='分章人物枚举' else {'digest':data,'characters':findings,'assets':assets}
        return httpx.Response(200, json={'choices': [{'finish_reason': 'stop', 'message': {'content': json.dumps(data, ensure_ascii=False)}}]})


def continuity(number):
    return dict(timeAndPlace=f'第{number}集结束的站台', characterStates=['值班员：制服完整，未受伤'],
                relationships=['与站长合作'], knownInformation=['值班员不知道信件内容'],
                props=['信件由值班员持有'], unresolvedThreads=['信件尚未打开'])


def episode(number, ref, seconds=60):
    return dict(episodeNumber=number, title=f'第{number}集', sourceRange=ref, objective='找到信件',
        centralConflict='通行受阻', stateChange='获得许可', targetSeconds=seconds, estimatedSeconds=seconds,
        scenes=[dict(index=1, heading='日 外 站台', characters=['值班员'], props=['信件'],
          objective='查看信件', obstacle='尚未获准', estimatedSeconds=seconds, sourceRefs=[ref],
          beats=[dict(kind='action', speaker='', text='值班员收起信件，站在原地等待。', sourceRef=ref,
                      origin='source', estimatedSeconds=seconds)], result='获得许可')],
        endingState='值班员留在站台，信件尚未打开', hook='信件内容待揭晓', qualityNotes=[])


def app_for(path, model):
    return create_fixture_app(data_dir=path, static_dir=Path('/missing'), credential_store=Store(),
                      model_transport=httpx.MockTransport(model.respond))


def seed(client, content, count=3):
    project = client.post('/api/projects', json={'name': '车站来信'}).json()['id']
    prefix = f'/api/projects/{project}'
    response = client.put(prefix + '/source', json={'title': '车站来信', 'content': content})
    assert response.status_code == 200, response.text
    response = client.post(prefix + '/longform', json={'episodeCount': count, 'targetSeconds': 60})
    assert response.status_code == 200, response.text
    return prefix, response.json()


def configure(client):
    assert client.put('/api/settings/text-model', headers=owner_headers(client), json={'baseUrl': 'https://text.example.invalid',
             'model': 'user-selected-text', 'apiKey': 'synthetic-test-only'}).status_code == 200


def revision(state): return {key: state[key] for key in ['runId', 'revision']}


def advance(client, prefix, state):
    response = client.post(prefix + '/longform/advance', json=revision(state))
    assert response.status_code == 200, response.text
    return response.json()


def prepare(client, prefix, state):
    for _ in range(2000):
        if state['phase'] == 'outline_review': return state
        state = advance(client, prefix, state)
    raise AssertionError('Preparation failed to converge')


def confirm_outline(client, prefix, state):
    response = client.put(prefix + '/longform/outline', json=dict(**revision(state), bible=state['bible'], episodes=state['outline']))
    assert response.status_code == 200, response.text
    return response.json()


def confirm_episode(client, prefix, state):
    item = state['episodes'][-1]
    response = client.put(prefix + f'/longform/episodes/{len(state["episodes"])}',
                          json=dict(**revision(state), episode=item['episode'], continuity=item['continuity']))
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.parametrize('text,count', [
    ('第一章 有标题\r\n正文\r\n第二章：再见\r\n正文', 2),
    ('\ufeff　第一〇一章　夜车\n正文\n  第１２章 回信\n正文', 2),
    ('# 第一章 标题\n正文\nChapter 2: Arrival\nBody\n番外 归途\n正文', 3),
    ('他说第一章很有意思。\n第一章的时候他不在。\n正文中提及第2章。', 0),
    ('第一章\n\n正文第一行\n\n第二章\n正文', 2),
])
def test_chapter_formats(text, count):
    assert len(list(CHAPTER_HEADING.finditer(text))) == count
    if count:
        assert len(split_chapters(text)) == count
        assert len(chapter_index(text)) == count


def test_lossless_chunking_and_ranges():
    text = '书名与序言\r\n' + '第一章 超长标题\r\n' + ('正文中的一段话。\r\n' * 9000) + '第二章 归途\r\n完'
    chunks = source_chunks(text)
    assert len(chunks) > 3
    assert ''.join(text[c['start']:c['end']] for c in chunks) == text
    assert max(c['end'] - c['start'] for c in chunks) <= 24000
    ranges = episode_ranges(text, 100)
    assert ''.join(text[r['start']:r['end']] for r in ranges) == text
    assert all(r['sourceRefs'] for r in ranges)
    assert len(split_source_into_episode_segments('第一章 标题\n内容\n第二章：归来\n内容', 2)) == 2


def test_full_hundred_episode_pipeline_is_incremental_isolated_and_refinable(tmp_path):
    model = Model()
    content = ''.join(f'第{i}章 来信{i}\r\n' + '值班员在站台等待来信。' * 60 + '\r\n' for i in range(1, 101))
    assert len(content) > 60000
    with TestClient(app_for(tmp_path, model)) as client:
        configure(client)
        prefix, state = seed(client, content, 100)
        other, _ = seed(client, '第一章 无关项目\n这是另一个项目。', 1)
        assert state['chapters'][0]['title'] == '第1章 来信1'
        assert model.calls == []  # setup is local-only
        assert client.post(prefix + '/script-plan').status_code == 413  # prevents full-book paid call
        assert model.calls == []
        state = prepare(client, prefix, state)
        assert len(state['outline']) == 100
        assert state['analyzedBatches'] == len(state['batches'])
        assert client.post(prefix + '/longform/advance', json=revision(state)).status_code == 409
        state = confirm_outline(client, prefix, state)
        for number in range(1, 101):
            before = len(model.calls)
            state = advance(client, prefix, state)
            assert len(model.calls) == before + 1
            assert state['episodes'][-1]['episode']['episodeNumber'] == number
            if number == 2:
                prompt = model.calls[-1]['messages'][-1]['content']
                assert '第1集结束的站台' in prompt
                assert '值班员不知道信件内容' in prompt
                assert '信件由值班员持有' in prompt
                assert '人工确认：站长知道列车晚点' in prompt
                assert any('承接复核' in note for note in state['episodes'][-1]['episode']['qualityNotes'])
            assert client.post(prefix + '/longform/advance', json=revision(state)).status_code == 409
            if number == 1:
                state['episodes'][-1]['continuity']['knownInformation'].append('人工确认：站长知道列车晚点')
            state = confirm_episode(client, prefix, state)
        assert state['phase'] == 'complete'
        assert client.get(prefix + '/screenplay').json() is None
        response = client.post(prefix + '/longform/publish', json=revision(state))
        assert response.status_code == 200, response.text
        state = response.json()
        screenplay = client.get(prefix + '/screenplay').json()
        assert screenplay['episodeCount'] == len(screenplay['episodes']) == 100
        assert screenplay['status'] == 'draft'
        # Long-form source ranges survive downstream AI refinement even when episodes > chapters.
        refined = client.post(prefix + '/screenplay/episodes/2/refine')
        assert refined.status_code == 200, refined.text
        assert client.get(other + '/screenplay').json() is None
        assert client.get(other + '/longform').json()['episodes'] == []
        assert client.get(prefix + '/source').json()['content'] == content
    with TestClient(app_for(tmp_path, model)) as client:
        saved = client.get(prefix + '/longform').json()
        assert len(saved['episodes']) == 100
        assert saved['publishedAt'] == state['publishedAt']
        old_revision = revision(saved)
        revised = client.post(prefix + '/longform/episodes/50/revise', json=old_revision)
        assert revised.status_code == 200
        assert len(revised.json()['episodes']) == 49
        assert revised.json()['historyCount'] > 0
        assert client.post(prefix + '/longform/advance', json=old_revision).status_code == 409


def test_failure_restart_and_source_revision_preserve_progress(tmp_path):
    model = Model()
    with TestClient(app_for(tmp_path, model)) as client:
        configure(client)
        original = '第一章 出发\n原始正文。\n第二章 到达\n第二章正文。'
        prefix, state = seed(client, original, 2)
        state = advance(client, prefix, state)
        model.fail = True
        failed = client.post(prefix + '/longform/advance', json=revision(state))
        assert failed.status_code == 502
        assert client.get(prefix + '/longform').json()['revision'] == state['revision']
    model.fail = False
    with TestClient(app_for(tmp_path, model)) as client:
        configure(client)
        saved = client.get(prefix + '/longform').json()
        assert saved['analyzedBatches'] == 1
        saved = advance(client, prefix, saved)
        before = len(model.calls)
        model.on_call = lambda: client.put(prefix + '/source', json={'title': '修订稿', 'content': original + '\n新增修订。'})
        stale = client.post(prefix + '/longform/advance', json=revision(saved))
        assert stale.status_code == 409
        assert len(model.calls) == before + 1
        assert client.get(prefix + '/longform').json()['stale'] is True
        assert client.get(prefix + '/longform').json()['revision'] == saved['revision']
        model.on_call = None
        old_count = len(model.calls)
        assert client.post(prefix + '/longform/advance', json=revision(saved)).status_code == 409
        assert len(model.calls) == old_count
    with sqlite3.connect(tmp_path / 'mingyan.sqlite3') as db:
        assert db.execute('SELECT COUNT(*) FROM project_source_versions').fetchone()[0] == 2
        assert original in [r[0] for r in db.execute('SELECT content FROM project_source_versions')]


def test_parallel_advance_calls_do_not_double_submit(tmp_path):
    model = Model()
    entered, release = threading.Event(), threading.Event()
    def block():
        entered.set()
        assert release.wait(5)
    with TestClient(app_for(tmp_path, model)) as client:
        configure(client)
        prefix, state = seed(client, '第一章 标题\n正文。', 1)
        model.on_call = block
        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(client.post, prefix + '/longform/advance', json=revision(state))
            assert entered.wait(5)
            second = client.post(prefix + '/longform/advance', json=revision(state))
            assert second.status_code == 409
            release.set()
            assert first.result().status_code == 200
        assert len(model.calls) == 1


def test_shared_frontend_backend_chapter_fixtures():
    cases = json.loads((Path(__file__).parent / 'fixtures/chapters.json').read_text(encoding='utf-8'))
    for case in cases:
        assert len(CHAPTER_HEADING.findall(case['text'])) == case['count'], case['text']


def test_invalid_output_and_manual_revisions_never_overwrite_published_work(tmp_path):
    model = Model()
    with TestClient(app_for(tmp_path, model)) as client:
        configure(client)
        prefix, state = seed(client, '第一章 出发\n来信。\n第二章 归来\n回信。', 3)
        state = prepare(client, prefix, state)
        # Episode count may exceed chapter count in long-form adaptation.
        state = confirm_outline(client, prefix, state)
        state = advance(client, prefix, state)
        state = confirm_episode(client, prefix, state)
        state = advance(client, prefix, state)
        item = state['episodes'][-1]
        invalid = json.loads(json.dumps(item))
        invalid['episode']['scenes'][0]['beats'][0]['sourceRef'] = '不存在的章节'
        bad = client.put(prefix + '/longform/episodes/2', json=dict(**revision(state), episode=invalid['episode'], continuity=invalid['continuity']))
        assert bad.status_code == 422
        assert client.get(prefix + '/longform').json()['revision'] == state['revision']
        state = confirm_episode(client, prefix, state)
        state = advance(client, prefix, state)
        state = confirm_episode(client, prefix, state)
        published = client.post(prefix + '/longform/publish', json=revision(state)).json()
        old_screenplay = client.get(prefix + '/screenplay').json()
        revised = client.post(prefix + '/longform/episodes/1/revise', json=revision(published)).json()
        assert revised['episodes'] == []
        assert client.get(prefix + '/screenplay').json() == old_screenplay
        # Old publication still maps exact source ranges, even after restarting from episode 1.
        assert client.post(prefix + '/screenplay/episodes/2/refine').status_code == 200
        forked = client.post(prefix + '/longform/fork', json=revision(revised)).json()
        assert forked['phase'] == 'outline_review'
        assert forked['runId'] != revised['runId']
        history = client.get(prefix + '/longform/history').json()
        assert len(history) == 2
        assert history[1]['revisions']
        assert history[0]['runId'] == forked['runId']


def test_output_truncation_is_not_committed(tmp_path):
    model = Model()
    with TestClient(app_for(tmp_path, model)) as client:
        configure(client)
        prefix, state = seed(client, '第一章 标题\n站台来信。', 1)
        original = model.respond
        def truncated(request):
            response = original(request)
            payload = response.json()
            payload['choices'][0]['finish_reason'] = 'length'
            return httpx.Response(200, json=payload)
        model.respond = truncated
        # create_app captured the original bound method: use a separate app with patched transport.
    with TestClient(app_for(tmp_path, model)) as client:
        configure(client)
        response = client.post(prefix + '/longform/advance', json=revision(state))
        assert response.status_code == 502
        saved = client.get(prefix + '/longform').json()
        assert saved['revision'] == state['revision']
        assert saved['analyzedBatches'] == 0
