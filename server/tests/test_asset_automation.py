import base64
import hashlib
import json
import sqlite3
from uuid import uuid4
from concurrent.futures import ThreadPoolExecutor
import threading
import httpx
import pytest
from fastapi.testclient import TestClient
from server.tests.owner import owner_headers
from server.app import AssetItem,AssetStandardSettings,asset_standard_signature,is_collective_character,asset_aspect_ratio
from server.asset_auto_prompt import compile_auto_prompt
from server.tests.test_longform import Model,app_for,configure,seed,prepare,confirm_outline,revision
from server.tests.test_batch_screenplays import batch_step

PNG=base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jC1sAAAAASUVORK5CYII=')

class AssetsModel(Model):
    def __init__(self):
        super().__init__();self.text_batches=[];self.submissions=[];self.fail_text_batch=0;self.interrupt_status=False;self.block=None;self.started=None
    def respond(self,request):
        if request.url.path.endswith('/models'):
            return httpx.Response(200,json={'data':[{'id':'user-selected-image'}]})
        if request.url.path.endswith('/media/generate'):
            self.submissions.append(json.loads(request.content));return httpx.Response(200,json={'data':{'task_id':f'mock-{len(self.submissions)}'}})
        if request.url.path.endswith('/media/status'):
            if self.interrupt_status:self.interrupt_status=False;return httpx.Response(503)
            return httpx.Response(200,json={'is_final':True,'state':'success','result_url':'https://fixtures.example.invalid/image.png','cost':.1})
        if request.url.host=='fixtures.example.invalid':return httpx.Response(200,content=PNG,headers={'content-type':'image/png'})
        payload=json.loads(request.content)
        try:body=json.loads(payload['messages'][-1]['content'])
        except ValueError:body={}
        if 'assets' not in body or 'visualStandard' not in body:return super().respond(request)
        self.text_batches.append(body['assets'])
        if self.started:self.started.set()
        if self.block:self.block.wait(timeout=8)
        if len(self.text_batches)==self.fail_text_batch:return httpx.Response(503)
        assets=[dict(id=a['id'],kind=a['kind'],name=a['name'],description='这是剧本已出现的制作资产，用于对应人物场景或物品的视觉设定，不增添身份与情节。',
            visualAnchor='静态视觉设计采用明确轮廓、固定比例、统一主色与稳定材质，关键结构与细节保持一致。'*3,
            continuityNotes='必须固定身份、比例、结构、主色与识别细节；允许随剧情变化的磨损和服装状态应独立保存，不覆盖原有设计。') for a in body['assets']]
        return httpx.Response(200,json={'choices':[{'finish_reason':'stop','message':{'content':json.dumps({'assets':assets},ensure_ascii=False)}}]})


def image_config(client):
    response=client.put('/api/settings/image-model', headers=owner_headers(client),json={'baseUrl':'https://images.example.invalid/v1','model':'user-selected-image','apiKey':'synthetic-test-only','concurrency':2})
    assert response.status_code==200,response.text


def seed_assets(client,count=17):
    configure(client);prefix,state=seed(client,'第一章 来信\n值班员在站台等待来信。',1)
    state=confirm_outline(client,prefix,prepare(client,prefix,state));state=batch_step(client,prefix,state)
    client.post(prefix+'/longform/publish',json={**revision(state),'asDraft':True})
    result=client.post(prefix+'/screenplay/approve',json={'acceptCurrentDraft':True});assert result.status_code==200,result.text
    lib=client.post(prefix+'/assets/extract').json()
    lib['items']=[AssetItem(id=str(uuid4()),kind=['character','scene','prop'][i%3],name=f'合成资产{i+1}').model_dump() for i in range(count)]
    lib=client.put(prefix+'/assets',json=lib).json();return prefix,lib


def start(client,prefix,lib):
    response=client.post(prefix+'/assets/automation',json={'expectedUpdatedAt':lib['updatedAt']});assert response.status_code==200,response.text
    return client.get(prefix+'/assets/automation').json()


def test_one_start_prepares_and_generates_96_assets_and_second_click_does_not_charge_again(tmp_path):
    model=AssetsModel()
    with TestClient(app_for(tmp_path,model)) as client:
        prefix,lib=seed_assets(client,96);image_config(client)
        state=start(client,prefix,lib)
        assert state['status']=='completed',state
        assert (state['prepared'],state['completed'],state['total'])==(96,96,96)
        assert len(model.text_batches)==12 and all(len(g)<=8 for g in model.text_batches)
        assert len(model.submissions)==96
        lib=client.get(prefix+'/assets').json()
        assert all(a['confirmationSource']=='automation' and a['referenceImages'] and a['referencePrompt'] for a in lib['items'])
        assert all(a['status']=='confirmed' and a['promptStandardSignature']==asset_standard_signature(AssetStandardSettings()) for a in lib['items'])
        plan=client.get(prefix+'/assets/batch-plan').json();assert len(plan['items'])==96
        before=(len(model.text_batches),len(model.submissions));state=start(client,prefix,lib)
        assert state['completed']==96 and (len(model.text_batches),len(model.submissions))==before


