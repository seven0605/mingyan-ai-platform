import os
import sqlite3
from uuid import uuid4
import json

from fastapi.testclient import TestClient
from server.project_cover import _jpeg
from server.tests.test_local_export import app, seed, synthetic_media


def test_project_cover_local_movie_and_empty_project(tmp_path, synthetic_media):
    with TestClient(app(tmp_path)) as client:
        a, _, jobs = seed(client, tmp_path, synthetic_media)
        b = '/api/projects/' + client.post('/api/projects', json={'name':'空项目'}).json()['id']
        assert client.get(b+'/cover').status_code == 204
        assert client.get('/api/projects/'+str(uuid4())+'/cover').status_code == 404
        cover = client.get(a+'/cover')
        assert cover.headers['content-type']=='image/jpeg' and cover.content.startswith(b'\xff\xd8')
        assert client.get(a+'/cover').content == cover.content
        folder=tmp_path/'generated'/a.split('/')[-1]/'videos'
        for job in jobs:
            (folder/(job+'.mp4')).write_bytes(b'corrupt')
        assert client.get(a+'/cover').status_code==204


def test_scene_and_linked_file_fallback(tmp_path, synthetic_media):
    with TestClient(app(tmp_path)) as client:
        pid=client.post('/api/projects',json={'name':'场景'}).json()['id']
        aid, ref=str(uuid4()),str(uuid4())
        payload=json.dumps(dict(items=[dict(kind='scene',id=aid,primaryReferenceImageId=ref)]))
        with sqlite3.connect(tmp_path/'mingyan.sqlite3') as db:
            db.execute("INSERT INTO project_assets(project_id,payload,screenplay_updated_at,updated_at) VALUES(?,?,?,?)",(pid,payload,'t','t'))
        folder=tmp_path/'generated'/pid/aid
        folder.mkdir(parents=True)
        file=folder/(ref+'.jpg')
        jpeg=_jpeg(synthetic_media/'red.mp4',0,0)
        file.write_bytes(jpeg)
        assert client.get('/api/projects/'+pid+'/cover').content.startswith(b'\xff\xd8')
        if os.name != 'nt':
            file.rename(tmp_path/'other.jpg')
            file.symlink_to(tmp_path/'other.jpg')
            assert client.get('/api/projects/'+pid+'/cover').status_code==204
