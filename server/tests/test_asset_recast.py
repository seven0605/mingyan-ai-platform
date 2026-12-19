import copy
import json
from uuid import uuid4
from fastapi.testclient import TestClient
from server.tests.test_asset_automation import AssetsModel,seed_assets,image_config,start
from server.tests.test_longform import app_for


def test_explicit_recast_only_selected_preserves_history_and_is_idempotent(tmp_path):
    model=AssetsModel()
    with TestClient(app_for(tmp_path,model)) as client:
        prefix,lib=seed_assets(client,7);image_config(client);start(client,prefix,lib)
        old=client.get(prefix+'/assets').json();selected=[a for a in old['items'] if a['kind']=='character'][:2]
        request=dict(requestId=str(uuid4()),expectedUpdatedAt=old['updatedAt'],sourceImages={a['id']:a['primaryReferenceImageId'] for a in selected},reason='用户纠正初始身份设定')
        before=len(model.submissions);response=client.post(prefix+'/assets/recast',json=request)
        assert response.status_code==200,response.text
        assert len(model.submissions)==before+2
        assert all('images' not in call['params'] for call in model.submissions[-2:])
        after=client.get(prefix+'/assets').json();old_by={a['id']:a for a in old['items']}
        for a in after['items']:
            previous=old_by[a['id']]
            if a['id'] not in request['sourceImages']:assert a==previous
            else:
                assert a['referenceImages'][:-1]==previous['referenceImages']
                assert a['primaryReferenceImageId']==previous['primaryReferenceImageId'] and a['status']=='draft'
                assert not a['referenceImages'][-1]['identityReferenceImageId']
        assert client.post(prefix+'/assets/recast',json=request).status_code==200
        assert len(model.submissions)==before+2
        assert client.post(prefix+'/assets/recast',json={**request,'reason':'改变请求'}).status_code==409
        assert len(model.submissions)==before+2


def test_recast_stale_source_missing_asset_and_other_project_cannot_charge(tmp_path):
    model=AssetsModel()
    with TestClient(app_for(tmp_path,model)) as client:
        prefix,lib=seed_assets(client,1);image_config(client);start(client,prefix,lib)
        lib=client.get(prefix+'/assets').json();asset=lib['items'][0]
        request=dict(requestId=str(uuid4()),expectedUpdatedAt='stale',sourceImages={asset['id']:asset['primaryReferenceImageId']},reason='确认纠正')
        before=len(model.submissions)
        assert client.post(prefix+'/assets/recast',json=request).status_code==409
        request['expectedUpdatedAt']=lib['updatedAt'];request['sourceImages']={str(uuid4()):asset['primaryReferenceImageId']}
        assert client.post(prefix+'/assets/recast',json=request).status_code==409
        assert len(model.submissions)==before


def test_repair_card_checks_layout_and_adopts_only_on_confirmation(tmp_path):
    from server.app import is_collective_character
    assert is_collective_character('character','侍女','三位成年侍女')
    assert not is_collective_character('character','侍女','一位成年侍女')
    model=AssetsModel()
    with TestClient(app_for(tmp_path,model)) as client:
        prefix,lib=seed_assets(client,7);image_config(client);start(client,prefix,lib)
        path=prefix+'/assets'
        old=client.get(path).json()
        asset=next(a for a in old['items'] if a['kind']=='character')
        aid=asset['id']
        asset['referencePrompt']='单人全身定妆照，无拼贴、无分栏'
        update=client.put(path,params={'expectedUpdatedAt':old['updatedAt']},json={'items':old['items'],'standard':old['standard']})
        assert update.status_code==200,update.text
        before=len(model.submissions)
        assert client.post(path+'/batch-plan',json={'assetIds':[aid]}).status_code==409
        assert len(model.submissions)==before
        request=dict(requestId=str(uuid4()),expectedUpdatedAt=update.json()['updatedAt'],
                     sourceImages={aid:asset['primaryReferenceImageId']},reason='按固定模板纠正版式',repairLayout=True)
        for _ in range(2):
            response=client.post(path+'/recast',json=request)
            assert response.status_code==200,response.text
        assert len(model.submissions)==before+1
        assert 'images' not in model.submissions[-1]['params']
        new=client.get(path).json()
        item=next(a for a in new['items'] if a['id']==aid)
        assert item['primaryReferenceImageId']==asset['primaryReferenceImageId'] and item['status']=='draft'
        image=item['referenceImages'][-1]
        assert all(key in image['prompt'] for key in ('四宫格','90°','45%','55%','鞋底','180°','中性灰'))
        assert '无分栏' not in image['prompt']
        assert image['prompt'] in json.dumps(model.submissions[-1],ensure_ascii=False).replace('\\n','\n')
        adopt=client.put(path+f"/{aid}/images/{image['id']}/primary",params={'expectedUpdatedAt':new['updatedAt'],'confirmTemplate':'true'})
        assert adopt.status_code==200,adopt.text
        fixed=next(a for a in adopt.json()['items'] if a['id']==aid)
        assert fixed['status']=='confirmed' and fixed['primaryReferenceImageId']==image['id']
        assert fixed['referencePrompt']==image['prompt'] and len(model.submissions)==before+1