def test_missing_configuration_is_reported_once_before_any_paid_request(tmp_path):
    model=AssetsModel()
    with TestClient(app_for(tmp_path,model)) as client:
        prefix,lib=seed_assets(client,2);before=(len(model.calls),len(model.text_batches),len(model.submissions))
        response=client.post(prefix+'/assets/automation',json={'expectedUpdatedAt':lib['updatedAt']})
        assert response.status_code==409 and '图像模型' in response.json()['detail']
        assert before==(len(model.calls),len(model.text_batches),len(model.submissions))
        assert client.get(prefix+'/assets/automation').json() is None
        assert client.get(prefix+'/assets').json()==lib


def test_preparation_failure_restarts_from_saved_groups_and_preserves_existing_images(tmp_path):
    model=AssetsModel()
    with TestClient(app_for(tmp_path,model)) as client:
        prefix,lib=seed_assets(client,18);image_config(client)
        item=lib['items'][-1];image_id=str(uuid4())
        item['referenceImages']=[dict(id=image_id,url=f'{prefix}/assets/{item["id"]}/images/{image_id}',prompt='人工保存旧图',model='previous-user-model',taskId='previous-task',aspectRatio='9:16',resolution='1K',createdAt='2026-01-01T00:00:00Z')]
        lib=client.put(prefix+'/assets',json=lib).json();old=lib['items'][-1]
        model.fail_text_batch=2;state=start(client,prefix,lib)
        assert state['status']=='failed' and state['prepared']==8 and not model.submissions
        assert client.get(prefix+'/assets').json()['items'][-1]==old
    model.fail_text_batch=0
    with TestClient(app_for(tmp_path,model)) as client:
        configure(client);image_config(client);lib=client.get(prefix+'/assets').json();state=start(client,prefix,lib)
        assert state['status']=='completed' and state['completed']==17 and state['existingKept']==1
        assert len(model.text_batches)==4 and len(model.submissions)==17
        assert client.get(prefix+'/assets').json()['items'][-1]==old


def test_interrupted_image_reuses_provider_task_and_never_regenerates_completed_images(tmp_path):
    model=AssetsModel()
    with TestClient(app_for(tmp_path,model)) as client:
        prefix,lib=seed_assets(client,3);image_config(client);model.interrupt_status=True
        state=start(client,prefix,lib);assert state['status']=='completed',state
        lib=client.get(prefix+'/assets').json();state=start(client,prefix,lib)
        assert state['status']=='completed' and state['completed']==3
        assert len(model.submissions)==3  # The interrupted provider ID is polled, not posted twice.


def test_duplicate_click_and_other_project_cannot_duplicate_or_overwrite_active_work(tmp_path):
    model=AssetsModel()
    with TestClient(app_for(tmp_path,model)) as client:
        prefix,lib=seed_assets(client,2);image_config(client)
        other,otherlib=seed_assets(client,1)
        model.started=threading.Event();model.block=threading.Event()
        with ThreadPoolExecutor(max_workers=2) as executor:
            future=executor.submit(start,client,prefix,lib);assert model.started.wait(4)
            second=client.post(prefix+'/assets/automation',json={});assert second.status_code==200
            assert client.put(prefix+'/assets',json=lib).status_code==409
            assert client.get(other+'/assets/automation').json() is None
            assert client.get(other+'/assets').json()==otherlib
            model.block.set();state=future.result(timeout=10)
        assert state['status']=='completed' and len(model.text_batches)==1 and len(model.submissions)==2


def test_pause_after_current_group_then_resume_without_repeating_text(tmp_path):
    model=AssetsModel()
    with TestClient(app_for(tmp_path,model)) as client:
        prefix,lib=seed_assets(client,10);image_config(client);model.started=threading.Event();model.block=threading.Event()
        with ThreadPoolExecutor(max_workers=2) as executor:
            future=executor.submit(start,client,prefix,lib);assert model.started.wait(4)
            response=client.post(prefix+'/assets/automation/pause');assert response.status_code==200
            model.block.set();state=future.result(timeout=10)
        assert state['status']=='paused' and state['prepared']==8 and not model.submissions
        state=start(client,prefix,client.get(prefix+'/assets').json())
        assert state['status']=='completed' and len(model.text_batches)==2


