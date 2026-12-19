"""Human decisions for chapter-batch assets. These endpoints NEVER generate media."""
from __future__ import annotations
import hashlib,json,re
from pathlib import Path
from typing import Literal
from uuid import UUID, uuid4, uuid5
from fastapi import HTTPException
from pydantic import BaseModel, Field
from server.character_catalog import Name, Quote, evidence_issues


class AssetObservation(BaseModel):
    kind: Literal['character','scene','prop']
    name: Name
    state: str = Field(min_length=1,max_length=3000)
    evidence: list[Quote] = Field(min_length=1)


ASSET_INSTRUCTION = ('"assets":[{"kind":"character或scene或prop","name":"原文出现的称呼",'
    '"state":"本批有原文依据的可见外观状态；人物服装伤势、场景布置或道具外观；未描述的明确标为待确认",'
    '"evidence":["原文逐字短引"]}]。列出本批涉及的人物、场景、道具及各个有差异的状态，不限固定数量。'
    '名称必须逐字取自本批原文，不要使用“主角的房间”等自行归纳的资产名。至少一条evidence含该name。'
    '同一人物不同服装或伤势应单列状态，不能覆盖较早状态。不得把隐喻或广告列为资产。')


def initialize_batch_assets(connection):
    connection.executescript('''CREATE TABLE IF NOT EXISTS project_batch_asset_observations (
      run_id TEXT NOT NULL REFERENCES project_longform_runs(id) ON DELETE CASCADE,
      id TEXT NOT NULL,kind TEXT NOT NULL,name TEXT NOT NULL,state TEXT NOT NULL,
      payload TEXT NOT NULL,decision TEXT, PRIMARY KEY(run_id,id));''')


def store_observations(connection, run_id, chunk, observations):
    for observation in observations:
        fingerprint=hashlib.sha256((observation['kind']+'\0'+observation['name']+'\0'+observation['state']).encode()).hexdigest()
        oid=str(uuid5(UUID(run_id),fingerprint))
        old=connection.execute('SELECT payload FROM project_batch_asset_observations WHERE run_id=? AND id=?',(run_id,oid)).fetchone()
        payload=json.loads(old['payload']) if old else {'sources':[],'history':[]}
        payload['sources'].append({'batch':chunk['index'],'chapter':chunk['title'],'evidence':observation['evidence']})
        connection.execute('''INSERT INTO project_batch_asset_observations VALUES(?,?,?,?,?,?,NULL)
          ON CONFLICT(run_id,id) DO UPDATE SET payload=excluded.payload''',
          (run_id,oid,observation['kind'],observation['name'],observation['state'],json.dumps(payload,ensure_ascii=False)))


def ready_choices(connection,state):
    # A batch must be published; optional citations are independent of image choices.
    if not state.get('publishedAt'):
        return False
    rows=connection.execute('SELECT decision FROM project_batch_asset_observations WHERE run_id=?',(state['runId'],)).fetchall()
    library=connection.execute('SELECT payload FROM project_assets WHERE project_id=?',(state['projectId'],)).fetchone()
    assets={a['id']:a for a in json.loads(library['payload'])['items']} if library else {}
    for row in rows:
        if not row['decision']:return False
        choice=json.loads(row['decision']);asset=assets.get(choice['assetId'])
        if not asset or asset.get('status')!='confirmed' or not choice.get('imageId'):return False
        if not any(i['id']==choice['imageId'] for i in asset.get('referenceImages',[])):return False
        try:UUID(state['projectId']);UUID(asset['id']);UUID(choice['imageId'])
        except ValueError:return False
        root=Path(connection.execute('PRAGMA database_list').fetchone()[2]).parent/'generated'/state['projectId']/asset['id']
        if not any((root/(choice['imageId']+suffix)).is_file() for suffix in ['.png','.jpg','.jpeg','.webp']):return False
    return True


def copy_observations(connection, previous, current):
    connection.execute('INSERT INTO project_batch_asset_observations SELECT ?,id,kind,name,state,payload,decision FROM project_batch_asset_observations WHERE run_id=?',(current,previous))


class AssetChoice(BaseModel):
    runId: str
    revision: int
    action: Literal['inherit','new','changed','bind']
    assetId: str = ''
    imageId: str = ''
    state: str = Field(default='',max_length=3000)


