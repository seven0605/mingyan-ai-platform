import json
from pathlib import Path
import sqlite3
from uuid import uuid4
import httpx
from fastapi.testclient import TestClient
from server.tests.owner import owner_headers

from server.app import asset_standard_signature, AssetStandardSettings, build_asset_library, ScreenplayPayload, AssetLibraryPayload, AssetItem
from server.story_analysis import analyze_story
from server.tests.test_longform import Model, app_for, configure, seed, prepare, confirm_outline, advance, confirm_episode, revision, episode


def names(count):
    return ['玄'+chr(0x4e00+i)+'宁' for i in range(count)]


def test_local_index_has_no_top_sixteen_cap_and_reports_real_scope():
    people=names(90)
    text=''.join(f'第{chapter}章 标题\n'+''.join(f'{name}说道：“准备出发。”\n' for name in people[(chapter-1)*9:chapter*9]) for chapter in range(1,11))
    text+='第11章 后续未分析\n后续人物说道：“不应进入本批索引。”'
    result=analyze_story(text,1,10)
    assert {r['name'] for r in result['characters']}==set(people)
    assert result['coverage']['processedChapters']==10
    assert result['coverage']['totalChapters']==11
    assert result['coverage']['candidateLimit'] is None
    assert result['coverage']['semanticAnalysis'] is False
    assert all(r['evidence'] and r['chapters'] for r in result['characters'])
    assert result['coverage']['processedCharacters']<len(text)
    assert sum(r['charCount'] for r in result['plotNodes'])==result['coverage']['processedCharacters']


class DenseModel(Model):
    def respond(self,request):
        response=super().respond(request)
        payload=json.loads(request.content);user=payload['messages'][-1]['content']
        try:body=json.loads(user)
        except ValueError:return response
        if body.get('task') not in ['分章理解与人物枚举','分章人物枚举']:return response
        raw=body['source'];found=[name for name in names(100) if name in raw]
        data=response.json();output=json.loads(data['choices'][0]['message']['content'])
        output['characters']=[dict(name=name,aliases=[],description='原文中出现的人物',evidence=[name+'说道：“准备出发。”']) for name in found]
        data['choices'][0]['message']['content']=json.dumps(output,ensure_ascii=False)
        return httpx.Response(200,json=data)


def test_full_batch_character_catalog_survives_digest_and_supports_paging(tmp_path):
    model=DenseModel()
    raw='第一章 多人场景\n'+''.join(name+'说道：“准备出发。”\n' for name in names(90))
    with TestClient(app_for(tmp_path,model)) as client:
        configure(client);prefix,state=seed(client,raw,1)
        state=advance(client,prefix,state)
        assert state['characterNames']==90
        page=client.get(prefix+'/longform/characters?pageSize=50').json()
        assert page['total']==90 and len(page['items'])==50
        second=client.get(prefix+'/longform/characters?page=2&pageSize=50').json()
        assert len(second['items'])==40
        assert len({r['name'] for r in page['items']+second['items']})==90
        detail=client.get(prefix+'/longform/characters/detail',params={'name':names(90)[-1]}).json()
        assert detail['total']==1 and names(90)[-1] in detail['items'][0]['evidence'][0]
        state=prepare(client,prefix,state)
        assert state['characterNames']==90  # the bounded digest has not replaced the registry
        other,_=seed(client,'第一章 另一项目\n另一段原文。',1)
        assert client.get(other+'/longform/characters').json()['total']==0
    with TestClient(app_for(tmp_path,model)) as client:
        assert client.get(prefix+'/longform/characters').json()['total']==90


