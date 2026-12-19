import httpx
import pytest
from fastapi.testclient import TestClient
from server.tests.owner import owner_headers
from server.tests.test_asset_automation import AssetsModel, seed_assets, image_config, start
from server.tests.test_longform import app_for
from server.app import AssetStandardSettings, asset_standard_signature

class Channel(AssetsModel):
    def __init__(self):
        super().__init__()
        self.checks=0
        self.code=401
        self.reject_media=False

    def respond(self,request):
        if request.url.path.endswith('/models'):
            self.checks+=1
            assert request.method=='GET' and not request.content
            assert request.headers['authorization']=='Bearer synthetic-test-only'
            if self.code!=200:
                return httpx.Response(self.code,json={'error':'unsafe-upstream-body'})
        if self.reject_media and request.url.path.endswith('/media/generate'):
            return httpx.Response(401,json={'error':'unsafe-upstream-body'})
        return super().respond(request)

def plan(c):
    path,lib=seed_assets(c,5)
    image_config(c)
    for x in lib['items']:
        x.update(status='confirmed',description='说明',visualAnchor='造型',continuityNotes='连续',
                 referencePrompt='模拟定妆',promptStandardSignature=asset_standard_signature(AssetStandardSettings()))
    assert c.put(path+'/assets',json=lib).is_success
    assert c.post(path+'/assets/batch-plan',json={'assetIds':[x['id'] for x in lib['items']]}).is_success
    return path

@pytest.mark.parametrize('status',[401,403])
def test_one_catalogue_check_prevents_five_creates(tmp_path,status):
    model=Channel()
    model.code=status
    with TestClient(app_for(tmp_path,model)) as c:
        path=plan(c)
        url=path+'/assets/batch-plan/queue'
        r=c.post(url)
        assert r.status_code==502 and str(status) in r.text and '免生图' in r.text
        assert 'unsafe' not in r.text and 'synthetic-test-only' not in r.text
        assert model.checks==1 and not model.submissions and c.get(path+'/tasks').json()==[]
        model.code=200
        assert c.post(url).is_success and len(model.submissions)==5 and model.checks==2

def test_automation_auth_failure_before_paid_text(tmp_path):
    model=Channel()
    with TestClient(app_for(tmp_path,model)) as c:
        prefix,lib=seed_assets(c,5)
        image_config(c)
        state=start(c,prefix,lib)
        assert '401' in state['error'] and not model.text_batches and not model.submissions
        model.code=200
        assert start(c,prefix,lib)['status']=='completed'

def test_image_header_and_real_generate_rejection(tmp_path):
    model=Channel()
    model.code=200
    with TestClient(app_for(tmp_path,model)) as c:
        path=plan(c)
        settings='/api/settings/image-model'
        body=dict(concurrency=2,apiKey='Bearer synthetic-test-only',baseUrl='https://images.example.invalid/v1',model='user-selected-image')
        assert c.put(settings,headers=owner_headers(c),json=body).is_success
        assert c.post(settings+'/test').status_code==403
        assert '未生成图片' in c.post(settings+'/test',headers=owner_headers(c)).text
        model.reject_media=True
        assert c.post(path+'/assets/batch-plan/queue').is_success
        tasks=c.get(path+'/tasks').json()
        assert sum('未提交' in j['error'] for j in tasks)==3
        first=next(j for j in tasks if '401' in j['error'] and j['assetKind']=='character')
        assert '401' in first['error'] and 'unsafe' not in first['error'] and first['status']=='failed'
        model.code=401
        retry=path+'/tasks/'+first['id']+'/retry'
        assert c.post(retry).status_code==502
        assert first in c.get(path+'/tasks').json()
        # Simulate a local image imported while the initial job was blocked.
        library=c.get(path+'/assets').json()
        card=next(a for a in library['items'] if a['id']==first['assetId'])
        card['referenceImages']=[dict(id='local',url='/local',taskId='',model='local',prompt='local',aspectRatio='9:16',
                                      resolution='1K',createdAt='2099-01-01T00:00:00+00:00')]
        card['primaryReferenceImageId']='local'
        assert c.put(path+'/assets',json=library).is_success
        model.code=200
        model.reject_media=False
        assert c.post(retry).is_success and len(model.submissions)==1
        assert 'images' not in model.submissions[0]['params']
        card=next(a for a in c.get(path+'/assets').json()['items'] if a['id']==first['assetId'])
        assert card['primaryReferenceImageId']=='local' and len(card['referenceImages'])==2

        result=next(j for j in c.get(path+'/tasks').json() if j['id']==first['id'])
        assert result['title'].endswith(' V2') and result['attemptCount']==2
