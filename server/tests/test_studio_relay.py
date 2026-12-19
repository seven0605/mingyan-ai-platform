"""Reproduce a paused board after 24 text calls without contacting a model."""
import json
import sqlite3
from types import SimpleNamespace
import httpx
from fastapi.testclient import TestClient
from server.managed_relay import local_relay, build_relay
from server.director_boards import fetch_reply

def test_installed_studio_continues_episode(tmp_path):
    (tmp_path/'enable-isolated-test').touch()
    with sqlite3.connect(tmp_path/'mingyan.sqlite3') as db:
        db.execute('create table model_settings(kind,base_url,model,credential_bound)')
        db.executemany('insert into model_settings values(?,?,?,1)',[(k,'https://service.invalid/v1',k) for k in ('text','image','video')])
    (tmp_path/'video-catalog.json').write_text(json.dumps(dict(models=[dict(
        baseUrl="https://service.invalid/v1",model="video",template="苏沐 H8",minSeconds=4,
        maxSeconds=45,maxImages=50,perSecondFen=28,perClipFen=0)])))
    seen=[]
    def upstream(req):
        assert req.headers['authorization']=='Bearer fake-model-test-key'
        data=json.loads(req.content)
        seen.append(data)
        if data.get('prompt')=='busy':return httpx.Response(429)
        return httpx.Response(200,json={'choices':[{'message':{'content':'retained'}}],
              'id':'vid-'+str(len(seen)),'data':{'task_id':len(seen)}})
    store=SimpleNamespace(get=lambda key:'fake-model-test-key')
    app=local_relay(tmp_path,store,httpx.MockTransport(upstream))
    client=TestClient(app,client=('127.0.0.1',32222))
    client.headers.update({'Authorization':'Bearer '+'d'*64})
    assert client.get('/profile').json()['dailyLimits'] is None
    assert client.get('/profile',headers={'Origin':'http://foreign.invalid'}).status_code==403
    assert client.get('/profile',headers={'Authorization':'Bearer '+'f'*64}).status_code==403
    assert TestClient(app,client=('192.0.2.2',3211)).get('/profile',headers=client.headers).status_code==403
    def forward(req):
        result=client.post('/text'+req.url.path,content=req.content)
        return httpx.Response(result.status_code,content=result.content)
    transport=httpx.MockTransport(forward)
    settings=SimpleNamespace(baseUrl='https://text.mingyan.invalid/v1',model='text')
    for i in range(23):
        assert client.post('/text/v1/chat/completions',json=dict(model='text',messages=[])).is_success
    for group in range(1,13):
        fetch_reply(transport,(settings,'managed'),[{'role':'user','content':str(group)}])
    assert [d['messages'][0]['content'] for d in seen[23:]]==list(map(str,range(1,13)))
    for i in range(4):
        assert client.post('/image/v1/media/generate',json=dict(model='image',prompt='test')).is_success
    assert client.post('/video/v1/videos',json=dict(model='video',prompt='test',seconds=15)).is_success
    assert client.post('/video/v1/videos',json=dict(model='video',prompt='busy',seconds=4)).status_code==429
    with sqlite3.connect(tmp_path/'isolated-service/devices.db') as db:
        assert db.execute("select count(*) from requests where kind='text' and status=200").fetchone()[0]==35
        assert db.execute("select count(*) from requests where status=429").fetchone()[0]==1

def test_legacy_remote_limit_ignored(tmp_path):
    cfg={k:dict(model=k,url='https://service.invalid') for k in ('text','image','video')}
    cfg.update(slots=1,limits=dict(text=0),catalog={})
    c=TestClient(build_relay(tmp_path,lambda:cfg,lambda k:'fake-test-key',httpx.MockTransport(lambda _:httpx.Response(200,json={"ok":True}))))
    c.headers.update({'Authorization':'Bearer '+'a'*64})
    assert c.get('/profile').json()['dailyLimits'] is None
    assert c.post('/text/v1/chat/completions',json=dict(model='text')).status_code==200