def register_batch_asset_routes(app,database_path,connect,current,persist,view,stamp,revision_type,library_type,item_type,asset_lock):
    def has_image(project_id,asset,image_id):
        if not image_id or not any(image.id==image_id for image in asset.referenceImages):return False
        try: UUID(project_id);UUID(asset.id);UUID(image_id)
        except ValueError:return False
        directory=database_path.parent/'generated'/project_id/asset.id
        return any((directory/(image_id+extension)).is_file() for extension in ['.png','.jpg','.jpeg','.webp'])

    @app.get('/api/projects/{project_id}/longform/batch-assets')
    def list_assets(project_id:str):
        with connect(database_path) as connection:
            _,state=current(connection,project_id)
            row=connection.execute('SELECT * FROM project_assets WHERE project_id=?',(project_id,)).fetchone()
            library=library_type.model_validate(json.loads(row['payload'])) if row else library_type(items=[])
            observations=[]
            for r in connection.execute('SELECT * FROM project_batch_asset_observations WHERE run_id=? ORDER BY kind,name,id',(state['runId'],)):
                payload=json.loads(r['payload']);decision=json.loads(r['decision']) if r['decision'] else None
                observations.append({'id':r['id'],'kind':r['kind'],'name':r['name'],'state':r['state'],
                    'sources':payload['sources'],'decision':decision})
            return {'runId':state['runId'],'items':observations,
                    'assets':[{'id':a.id,'kind':a.kind,'name':a.name,'status':a.status,
                      'images':[{'id':i.id,'label':i.stateLabel or '资产卡','url':i.url} for i in a.referenceImages]}
                      for a in library.items]}

    @app.put('/api/projects/{project_id}/longform/batch-assets/{observation_id}')
    def choose_asset(project_id:str,observation_id:str,request:AssetChoice):
        with asset_lock, connect(database_path) as connection:
            connection.execute('BEGIN IMMEDIATE')
            source,state=current(connection,project_id,request)
            if not state.get('publishedAt'):raise HTTPException(409,'请先汇总并复核当前批剧本，再处理制作资产')
            observation=connection.execute('SELECT * FROM project_batch_asset_observations WHERE run_id=? AND id=?',(state['runId'],observation_id)).fetchone()
            if not observation:raise HTTPException(404,'本批资产线索不存在')
            row=connection.execute('SELECT * FROM project_assets WHERE project_id=?',(project_id,)).fetchone()
            library=library_type.model_validate(json.loads(row['payload'])) if row else library_type(items=[])
            asset=next((a for a in library.items if a.id==request.assetId),None)
            old=json.loads(observation['decision']) if observation['decision'] else None
            visual_state=request.state.strip() or observation['state']
            if request.action in {'inherit','changed','bind'} and (asset is None or asset.kind!=observation['kind']):
                raise HTTPException(422,'请选择本项目中同类型的已有资产，不自动合并同名资产')
            if request.action=='inherit':
                if asset.status!='confirmed' or not has_image(project_id,asset,request.imageId):
                    raise HTTPException(409,'继承需选择已确认资产的实际存在图片版本')
                decision={'action':'inherit','assetId':asset.id,'imageId':request.imageId,'state':visual_state}
            elif request.action=='bind':
                if not old or old['assetId']!=asset.id:raise HTTPException(409,'请先登记本批新资产或新状态')
                if asset.status!='confirmed' or not has_image(project_id,asset,request.imageId):raise HTTPException(409,'请选择已确认且本地图片存在的版本')
                image=next(i for i in asset.referenceImages if i.id==request.imageId)
                if old['action']=='changed' and image.stateLabel!=old['stateLabel']:
                    raise HTTPException(409,'状态已变化，不能绑定旧图，请先生成本批登记的新状态版本')
                decision={**old,'imageId':request.imageId}
            else:
                if request.action=='new':
                    asset=item_type(id=str(uuid4()),kind=observation['kind'],name=observation['name'],
                                    description=visual_state,sourceRefs=list({s['chapter'] for s in json.loads(observation['payload'])['sources']}))
                    library.items.append(asset)
                    decision={'action':'new','assetId':asset.id,'imageId':'','state':visual_state}
                else:
                    label=f"第{state.get('chapterStart',1)}—{state.get('chapterEnd',len(state['chapters']))}章·{observation['name']}·{observation_id[:6]}"[:80]
                    if not any(r['id']==observation_id for r in asset.plannedStates):
                        asset.plannedStates.append({'id':observation_id,'label':label,'description':visual_state})
                    decision={'action':'changed','assetId':asset.id,'imageId':'','state':visual_state,'stateLabel':label}
                screenplay=connection.execute('SELECT updated_at FROM project_screenplays WHERE project_id=?',(project_id,)).fetchone()
                now=stamp()
                connection.execute('''INSERT INTO project_assets(project_id,payload,screenplay_updated_at,storyboard_updated_at,updated_at)
                    VALUES(?,?,?,NULL,?) ON CONFLICT(project_id) DO UPDATE SET payload=excluded.payload,updated_at=excluded.updated_at''',
                    (project_id,library.model_dump_json(),screenplay['updated_at'],now))
            payload=json.loads(observation['payload'])
            if old:payload['history'].append(old)
            connection.execute('UPDATE project_batch_asset_observations SET decision=?,payload=? WHERE run_id=? AND id=?',
                (json.dumps(decision,ensure_ascii=False),json.dumps(payload,ensure_ascii=False),state['runId'],observation_id))
            saved_plan=connection.execute('SELECT payload FROM video_production_plans WHERE project_id=?',(project_id,)).fetchone()
            if saved_plan:
                selection=json.loads(saved_plan['payload'])
                lower=state.get('episodeOffset',0)+1;upper=lower+state['settings']['episodeCount']-1
                for key,images in selection.get('referenceImageIds',{}).items():
                    match=re.match(r'e(\d+)-',key)
                    if match and lower<=int(match.group(1))<=upper:images.pop(decision['assetId'],None)
                connection.execute("UPDATE video_production_plans SET payload=?,asset_library_updated_at='' WHERE project_id=?",(json.dumps(selection,ensure_ascii=False),project_id))
            persist(connection,state)
            return view(state,source,connection)