def seed_asset(path,project_id,kind="character",name="值班员"):
    aid,iid=str(uuid4()),str(uuid4());stamp='2026-11-26T00:00:00+00:00'
    library=AssetLibraryPayload(items=[AssetItem(id=aid,kind=kind,name=name,status='confirmed',
        description='已确认的值班员',visualAnchor='同一演员',continuityNotes='保持身份',referencePrompt='制服角色',
        promptStandardSignature=asset_standard_signature(AssetStandardSettings()),
        referenceImages=[dict(id=iid,url=f'/api/projects/{project_id}/assets/{aid}/images/{iid}',prompt='原造型',model='synthetic',taskId=str(uuid4()),aspectRatio='9:16',resolution='1K',createdAt=stamp)],primaryReferenceImageId=iid)])
    with sqlite3.connect(path/'mingyan.sqlite3') as db:
        s=db.execute('SELECT updated_at FROM project_screenplays WHERE project_id=?',(project_id,)).fetchone()[0]
        existing=db.execute('SELECT payload FROM project_assets WHERE project_id=?',(project_id,)).fetchone()
        if existing:
            previous=AssetLibraryPayload.model_validate(json.loads(existing[0]));previous.items.extend(library.items);library=previous
        db.execute('INSERT INTO project_assets VALUES (?,?,?,NULL,?) ON CONFLICT(project_id) DO UPDATE SET payload=excluded.payload',(project_id,library.model_dump_json(),s,stamp))
    directory=path/'generated'/project_id/aid;directory.mkdir(parents=True);(directory/(iid+'.png')).write_bytes(b'\x89PNG\r\n\x1a\nsynthetic')
    return aid,iid


def finish_batch(client,prefix,state):
    state=prepare(client,prefix,state);state=confirm_outline(client,prefix,state)
    state=advance(client,prefix,state);state=confirm_episode(client,prefix,state)
    response=client.post(prefix+'/longform/publish',json=revision(state));assert response.status_code==200,response.text
    return response.json()


