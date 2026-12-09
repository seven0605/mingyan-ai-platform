import json
import sqlite3

import pytest
from fastapi.testclient import TestClient

from server.chapters import CHAPTER_HEADING, chapter_index, episode_ranges, source_chunks, require_narrative
from server.app import split_source_into_episode_segments
from server.tests.test_longform import Model, app_for, configure, seed, prepare, confirm_outline, advance, confirm_episode, revision


def novel(count=10):
    titles = [f'第{i}章 来信{i}' for i in range(1, count + 1)]
    front = '书名\n第一卷 归途\n合订本\n正文初稿\n\n目录\n' + '\n'.join(titles) + '\n\n'
    body = ''.join(title + '\n' + f'值班员在站台等待来信，记录本章独有事件{i}。\n' * 100 for i, title in enumerate(titles, 1))
    return front + body, len(front), titles


def legacy_chapters(text):
    matches = list(CHAPTER_HEADING.finditer(text))
    return [dict(index=i + 1, title=m.group('title'), start=0 if i == 0 else m.start(),
        end=matches[i + 1].start() if i + 1 < len(matches) else len(text)) for i, m in enumerate(matches)]


def test_contents_and_volume_are_not_production_chapters():
    text, start, titles = novel()
    assert len(legacy_chapters(text)) == 21  # The exact old failure pattern.
    chapters = chapter_index(text)
    assert len(chapters) == 10
    assert chapters[0]['start'] == start
    assert [c['title'] for c in chapters] == titles
    assert ''.join(text[c['start']:c['end']] for c in chapters) == text[start:]
    chunks = source_chunks(text, 8000)
    assert ''.join(text[c['start']:c['end']] for c in chunks) == text[start:]
    ranges = episode_ranges(text, 5)
    assert ''.join(text[c['start']:c['end']] for c in ranges) == text[start:]
    for item in ranges:
        piece = text[item['start']:item['end']]
        assert len(piece) > 1000 and '值班员' in piece
    direct = split_source_into_episode_segments(text, 5)
    assert all('值班员' in content and '目录' not in content for _, content, _ in direct)


def test_toc_page_numbers_and_spacing_do_not_need_identical_titles():
    text = '目录\n第一章  出发……1\n第二章 回来……8\n\n第一章 出发\n值班员开始巡查。\n第二章 回来\n值班员收到信。'
    indexed = chapter_index(text)
    assert len(indexed) == 2
    assert text[indexed[0]['start']:].startswith('第一章 出发\n值班员')


def test_repeated_real_titles_and_actual_prologue_are_preserved():
    text = '序章 起点\n值班员接到通知。\n第一卷 旧站\n第一章 来信\n第一封来信到了。\n第二卷 新站\n第一章 来信\n第二封来信到了。'
    chapters = chapter_index(text)
    assert len(chapters) == 3
    assert ''.join(text[c['start']:c['end']] for c in chapters) == text
    assert chapters[1]['title'] == chapters[2]['title']


@pytest.mark.parametrize('text', ['目录\n第一章 出发\n第二章 回来\n', '第一章 出发\n\n第二章 回来\n'])
def test_heading_only_input_is_rejected_before_paid_calls(tmp_path, text):
    with pytest.raises(ValueError, match='没有正文'):
        require_narrative(text)
    model = Model()
    with TestClient(app_for(tmp_path, model)) as client:
        configure(client)
        pid = client.post('/api/projects', json={'name': '目录测试'}).json()['id']
        prefix = f'/api/projects/{pid}'
        client.put(prefix + '/source', json={'title': '目录', 'content': text})
        response = client.post(prefix + '/longform', json={'episodeCount': 1, 'workflow': 'chapter-batches'})
        assert response.status_code == 422 and '没有正文' in response.text
        assert model.calls == []


def test_legacy_wrong_scope_is_blocked_and_repair_preserves_every_old_row(tmp_path):
    model = Model(); text, start, _ = novel()
    with TestClient(app_for(tmp_path, model)) as client:
        configure(client)
        prefix, state = seed(client, text, 5)
        state = client.post(prefix + '/longform', json={'episodeCount': 5, 'targetSeconds': 60,
            'workflow': 'chapter-batches', 'chaptersPerBatch': 10}).json()
        assert client.get(prefix + '/source').json()['chapterCount'] == 10
        state = confirm_outline(client, prefix, prepare(client, prefix, state))
        for _ in range(5):
            state = confirm_episode(client, prefix, advance(client, prefix, state))
        response = client.post(prefix + '/longform/publish', json=revision(state))
        assert response.status_code == 200, response.text
        state = response.json()
        with sqlite3.connect(tmp_path / 'mingyan.sqlite3') as db:
            old = json.loads(db.execute('SELECT payload FROM project_longform_runs WHERE id=?', (state['runId'],)).fetchone()[0])
            old['chapters'] = legacy_chapters(text)[:10]
            old['totalSourceChapters'] = 21
            old['ranges'] = [dict(r, start=0, end=old['chapters'][-1]['end']) for r in old['ranges']]
            old_payload = json.dumps(old, ensure_ascii=False)
            db.execute('UPDATE project_longform_runs SET payload=? WHERE id=?', (old_payload, old['runId']))
            script_payload = db.execute('SELECT payload FROM project_screenplays').fetchone()[0]
        calls = len(model.calls)
        saved = client.get(prefix + '/longform').json()
        assert '目录' in saved['sourceScopeIssue']
        assert client.post(prefix + '/longform/advance', json=revision(saved)).status_code == 409
        assert client.post(prefix + '/longform/publish', json=revision(saved)).status_code == 409
        assert client.post(prefix + '/screenplay/approve', json={'acceptCurrentDraft': True}).status_code == 409
        assert client.get(prefix + '/screenplay').json()['sourceScopeIssue']
        repaired = client.post(prefix + '/longform/repair-source-scope', json=revision(saved))
        assert repaired.status_code == 200, repaired.text
        fresh = repaired.json()
        assert fresh['phase'] == 'analysis' and fresh['episodes'] == []
        assert not fresh['sourceScopeIssue']
        assert fresh['totalSourceChapters'] == 10 and len(fresh['chapters']) == 10
        assert fresh['ranges'][0]['start'] == start
        assert fresh['ranges'][-1]['end'] == len(text)
        assert fresh['repairedFromRunId'] == old['runId']
        assert len(model.calls) == calls
        assert client.get(prefix + '/source').json()['content'] == text
        with sqlite3.connect(tmp_path / 'mingyan.sqlite3') as db:
            assert db.execute('SELECT payload FROM project_longform_runs WHERE id=?', (old['runId'],)).fetchone()[0] == old_payload
            assert db.execute('SELECT payload FROM project_screenplays').fetchone()[0] == script_payload
        # Repeated repair returns the same fresh version and cannot fork duplicates.
        same = client.post(prefix + '/longform/repair-source-scope', json=revision(fresh)).json()
        assert same['runId'] == fresh['runId']
        history = client.get(prefix + '/longform/history').json()
        assert any(item['runId'] == old['runId'] and len(item['episodes']) == 5 for item in history)