def source_notes(connection, state):
    """Re-evaluate legacy excerpts against their own source, without writing on GET."""
    reviews = connection.execute(
        "SELECT payload FROM project_longform_evidence_reviews WHERE run_id=? AND status='pending'",
        (state['runId'],)).fetchall()
    if not reviews:
        return set()
    retained = connection.execute(
        'SELECT content FROM project_source_versions WHERE project_id=? AND source_hash=?',
        (state['projectId'], state['sourceHash'])).fetchone()
    notes = set()
    for row in reviews:
        review = json.loads(row['payload'])
        issues = review.get('issues', [])
        if retained and review.get('chunk') and review.get('data'):
            chunk = review['chunk']
            source = retained['content'][chunk['start']:chunk['end']]
            issues = [issue for key in ('characters', 'assets')
                      for issue in evidence_issues(review['data'].get(key, []), source, key)]
        for issue in issues:
            name = issue.get('name')
            if name:
                notes.add(name)
    return notes


def apply_batch_reference_choices(connection,project_id,items):
    """Use unambiguous batch choices; require a shot choice when several states apply."""
    notes_by_run = {}
    runs=[]
    for row in connection.execute('SELECT payload FROM project_longform_runs WHERE project_id=? ORDER BY rowid DESC',(project_id,)):
        state=json.loads(row['payload'])
        if state.get('publishedAt') and state['settings'].get('workflow')=='chapter-batches':runs.append(state)
    screenplay=connection.execute('SELECT payload FROM project_screenplays WHERE project_id=?',(project_id,)).fetchone()
    episodes=json.loads(screenplay['payload']).get('episodes',[]) if screenplay else []
    for item in items:
        state=next((run for run in runs if run.get('episodeOffset',0)<item.episodeNumber<=run.get('episodeOffset',0)+run['settings']['episodeCount']),None)
        if not state:continue
        refs=[]
        if item.episodeNumber<=len(episodes):
            scene=next((s for s in episodes[item.episodeNumber-1]['scenes'] if s['index']==item.sceneIndex),None)
            refs=scene.get('sourceRefs',[]) if scene else []
        # A source excerpt is editorial context, never an image binding.
        # Only report deferred evidence on preview, outside the job snapshot.
        if state['runId'] not in notes_by_run:
            notes_by_run[state['runId']] = source_notes(connection, state)
        notes = notes_by_run[state['runId']]
        item.sourceNotes = list(dict.fromkeys(ref.name for ref in item.assetReferences if ref.name in notes))
        choices={};fallback={}
        for row in connection.execute('SELECT decision,payload FROM project_batch_asset_observations WHERE run_id=? AND decision IS NOT NULL',(state['runId'],)):
            choice=json.loads(row['decision'])
            # An explicit new/changed state without an image is a real blocker;
            # an undecided raw-novel observation is not a second approval gate.
            fallback.setdefault(choice['assetId'],set()).add(choice.get('imageId',''))
            sources=json.loads(row['payload'])['sources']
            if any(any(ref==s['chapter'] or ref in s['chapter'] for ref in refs) for s in sources):
                choices.setdefault(choice['assetId'],set()).add(choice.get('imageId',''))
        for reference in item.assetReferences:
            candidates=choices.get(reference.assetId,set()) if refs else fallback.get(reference.assetId,set())
            if '' in candidates:
                item.block_reference(reference, "noState", f"{reference.name} 已登记新资产或新状态，缺少该状态图片")
            elif len(candidates)>1:
                reference.requiresStateSelection=True
            elif len(candidates)==1:
                option=next((i for i in reference.availableImages if i.id==next(iter(candidates))),None)
                if option:
                    reference.imageId=option.id;reference.imageUrl=option.url
                    reference.identityMasterId=option.identityMasterId;reference.identityMasterUrl=option.identityMasterUrl
                else:
                    item.block_reference(reference, "invalidState", f"{reference.name} 已选择的状态图片不在本项目资产中")