def test_ten_chapter_production_gate_inheritance_and_new_state_are_versioned(tmp_path):
    model=Model()
    text=''.join(f'第{i}章 站台来信\n值班员在站台等待来信。\n' for i in range(1,26))
    with TestClient(app_for(tmp_path,model)) as client:
        configure(client)
        project=client.post('/api/projects',json={'name':'逐批制作'}).json()['id'];prefix='/api/projects/'+project
        client.put(prefix+'/source',json={'title':'逐批原文','content':text})
        state=client.post(prefix+'/longform',json={'episodeCount':1,'targetSeconds':60,'workflow':'chapter-batches','chaptersPerBatch':10}).json()
        assert (state['chapterStart'],state['chapterEnd'],state['totalSourceChapters'])==(1,10,25)
        assert len(model.calls)==0
        early=client.post(prefix+'/longform/next-batch',json={**revision(state),'productionConfirmed':True,'episodeCount':1})
        assert early.status_code==409
        state=finish_batch(client,prefix,state)
        # No model prompt used later chapters.
        for call in model.calls:
            assert '第11章' not in call['messages'][-1]['content']
        first_script=client.get(prefix+'/screenplay').json()['episodes'][0]
        aid,iid=seed_asset(tmp_path,project)
        assets=client.get(prefix+'/longform/batch-assets').json()
        assert len(assets['items'])==3
        oid=next(item['id'] for item in assets['items'] if item['kind']=='character')
        before=len(model.calls)
        blocked=client.post(prefix+'/longform/next-batch',json={**revision(state),'productionConfirmed':True,'episodeCount':1})
        assert blocked.status_code==409
        chosen=client.put(prefix+'/longform/batch-assets/'+oid,json={**revision(state),'action':'inherit','assetId':aid,'imageId':iid})
        assert chosen.status_code==200,chosen.text;state=chosen.json()
        assert len(model.calls)==before
        for item in assets['items']:
            if item['kind']=='character':continue
            extra_aid,extra_iid=seed_asset(tmp_path,project,item['kind'],item['name'])
            chosen=client.put(prefix+'/longform/batch-assets/'+item['id'],json={**revision(state),'action':'inherit','assetId':extra_aid,'imageId':extra_iid})
            assert chosen.status_code==200,chosen.text;state=chosen.json()
        from types import SimpleNamespace as NS
        from server.batch_assets import apply_batch_reference_choices
        from server.app import apply_video_reference_image_ids
        # A concrete inherited choice becomes the video default; two states require shot selection.
        with sqlite3.connect(tmp_path/'mingyan.sqlite3') as db:
            db.row_factory=sqlite3.Row
            option=NS(id=iid,url='old.png',identityMasterId='',identityMasterUrl='')
            ref=NS(assetId=aid,name='值班员',kind='character',imageId='wrong-default',imageUrl='',identityMasterId='',identityMasterUrl='',requiresStateSelection=False,availableImages=[option])
            item=NS(id='e1-g1',episodeNumber=1,sceneIndex=1,assetReferences=[ref],blockingReasons=[],ready=True)
            apply_batch_reference_choices(db,project,[item]);assert ref.imageId==iid
            variant=str(uuid4());variant_file=tmp_path/'generated'/project/aid/(variant+'.png');variant_file.write_bytes(b'variant')
            payload=json.loads(db.execute('SELECT payload FROM project_assets WHERE project_id=?',(project,)).fetchone()[0])
            a=next(a for a in payload['items'] if a['id']==aid);a['referenceImages'].append({**a['referenceImages'][0],'id':variant})
            db.execute('UPDATE project_assets SET payload=? WHERE project_id=?',(json.dumps(payload),project))
            original=db.execute('SELECT * FROM project_batch_asset_observations WHERE run_id=? AND id=?',(state['runId'],oid)).fetchone()
            choice=json.loads(original['decision']);choice['imageId']=variant
            db.execute('INSERT INTO project_batch_asset_observations VALUES(?,?,?,?,?,?,?)',(state['runId'],str(uuid4()),'character','值班员','另一造型',original['payload'],json.dumps(choice)))
            ref.availableImages.append(NS(id=variant,url='variant.png',identityMasterId='',identityMasterUrl=''))
            apply_batch_reference_choices(db,project,[item]);assert ref.requiresStateSelection
            apply_video_reference_image_ids([item],{'e1-g1':{aid:variant}})
            assert not ref.requiresStateSelection and ref.imageId==variant
            db.rollback();variant_file.unlink()
        with sqlite3.connect(tmp_path/'mingyan.sqlite3') as db:
            db.execute("UPDATE project_screenplays SET status='approved' WHERE project_id=?",(project,))
        response=client.post(prefix+'/longform/next-batch',json={**revision(state),'productionConfirmed':True,'episodeCount':1})
        assert response.status_code==200,response.text;state=response.json()
        assert (state['chapterStart'],state['chapterEnd'],state['episodeOffset'])==(11,20,1)
        state=finish_batch(client,prefix,state)
        second_script=client.get(prefix+'/screenplay').json()
        assert [e['episodeNumber'] for e in second_script['episodes']]==[1,2]
        assert second_script['episodes'][0]['scenes']==first_script['scenes']
        # Revising the current batch replaces only its own tail, never appends a duplicate.
        state=client.post(prefix+'/longform/fork',json=revision(state)).json()
        state=confirm_outline(client,prefix,state);state=advance(client,prefix,state);state=confirm_episode(client,prefix,state)
        response=client.post(prefix+'/longform/publish',json=revision(state))
        assert response.status_code==200,response.text;state=response.json()
        assert client.get(prefix+'/screenplay').json()['episodeCount']==2
        assert client.get(prefix+'/screenplay').json()['episodes'][0]['scenes']==first_script['scenes']
        generated=next(call for call in reversed(model.calls) if '<script_plan>' in call['messages'][-1]['content'])
        assert '第1集结束的站台' in generated['messages'][-1]['content']
        assert client.get(prefix+'/source').json()['content']==text
        assets=client.get(prefix+'/longform/batch-assets').json();oid=next(item['id'] for item in assets['items'] if item['kind']=='character')
        old_library=client.get(prefix+'/assets').json()
        changed=client.put(prefix+'/longform/batch-assets/'+oid,json={**revision(state),'action':'changed','assetId':aid,'state':'雨衣湿透，左臂受伤'})
        assert changed.status_code==200,changed.text;state=changed.json()
        library=client.get(prefix+'/assets').json();asset=library['items'][0]
        assert asset['referenceImages']==old_library['items'][0]['referenceImages']
        assert asset['identityMasters']==old_library['items'][0]['identityMasters']
        assert asset['plannedStates'][0]['description']=='雨衣湿透，左臂受伤'
        bad=client.put(prefix+'/longform/batch-assets/'+oid,json={**revision(state),'action':'bind','assetId':aid,'imageId':iid})
        assert bad.status_code==409  # changed state cannot silently reuse the old image
        assert client.post(prefix+'/longform/next-batch',json={**revision(state),'productionConfirmed':True,'episodeCount':1}).status_code==409
        assert client.get(prefix+'/longform/characters').json()['total']==1
        # Simulate the newly generated state image, bind it, then allow the final 5 chapters.
        choices=client.get(prefix+'/longform/batch-assets').json()
        planned=next(item['decision'] for item in choices['items'] if item['kind']=='character')
        new_image=str(uuid4())
        with sqlite3.connect(tmp_path/'mingyan.sqlite3') as db:
            library=json.loads(db.execute('SELECT payload FROM project_assets WHERE project_id=?',(project,)).fetchone()[0])
            asset=next(a for a in library['items'] if a['id']==aid)
            image={**asset['referenceImages'][0],'id':new_image,'role':'state','stateLabel':planned['stateLabel']}
            asset['referenceImages'].append(image)
            db.execute('UPDATE project_assets SET payload=? WHERE project_id=?',(json.dumps(library),project))
            db.execute("UPDATE project_screenplays SET status='approved' WHERE project_id=?",(project,))
        (tmp_path/'generated'/project/aid/(new_image+'.png')).write_bytes(b'new-state')
        response=client.put(prefix+'/longform/batch-assets/'+oid,json={**revision(state),'action':'bind','assetId':aid,'imageId':new_image})
        assert response.status_code==200,response.text;state=response.json()
        choices=client.get(prefix+'/longform/batch-assets').json()
        for item in choices['items']:
            if item['kind']=='character':continue
            asset=next(a for a in choices['assets'] if a['kind']==item['kind'] and a['name']==item['name'])
            response=client.put(prefix+'/longform/batch-assets/'+item['id'],json={**revision(state),'action':'inherit','assetId':asset['id'],'imageId':asset['images'][0]['id']})
            assert response.status_code==200,response.text;state=response.json()
        before=len(model.calls)
        response=client.post(prefix+'/longform/next-batch',json={**revision(state),'productionConfirmed':True,'episodeCount':1})
        assert response.status_code==200,response.text
        assert (response.json()['chapterStart'],response.json()['chapterEnd'])==(21,25)
        assert len(model.calls)==before


