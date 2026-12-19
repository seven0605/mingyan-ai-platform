from pathlib import Path
import json
import sqlite3
from uuid import uuid4

import httpx
from fastapi.testclient import TestClient
from server.tests.owner import owner_headers
import pytest
from pydantic import ValidationError

from server.app import StoryboardGenerateRequest, build_video_batch_prompt, create_app


class UnavailableCredentials:
    def get(self, name: str) -> str | None:
        raise AssertionError('Unconfigured models must not read the system keychain')

    def set(self, name: str, value: str) -> None:
        raise AssertionError('Isolation tests must not write credentials')


def offline(request: httpx.Request) -> httpx.Response:
    raise AssertionError('Isolation tests must not contact model services')


def app_for(data_dir: Path):
    return create_app(data_dir=data_dir, static_dir=Path('missing'),
                      credential_store=UnavailableCredentials(),
                      model_transport=httpx.MockTransport(offline))


def test_unconfigured_settings_do_not_read_keychain(tmp_path: Path) -> None:
    with TestClient(app_for(tmp_path)) as client:
        for kind in ['text', 'image', 'video']:
            response = client.get(f'/api/settings/{kind}-model', headers=owner_headers(client))
            assert response.status_code == 200
            assert response.json()['configured'] is False
            assert response.json()['hasCredential'] is False
            assert response.json()['provider'] == 'openai-compatible'


def test_storyboard_model_is_user_defined_and_required() -> None:
    assert StoryboardGenerateRequest(targetModel='  custom/video-v9  ').targetModel == 'custom/video-v9'
    for payload in [{}, {'targetModel': '   '}, {'targetModel': 'x' * 161}]:
        with pytest.raises(ValidationError):
            StoryboardGenerateRequest.model_validate(payload)
    assert 'custom/video-v9' in build_video_batch_prompt([], model_name='custom/video-v9')
    assert '当前视频模型' in build_video_batch_prompt([])


def insert(connection: sqlite3.Connection, table: str, **values) -> None:
    columns = ', '.join(values)
    placeholders = ', '.join('?' for _ in values)
    connection.execute(f'INSERT INTO {table} ({columns}) VALUES ({placeholders})', tuple(values.values()))


def seed_pipeline(data_dir: Path, project_id: str, name: str, stamp: str,
                  shared_asset_id: str, shared_image_id: str, master_id: str,
                  confirmed: bool) -> str:
    screenplay = {
        'adaptationMode': 'faithful', 'targetSeconds': 60, 'episodeCount': 1,
        'continuityNotes': [name],
        'episodes': [{
            'episodeNumber': 1, 'title': name, 'sourceRange': '第1章',
            'objective': name, 'centralConflict': name, 'stateChange': name,
            'targetSeconds': 60, 'estimatedSeconds': 60,
            'scenes': [{
                'index': 1, 'heading': '办公室', 'characters': ['值班员'], 'props': [],
                'objective': name, 'obstacle': name, 'estimatedSeconds': 60,
                'sourceRefs': ['第1章'], 'result': name,
                'beats': [{'kind': 'action', 'speaker': '', 'text': name,
                           'sourceRef': '第1章', 'origin': 'source', 'estimatedSeconds': 60}],
            }],
            'endingState': name, 'hook': name, 'qualityNotes': [], 'fidelityStatus': 'passed',
        }],
    }
    groups = []
    for index in range(1, 5):
        start = (index - 1) * 15
        group = dict.fromkeys([
            'purpose', 'hookType', 'metadata', 'sceneDescription', 'firstFrameLock',
            'qualityBase', 'visualStyle', 'spatialRelations', 'actionTimeline',
            'cameraLanguage', 'emotionalTurn', 'keyDialogue', 'negativePrompt',
            'generationParams', 'videoPrompt',
        ], name)
        group.update(index=index, sceneIndex=1, startSeconds=start, endSeconds=start + 15,
                     durationSeconds=15, subjects=['值班员'], segments=[{
                         'startSeconds': start, 'endSeconds': start + 15,
                         **dict.fromkeys(['camera', 'action', 'motionVisual', 'expression',
                                          'environment', 'effects', 'sound'], name),
                     }])
        groups.append(group)
    storyboard = dict(episodeNumber=1, episodeTitle=name, styleBible=name,
                      groups=groups, continuityNotes=[name])
    image_url = f'/api/projects/{project_id}/assets/{shared_asset_id}/images/{shared_image_id}'
    master_url = f'/api/projects/{project_id}/assets/{shared_asset_id}/identity-masters/{master_id}'
    assets = {'standard': {'visualStandard': 'live-action', 'costumeEra': 'auto'}, 'items': [{
        'id': shared_asset_id, 'kind': 'character', 'name': '值班员', 'description': name,
        'status': 'confirmed' if confirmed else 'draft', 'primaryReferenceImageId': shared_image_id,
        'referenceImages': [{'id': shared_image_id, 'url': image_url, 'prompt': name,
                             'model': 'custom/image', 'taskId': str(uuid4()),
                             'aspectRatio': '9:16', 'resolution': '1K', 'createdAt': stamp}],
        'identityMasters': [{'id': master_id, 'url': master_url,
                             'sourceImageId': shared_image_id, 'createdAt': stamp}],
        'identityMasterId': master_id,
    }]}
    image_dir = data_dir / 'generated' / project_id / shared_asset_id
    image_dir.mkdir(parents=True)
    (image_dir / f'{shared_image_id}.png').write_bytes(f'{name}:image'.encode())
    (image_dir / f'identity-{master_id}.png').write_bytes(f'{name}:identity'.encode())
    job_id = str(uuid4())
    video_dir = data_dir / 'generated' / project_id / 'videos'
    video_dir.mkdir()
    (video_dir / f'{job_id}.mp4').write_bytes(f'{name}:video'.encode())
    with sqlite3.connect(data_dir / 'mingyan.sqlite3') as connection:
        insert(connection, 'project_script_plans', project_id=project_id, model='custom/text',
               payload=json.dumps(dict(title=name, format='现代短剧', logline=name, coreConflict=name,
                                       characters=[], relationships=[], scenes=[], adaptationNotes=[])),
               source_updated_at=stamp, updated_at=stamp)
        insert(connection, 'project_screenplays', project_id=project_id, model='custom/text',
               payload=json.dumps(screenplay), source_updated_at=stamp, plan_updated_at=stamp,
               status='approved', approved_at=stamp, updated_at=stamp)
        insert(connection, 'project_storyboards', project_id=project_id, episode_number=1,
               model='custom/text', target_model='custom/video-v9', aspect_ratio='16:9', fps=24,
               total_seconds=60, payload=json.dumps(storyboard), screenplay_updated_at=stamp, updated_at=stamp)
        insert(connection, 'project_assets', project_id=project_id, payload=json.dumps(assets),
               screenplay_updated_at=stamp, storyboard_updated_at=stamp, updated_at=stamp)
        insert(connection, 'asset_batch_plans', project_id=project_id,
               payload=json.dumps(dict(items=[], assetLibraryUpdatedAt=stamp, confirmedAt=stamp)), updated_at=stamp)
        insert(connection, 'video_production_plans', project_id=project_id,
               payload=json.dumps(dict(selectedItemIds=['e1-g1'], referenceImageIds={})),
               storyboard_updated_at=stamp, asset_library_updated_at=stamp, updated_at=stamp)
        insert(connection, 'video_generation_jobs', id=job_id, project_id=project_id,
               batch_id=str(uuid4()), plan_item_id='e1-g1', title=name, prompt=name,
               seconds=15, aspect_ratio='16:9', reference_assets='[]', model='custom/video-v9',
               status='completed', result_url=f'/api/projects/{project_id}/videos/{job_id}/content',
               created_at=stamp, updated_at=stamp)
    return job_id


