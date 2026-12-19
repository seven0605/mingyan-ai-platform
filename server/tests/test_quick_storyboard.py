import json

from fastapi.testclient import TestClient

from server.app import ScreenplayEpisode, storyboard_group_blueprints, StoryboardGroup, StoryboardPayload, validate_storyboard_structure
from server.tests.legacy_boards import compile_quick_groups
from server.tests.test_longform import app_for, episode, revision
from server.tests.test_quick_draft import DirectModel, start_direct


def test_quick_dialogue_partition_is_exact_no_repetition_or_missing_characters():
    draft = episode(1, '第1章', 60)
    dialogue = '“来信收到了，请你先留在这里，等我看完再一起出发。”'
    draft['scenes'][0]['beats'][0].update(kind='dialogue', speaker='值班员', text=dialogue)
    ep = ScreenplayEpisode.model_validate(draft)
    blueprints = storyboard_group_blueprints(ep)
    groups = compile_quick_groups(draft, blueprints, aspect_ratio='16:9')
    assert ''.join(g['keyDialogue'].removeprefix('值班员：') for g in groups) == dialogue
    for group in groups:
        group['videoPrompt'] = '沿用当前时间轴和资产。'
    board = StoryboardPayload(episodeNumber=1, episodeTitle='来信', styleBible='本地编排草稿',
        groups=[StoryboardGroup.model_validate(g) for g in groups], continuityNotes=['同场衔接'])
    validate_storyboard_structure(board, ep, blueprints)
    assert all(g['durationSeconds'] <= 15 for g in groups)


def test_long_action_remains_a_complete_instruction_instead_of_cut_words():
    draft = episode(1, '第1章', 60)
    ep = ScreenplayEpisode.model_validate(draft)
    groups = compile_quick_groups(draft, storyboard_group_blueprints(ep), aspect_ratio='16:9')
    assert groups[0]['segments'][0]['action'] == draft['scenes'][0]['beats'][0]['text']
    assert all('延续' in g['segments'][0]['action'] for g in groups[1:])


def test_quick_build_all_is_offline_idempotent_preserves_edits_and_checks_version(tmp_path):
    model = DirectModel()
    with TestClient(app_for(tmp_path, model)) as client:
        prefix, state = start_direct(client, 3)
        state = client.post(prefix + '/longform/advance', json={**revision(state), 'batch': True}).json()
        client.post(prefix + '/longform/publish', json={**revision(state), 'asDraft': True}).raise_for_status()
        script = client.get(prefix + '/screenplay').json()
        payload = dict(screenplayUpdatedAt=script['updatedAt'], aspectRatio='9:16')
        assert client.post(prefix + '/storyboards/quick-build/all', json=payload).status_code == 409
        client.post(prefix + '/screenplay/approve', json={'acceptCurrentDraft': True, 'expectedUpdatedAt': script['updatedAt']}).raise_for_status()
        script = client.get(prefix + '/screenplay').json(); payload['screenplayUpdatedAt'] = script['updatedAt']
        before = len(model.calls)
        built = client.post(prefix + '/storyboards/quick-build/all', json=payload)
        assert built.status_code == 200, built.text
        boards = built.json()
        assert len(boards) == 3 and len(model.calls) == before
        assert all(b['model'] == 'local-screenplay-compiler-v1' for b in boards)
        assert client.post(prefix + '/storyboards/quick-build/all', json=payload).json() == boards
        first = boards[0]; first['groups'][0]['purpose'] = '用户修改的镜头目标'
        edit = client.put(prefix + '/storyboards/1', json=first)
        assert edit.status_code == 200, edit.text
        again = client.post(prefix + '/storyboards/quick-build/all', json=payload).json()
        assert again[0]['groups'][0]['purpose'] == '用户修改的镜头目标'
        assert client.post(prefix + '/storyboards/quick-build/all', json={**payload, 'screenplayUpdatedAt': 'stale'}).status_code == 409
        assert len(model.calls) == before
        assert client.get(prefix + '/tasks').json() == []