def test_extracting_later_assets_retains_unused_earlier_assets():
    old=AssetLibraryPayload(items=[AssetItem(id=str(uuid4()),kind='prop',name='前批道具',referencePrompt='保留')])
    script=ScreenplayPayload(adaptationMode='faithful',targetSeconds=60,episodeCount=1,episodes=[episode(1,'第一章')],continuityNotes=[])
    result=build_asset_library(str(uuid4()),script,None,[],old)
    assert any(asset.id==old.items[0].id for asset in result.items)


def test_scene_and_prop_state_generation_references_base_and_retains_old_images(tmp_path):
    from server.tests.test_longform import Store
    from server.app import create_app
    seen=[]
    def fake(request):
        if request.url.path.endswith('/media/generate'):
            body=json.loads(request.content);seen.append(body)
            assert body['params']['images'][0].startswith('data:image/png;base64,')
            assert 'CHANGE' in body['prompt']
            return httpx.Response(200,json={'data':{'task_id':str(uuid4())}})
        if request.url.path.endswith('/media/status'):
            return httpx.Response(200,json={'is_final':True,'state':'success','result_url':'https://media.invalid/result.png'})
        if request.url.host=='media.invalid':
            return httpx.Response(200,content=b'\x89PNG\r\n\x1a\nnew-state',headers={'content-type':'image/png'})
        raise AssertionError(str(request.url))
    app=create_app(data_dir=tmp_path,static_dir=Path('/missing'),credential_store=Store(),model_transport=httpx.MockTransport(fake))
    with TestClient(app) as client:
        project=client.post('/api/projects',json={'name':'状态版本'}).json()['id'];prefix='/api/projects/'+project
        source=client.put(prefix+'/source',json={'title':'合成','content':'第一章 状态\n站台与信件。'}).json()
        library=AssetLibraryPayload(items=[]);old_ids={}
        for kind,name in [('scene','站台'),('prop','信件')]:
            aid,iid=str(uuid4()),str(uuid4());old_ids[aid]=iid
            library.items.append(AssetItem(id=aid,kind=kind,name=name,status='confirmed',description='初始状态',visualAnchor='已确认视觉',continuityNotes='延续基本形制',referencePrompt='已确认基础图',
                promptStandardSignature=asset_standard_signature(library.standard),referenceImages=[dict(id=iid,url=f'{prefix}/assets/{aid}/images/{iid}',prompt='旧图',model='synthetic',taskId=str(uuid4()),aspectRatio='16:9',resolution='1K',createdAt=source['updatedAt'])],primaryReferenceImageId=iid))
            directory=tmp_path/'generated'/project/aid;directory.mkdir(parents=True);(directory/(iid+'.png')).write_bytes(b'\x89PNG\r\n\x1a\nold')
        screenplay=ScreenplayPayload(adaptationMode='faithful',targetSeconds=60,episodeCount=1,episodes=[episode(1,'第一章 状态')],continuityNotes=[])
        with sqlite3.connect(tmp_path/'mingyan.sqlite3') as db:
            db.execute("INSERT INTO project_screenplays VALUES(?,?,?,?,?,'approved',?,?)",(project,'synthetic',screenplay.model_dump_json(),source['updatedAt'],source['updatedAt'],source['updatedAt'],source['updatedAt']))
            db.execute('INSERT INTO project_assets VALUES(?,?,?,NULL,?)',(project,library.model_dump_json(),source['updatedAt'],source['updatedAt']))
        client.put('/api/settings/image-model', headers=owner_headers(client),json={'baseUrl':'https://images.invalid','model':'user-selected-image','apiKey':'synthetic-test-only'})
        for aid in old_ids:
            response=client.post(prefix+f'/assets/{aid}/images',json={'mode':'state','stateLabel':'本批变化','statePrompt':'出现雨水与破损'})
            assert response.status_code==200,response.text
            asset=next(a for a in response.json()['items'] if a['id']==aid)
            assert len(asset['referenceImages'])==2
            assert asset['referenceImages'][0]['id']==old_ids[aid]
            assert asset['referenceImages'][1]['role']=='state'
            assert asset['referenceImages'][1]['stateLabel']=='本批变化'
        assert len(seen)==2


def test_fabricated_character_evidence_rejects_whole_batch(tmp_path):
    class BadModel(Model):
        def respond(self,request):
            response=super().respond(request);data=response.json()
            output=json.loads(data['choices'][0]['message']['content'])
            output['characters']=[dict(name='不存在的人',aliases=[],description='伪造',evidence=['伪造的原文'])]
            data['choices'][0]['message']['content']=json.dumps(output,ensure_ascii=False)
            return httpx.Response(200,json=data)
    with TestClient(app_for(tmp_path,BadModel())) as client:
        configure(client);prefix,state=seed(client,'第一章 标题\n值班员等待来信。',1)
        response=client.post(prefix+'/longform/advance',json=revision(state))
        assert response.status_code==502
        saved=client.get(prefix+'/longform').json()
        assert saved['analyzedBatches']==saved['characterBatches']==saved['characterNames']==0
        assert client.get(prefix+'/longform/batch-assets').json()['items']==[]