def test_project_content_confirmation_plans_tasks_and_media_are_isolated(tmp_path: Path) -> None:
    shared_asset_id, shared_image_id, master_id = [str(uuid4()) for _ in range(3)]
    projects = []
    with TestClient(app_for(tmp_path)) as client:
        for index, name in enumerate(['港口来信', '星际值班']):
            project = client.post('/api/projects', json={'name': name}).json()
            project_id = project['id']
            source = client.put(f'/api/projects/{project_id}/source',
                                json={'title': name, 'content': f'第1章\n{name}的值班员在办公室收到来信。'}).json()
            assert client.post(f'/api/projects/{project_id}/analysis').status_code == 200
            job_id = seed_pipeline(tmp_path, project_id, name, source['updatedAt'],
                                   shared_asset_id, shared_image_id, master_id, confirmed=index == 0)
            projects.append((project_id, name, job_id))

        for index, (project_id, name, job_id) in enumerate(projects):
            prefix = f'/api/projects/{project_id}'
            for endpoint in ['source', 'analysis', 'script-plan', 'screenplay', 'assets', 'assets/batch-plan', 'video-plan']:
                response = client.get(f'{prefix}/{endpoint}')
                assert response.status_code == 200, (endpoint, response.text)
                assert response.json()['projectId'] == project_id
            assert client.get(f'{prefix}/script-plan').json()['title'] == name
            assert client.get(f'{prefix}/screenplay').json()['status'] == 'approved'
            boards = client.get(f'{prefix}/storyboards').json()
            assert boards[0]['episodeTitle'] == name
            assert boards[0]['targetModel'] == 'custom/video-v9'
            asset = client.get(f'{prefix}/assets').json()['items'][0]
            assert asset['description'] == name
            assert asset['status'] == ('confirmed' if index == 0 else 'draft')
            assert client.get(asset['referenceImages'][0]['url']).content == f'{name}:image'.encode()
            assert client.get(asset['identityMasters'][0]['url']).content == f'{name}:identity'.encode()
            tasks = client.get(f'{prefix}/tasks').json()
            assert {task['projectId'] for task in tasks} == {project_id}
            assert any(task['id'] == job_id for task in tasks)
            assert client.get(f'{prefix}/videos/{job_id}/content').content == f'{name}:video'.encode()
            other_job_id = projects[1 - index][2]
            assert client.get(f'{prefix}/videos/{other_job_id}/content').status_code == 404
            assert client.post(f'{prefix}/tasks/{other_job_id}/retry').status_code == 404

        first_id = projects[0][0]
        client.put(f'/api/projects/{first_id}/source', json={'title': '修订稿', 'content': '仅修改第一个项目。'})
        assert client.get(f'/api/projects/{projects[1][0]}/source').json()['title'] == projects[1][1]
        assert client.get(f'/api/projects/{projects[1][0]}/screenplay').json()['status'] == 'approved'

    with TestClient(app_for(tmp_path)) as client:
        assert client.get(f'/api/projects/{projects[0][0]}/source').json()['content'] == '仅修改第一个项目。'
        assert client.get(f'/api/projects/{projects[1][0]}/source').json()['title'] == projects[1][1]
