import hashlib
import io
import sqlite3
import zipfile
import httpx
import pytest
from fastapi.testclient import TestClient
from server import hosted_assets, project_references
from server.tests.test_asset_automation import image_config, PNG
from server.tests.test_film_h8 import app, video
from server.tests.test_hosted_assets import setup
from server.tests.test_one_click_video import VideoModel, seed_video


class Provider(VideoModel):
    url="https://images.example.invalid/files/synthetic.png"
    def respond(self, req):
        if req.url.path=="/v1/media/status":
            assert req.method=='GET' and req.url.params['task_id']=='fixture'
            assert req.headers["authorization"]=="Bearer synthetic-test-only"
            return httpx.Response(200,json=dict(is_final=True,state="success",result_url=self.url))
        if str(req.url)==self.url or req.url.path.startswith("/media/"):
            assert req.method=='GET' and 'authorization' not in req.headers
            return httpx.Response(200, content=PNG, headers={"content-type":"image/png"})
        return super().respond(req)


def setup_plan(c,root):
    prefix,plan,_,lib=seed_video(c,root,1)
    video(c)
    image_config(c)
    item=next(i for i in lib['items'] if i['id']==plan['items'][-1]['assetReferences'][-1]['assetId'])
    iid=item['primaryReferenceImageId']
    with sqlite3.connect(root/'mingyan.sqlite3') as db:
        db.execute("""INSERT INTO asset_generation_jobs(id,project_id,batch_id,asset_id,asset_kind,title,
        prompt,aspect_ratio,model,status,provider_task_id,created_at,updated_at)
        VALUES(?,?,'test',?,'character','synthetic','test','16:9','user-selected-image','completed',
        'fixture','2099-01-01','2099-01-01')""",(iid,prefix.split('/')[-1],item['id']))
    saved=c.post(prefix+'/video-plan',json={'itemIds':[i['id'] for i in plan['items']]}).json()
    return prefix,saved['confirmedAt']


def test_project_self_service(tmp_path,monkeypatch):
    setup(tmp_path,"https://video.invalid")
    model=Provider(tmp_path)
    monkeypatch.setattr(project_references,'public_image',lambda url,key:url==model.url)
    with TestClient(app(tmp_path,model)) as c:
        prefix,revision=setup_plan(c,tmp_path)
        pid=prefix.split('/')[-1]
        route=prefix+'/reference-preparation'
        params=dict(source='plan',revision=revision)
        resp=c.get(route,params=params)
        assert resp.is_success and 'fixture' not in resp.text
        data=resp.json()
        assert data['missing']==data['available']==1
        params['version']=data['version']
        assert c.get(prefix+'/hosted-assets?director=true').status_code==403
        assert c.post('/api/settings/image-model/test').status_code==403
        assert c.get(route+'/files',params=dict(params,version="stale")).status_code==409
        assert c.post(route+'/prepare',params=dict(params,revision='stale')).status_code==409
        assert c.post(route+'/prepare',params=params,headers={'Origin':'https://bad.invalid'}).status_code==403
        assert c.post(route+'/match',params=params,json={'canvas':True,'urls':['invalid']}).status_code==422
        with zipfile.ZipFile(io.BytesIO(c.get(route+'/files',params=params).content)) as z:
            assert len(z.namelist())==1 and z.read(z.namelist()[0])==PNG
        assert c.post(route+'/prepare',params=params).json()=={'count':1}
        assert c.get(route,params=params).json()['missing']==0
        assert c.post(route+'/prepare',params=params).status_code==409
        stored=hosted_assets._file(tmp_path,pid).read_text()
        assert model.url not in stored and 'synthetic-test-only' not in stored
        assert not hosted_assets._file(tmp_path,'canvas').exists()
        with sqlite3.connect(tmp_path/'mingyan.sqlite3') as db:
            assert not db.execute('SELECT 1 FROM video_generation_jobs').fetchone()
        image=next((tmp_path/'generated'/pid).glob('*/*.png'))
        def connect(path):
            db=sqlite3.connect(path)
            db.row_factory=sqlite3.Row
            return db
        from types import SimpleNamespace
        settings=SimpleNamespace(model='user-selected-image',updatedAt=None,baseUrl='https://images.example.invalid/v1')
        def originals(missing,ids):
            return project_references.reusable(connect,tmp_path/'mingyan.sqlite3',tmp_path,pid,missing,
                lambda:(settings,'synthetic-test-only'),httpx.MockTransport(model.respond),expected=ids)
        result=hosted_assets.resolve(tmp_path,pid,'https://video.invalid',{'ref':image},
                                     originals=originals,transport=httpx.MockTransport(model.respond))
        assert result=={'ref':model.url}
        with pytest.raises(RuntimeError,match="已失效"):
            hosted_assets.resolve(tmp_path,pid,'https://video.invalid',{'ref':image},
                                  originals=lambda *_:{},transport=httpx.MockTransport(model.respond))
        assert c.get(route,params=params).json()['missing']==1


def test_public_manual_match(tmp_path):
    setup(tmp_path,"https://video.invalid")
    model=Provider(tmp_path)
    model.url='http://localhost/unsafe'
    with TestClient(app(tmp_path,model)) as c:
        prefix,revision=setup_plan(c,tmp_path)
        api=prefix+'/reference-preparation'
        params=dict(source='plan',revision=revision)
        params['version']=c.get(api,params=params).json()['version']
        assert c.post(api+'/prepare',params=params).json()=={'count':0}
        assert c.post(api+'/match',params=params,json={'urls':[model.url]}).status_code==409
        url="https://video.invalid/media/"+hashlib.sha256(PNG).hexdigest()+".png"
        assert c.post(api+'/match',params=params,json={'urls':[url]}).json()=={'count':1}
        assert c.get(api,params=params).json()['missing']==0
        assert url not in c.get(api,params=params).text
        assert c.post(api+'/match',params=params,json={'urls':[url]}).status_code==409


def test_reject_sensitive_result_urls():
    def addresses(*args,**kw):
        return [(None,None,None,None,('127.0.0.1',443))]
    for path in ['https://user@example.org/a.png','https://example.org/a.png?key=test','http://example.org/img.png',
                 'https://example.org/test-secret/png','https://127.0.0.1/a.png','https://example.org/image.png']:
        assert not project_references.public_image(path,"test-secret",lookup=addresses)
