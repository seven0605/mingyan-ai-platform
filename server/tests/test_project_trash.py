import sqlite3

import pytest
from fastapi.testclient import TestClient

from server.tests.test_local_export import app, seed, synthetic_media


def test_recycle_restore_after_restart(tmp_path, synthetic_media):
    with TestClient(app(tmp_path)) as client:
        prefix, batch, jobs = seed(client, tmp_path, synthetic_media, items=('e1-g1',))
        project = client.get('/api/projects').json()[0]
        other = client.post('/api/projects', json={'name': project['name']}).json()
        clips = {p: p.read_bytes() for p in (tmp_path/'generated').rglob('*.mp4')}
        assert clips
        assert client.delete(prefix).json() == project
        assert client.get('/api/projects').json() == [other]
        assert client.patch(prefix+'/stage', json={'stage':'script'}).status_code == 409
        assert client.delete(prefix).status_code == 409
        assert client.delete('/api/projects/unknown').status_code == 404
    with TestClient(app(tmp_path)) as client:
        assert client.get('/api/projects').json() == [other]
        assert client.get('/api/project-trash').json() == [project]
        restore = '/api/project-trash/'+project['id']+'/restore'
        assert client.post(restore).json() == project
        assert client.post(restore).status_code == 404
        assert project in client.get('/api/projects').json()
        assert client.get('/api/project-trash').json() == []
        assert client.get(prefix+'/exports/batches').json()[0]['ready']
        assert all(p.read_bytes() == content for p, content in clips.items())


@pytest.mark.parametrize('status', ['queued', 'running', 'interrupted'])
def test_trash_blocks_active_jobs_only(tmp_path, synthetic_media, status):
    with TestClient(app(tmp_path)) as client:
        prefix, _, jobs = seed(client, tmp_path, synthetic_media, items=('e1-g1',), statuses=[status])
        if status != 'interrupted':
            assert client.delete(prefix).status_code == 409
            assert client.get('/api/project-trash').json() == []
        else:
            with sqlite3.connect(tmp_path/'mingyan.sqlite3') as db:
                db.execute("INSERT INTO api_video_requests(job_id,profile,estimate_fen,attempts,pending) VALUES (?,'test',0,1,1)", (jobs[0],))
            assert client.delete(prefix).status_code == 409
            with sqlite3.connect(tmp_path/'mingyan.sqlite3') as db:
                db.execute("UPDATE api_video_requests SET pending=0 WHERE job_id=?", (jobs[0],))
            assert client.delete(prefix).status_code == 200