def test_compiler_uses_selected_style_and_group_identity_without_test_project_names():
    item=AssetItem(id=str(uuid4()),kind='scene',name='车站',description='本站大厅',visualAnchor='砖墙和木椅',continuityNotes='布局不变')
    for visual in ['live-action','guofeng-3d','handpainted-3d2d','western-dark-medieval','victorian-gothic']:
        standard=AssetStandardSettings(visualStandard=visual)
        prompt=compile_auto_prompt(item,standard,False,asset_aspect_ratio(visual,item.kind,item.name))
        assert '车站' in prompt and '禁止任何人物' in prompt
    for name in ['一众乘客', '三位站务员', '两名旅客', '１２名护卫', '站务员们']:
        assert is_collective_character('character', name)
        assert asset_aspect_ratio('guofeng-3d', 'character', name) == '16:9'
    for name in ['一位旅客', '值班员', '1名护士']:
        assert not is_collective_character('character', name)
    assert not is_collective_character('scene', '三位旅客所在的车站')
    group=AssetItem(id=str(uuid4()),kind='character',name='站务员们')
    prompt=compile_auto_prompt(group,AssetStandardSettings(),True,'16:9')
    assert '不同脸与不同衣服' in prompt and '不使用单人四宫格' in prompt


def test_source_version_change_blocks_start_without_touching_paid_models(tmp_path):
    model=AssetsModel()
    with TestClient(app_for(tmp_path,model)) as client:
        prefix,lib=seed_assets(client,2);image_config(client)
        client.put(prefix+'/source',json={'title':'新原文版本','content':'第一章 来信\n值班员已离开。'})
        response=client.post(prefix+'/assets/automation',json={})
        assert response.status_code==409 and '原文' in response.json()['detail']
        assert not model.text_batches and not model.submissions


def test_completed_card_fields_are_inherited_without_paid_enrichment(tmp_path):
    model=AssetsModel()
    with TestClient(app_for(tmp_path,model)) as client:
        prefix,lib=seed_assets(client,1);image_config(client)
        item=lib['items'][0];item.update(description='人工保存的具体身份',visualAnchor='人工选定的造型',continuityNotes='保留人工固定识别点')
        lib=client.put(prefix+'/assets',json=lib).json();state=start(client,prefix,lib)
        assert state['status']=='completed' and not model.text_batches
        saved=client.get(prefix+'/assets').json()['items'][0]
        assert all(saved[field]==item[field] for field in ['description','visualAnchor','continuityNotes'])


def test_scoped_generation_shared_assets_and_single(tmp_path):
    model=AssetsModel()
    with TestClient(app_for(tmp_path,model)) as client:
        prefix,lib=seed_assets(client,4);image_config(client)
        for item,numbers in zip(lib['items'],[[1,2],[1],[2],[10]]):
            item['appearances']=[f'第 {n} 集 · 第 1 场' for n in numbers]
        lib=client.put(prefix+'/assets',json=lib).json()
        a,b,c,d=[x['id'] for x in lib['items']]
        path=prefix+'/assets/automation'
        def submit(lib,ids,**kw):
            return client.post(path,json=dict(expectedUpdatedAt=lib['updatedAt'],assetIds=ids,**kw))
        for ids in [None,[],[a,a],[a,'unknown'],[a,c],[d]]:
            assert submit(lib,ids,episodeNumber=1).status_code in (409,422)
        assert client.post(path,json={'assetId':a}).status_code==422
        assert client.post(path,json={'assetIds':[a]}).status_code==422
        assert not model.text_batches and not model.submissions
        assert submit(lib,[a]).status_code==200
        assert submit(lib,[b]).status_code==409
        updated=client.get(prefix+'/assets').json()
        assert updated['items'][1:]==lib['items'][1:]
        assert submit(updated,[a,b],episodeNumber=1).status_code==200
        state=client.get(path).json()
        assert state['assetIds']==[b] and state['existingKept']==1
        updated=client.get(prefix+'/assets').json()
        assert submit(updated,[a,b],episodeNumber=1).json()['total']==0
        assert submit(updated,[a,c],episodeNumber=2).status_code==200
        assert [it['id'] for group in model.text_batches for it in group]==[a,b,c]
        assert len(model.submissions)==3
        assert client.get(prefix+'/assets').json()['items'][3]==lib['items'][3]


def test_narrow_after_failed_full_run(tmp_path):
    model=AssetsModel();model.fail_text_batch=1
    with TestClient(app_for(tmp_path,model)) as client:
        prefix,lib=seed_assets(client,5);image_config(client)
        assert start(client,prefix,lib)['status']=='failed'
        lib=client.get(prefix+'/assets').json()
        ids=[lib['items'][2]['id'],lib['items'][4]['id']]
        path=prefix+'/assets/automation'
        assert client.post(path,json=dict(expectedUpdatedAt=lib['updatedAt'],assetIds=ids)).status_code==200
        state=client.get(path).json()
        assert state['assetIds']==ids and state['completed']==2 and len(model.submissions)==2
        assert [x['id'] for x in model.text_batches[-1]]==ids
