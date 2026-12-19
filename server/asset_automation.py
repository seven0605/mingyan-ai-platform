"""One authorized start: persist cards, compile, prepare manifest, run existing image queue.

The worker never starts itself on startup. One authorized run may repair invalid
card rows twice and resume known image task IDs; it never reposts an ambiguous
image submission or loops on service/authentication failures.
"""
from __future__ import annotations
import hashlib
import re
import json
import threading
from datetime import datetime,timezone
from uuid import uuid4
import httpx
from fastapi import BackgroundTasks,HTTPException
from pydantic import BaseModel, ConfigDict, Field
from server.asset_card_generation import build_asset_card_messages
from server.asset_auto_prompt import compile_auto_prompt
from server.model_reply import retain_chat_response, decode_chat_response, ModelReplyError
from server.asset_reply import parse_asset_drafts


def now():return datetime.now(timezone.utc).isoformat()
def encode(value):return json.dumps(value,ensure_ascii=False)


def initialize_asset_automation(connection):
    connection.execute('''CREATE TABLE IF NOT EXISTS asset_automation_runs (
        project_id TEXT PRIMARY KEY REFERENCES projects(id) ON DELETE CASCADE,
        payload TEXT NOT NULL, updated_at TEXT NOT NULL)''')
    connection.execute('''CREATE TABLE IF NOT EXISTS asset_automation_replies (
        id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        automation_id TEXT NOT NULL, asset_ids TEXT NOT NULL, response TEXT NOT NULL,
        status TEXT NOT NULL, issues TEXT NOT NULL, created_at TEXT NOT NULL)''')


def interrupt_asset_automation(connection):
    for row in connection.execute('SELECT project_id,payload FROM asset_automation_runs').fetchall():
        state=json.loads(row['payload'])
        if state['status'] in ('preparing','generating'):
            state.update(status='interrupted',error='应用曾关闭；点击继续将保留已完成内容，已有图片任务号会复用。',updatedAt=now())
            connection.execute('UPDATE asset_automation_runs SET payload=?,updated_at=? WHERE project_id=?',(encode(state),state['updatedAt'],row['project_id']))


def assert_asset_automation_idle(connection,pid):
    row=connection.execute('SELECT payload FROM asset_automation_runs WHERE project_id=?',(pid,)).fetchone()
    if row and json.loads(row['payload'])['status'] in ('preparing','generating'):
        raise HTTPException(409,'当前正在一键制作资产；进度会自动保存，请暂停后再编辑或手动生产')


class StartAssets(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expectedUpdatedAt: str | None = None
    assetIds: list[str] | None = None
    episodeNumber: int | None = Field(default=None, gt=0, strict=True)


def requested_assets(c, pid, script, lib, request):
    # Only the original, unscoped film workflow can omit the ID list.
    if 'assetIds' not in request.model_fields_set and request.episodeNumber is None:
        return lib.items
    ids = request.assetIds
    if not ids or len(ids) != len(set(ids)) or not request.expectedUpdatedAt:
        raise HTTPException(422, '请选择需要生成的资产并确认清单版本')
    wanted = set(ids)
    items = [item for item in lib.items if item.id in wanted]
    if len(items) != len(wanted):
        raise HTTPException(409, '所选资产已变化，请刷新后重新选择')
    episode = request.episodeNumber
    if episode is not None:
        board = c.execute('SELECT payload FROM project_storyboards WHERE project_id=? AND screenplay_updated_at=? AND episode_number=?',
                          (pid, script['updated_at'], episode)).fetchone()
        groups = json.loads(board['payload']).get('groups', []) if board else []
        bound = {aid for group in groups for aid in (group.get('authoredAssetIds') or [])}
        for item in items:
            if item.id in bound:
                continue
            if not any(int(m[1]) == episode for place in item.appearances if (m := re.search(r'第\s*(\d+)\s*集', place))):
                raise HTTPException(409, f'选中资产不属于第 {episode} 集，请刷新后重新选择')
    return items


def register_asset_automation_routes(app,database_path,connect,*,library_type,card_result_type,
        text_credentials,image_credentials,check_image_batch,transport,standard_signature,aspect_ratio,is_collective,
        process_batch,write_lock,plan_type,plan_item_type):
    guard=threading.Lock();active=set()

    def load(connection,pid):
        row=connection.execute('SELECT payload FROM asset_automation_runs WHERE project_id=?',(pid,)).fetchone()
        return json.loads(row['payload']) if row else None

    def store(connection,state):
        state['updatedAt']=now()
        connection.execute('INSERT INTO asset_automation_runs VALUES(?,?,?) ON CONFLICT(project_id) DO UPDATE SET payload=excluded.payload,updated_at=excluded.updated_at',
                           (state['projectId'],encode(state),state['updatedAt']))

    def read_library(connection,pid):
        row=connection.execute('SELECT * FROM project_assets WHERE project_id=?',(pid,)).fetchone()
        script=connection.execute('SELECT * FROM project_screenplays WHERE project_id=?',(pid,)).fetchone()
        if script is None or script['status']!='approved':raise HTTPException(409,'请先确认整批剧本')
        from server.longform import published_scope_issue
        issue = published_scope_issue(connection, pid, script['plan_updated_at'])
        if issue:raise HTTPException(409, issue)
        if row is None:raise HTTPException(409,'请先从已确认剧本整理资产')
        source=connection.execute('SELECT updated_at FROM project_sources WHERE project_id=?',(pid,)).fetchone()
        plan=connection.execute('SELECT updated_at FROM project_script_plans WHERE project_id=?',(pid,)).fetchone()
        if not source or not plan or source['updated_at']!=script['source_updated_at'] or plan['updated_at']!=script['plan_updated_at']:
            raise HTTPException(409,'原文或剧本策划已更新，当前剧本需确认新版本后再制作资产')
        latest=connection.execute('SELECT MAX(updated_at) FROM project_storyboards WHERE project_id=? AND screenplay_updated_at=?',(pid,script['updated_at'])).fetchone()[0]
        if latest!=row['storyboard_updated_at']:raise HTTPException(409,'分镜已更新，请同步本批资产后再一键制作')
        if row['screenplay_updated_at']!=script['updated_at']:raise HTTPException(409,'剧本已更新，请同步资产后再一键制作')
        return row,library_type.model_validate(json.loads(row['payload'])),script

    def compatible(state,row,library,script):
        if state['screenplayVersion']!=script['updated_at'] or state['standard']!=library.standard.model_dump():
            raise HTTPException(409,'剧本或画风已改变，已完成内容保留；请核对当前版本后再继续')

    def view(connection,state):
        if state is None:return None
        result={k:v for k,v in state.items() if k not in ('retainedDrafts','history')}
        row=connection.execute('SELECT payload FROM project_assets WHERE project_id=?',(state['projectId'],)).fetchone()
        lib=library_type.model_validate(json.loads(row['payload'])) if row else None
        selected=set(state['assetIds'])
        result.update(total=len(selected),prepared=len(state['preparedIds']),existingKept=state['existingKept'],
                      completed=sum(bool(a.referenceImages) for a in lib.items if a.id in selected) if lib else 0)
        jobs=connection.execute('SELECT status FROM asset_generation_jobs WHERE project_id=? AND batch_id=?',(state['projectId'],state.get('batchId',''))).fetchall()
        result['failed']=sum(j['status']=='failed' for j in jobs)
        result['running']=sum(j['status']=='running' for j in jobs)
        result['queued']=sum(j['status'] in ('queued','interrupted') for j in jobs)
        blocked=state.get('blockedPreparation',{})
        result['pendingPreparation']=len(blocked)
        names={a.id:a.name for a in lib.items} if lib else {}
        result['preparationProblems']=[dict(name=names.get(aid,'已移除资产'),reason=reason) for aid,reason in blocked.items()]
        return result

    def set_stopped(pid,error,status='failed'):
        with connect(database_path) as c:
            state=load(c,pid)
            if state:state.update(status=status,error=error);store(c,state)

    def assert_step(c,state):
        current=load(c,state['projectId'])
        if not current or current['id']!=state['id']:raise HTTPException(409,'制作任务已更新，本步停止')
        row,lib,script=read_library(c,state['projectId']);compatible(state,row,lib,script)
        return current,row,lib,script

    def enrich(items,library,script,pid,state):
        settings,key=text_credentials()
        messages=build_asset_card_messages('当前项目',library.standard.visualStandard,library.standard.costumeEra,
            [a.model_dump(mode='json') for a in items],json.loads(script['payload']))
        feedback={a.id:state.get('preparationIssues',{}).get(a.id) for a in items if state.get('preparationIssues',{}).get(a.id)}
        if feedback:
            messages[0]['content']+='\n只修复当前请求的这些资产，不重复其他已完成项。上次问题：'+encode(feedback)
        # No fixed provider/model. All endpoints and IDs come from this Mac's settings.
        url=settings.baseUrl+('/chat/completions' if settings.baseUrl.endswith('/v1') else '/v1/chat/completions')
        try:
            with httpx.Client(transport=transport,timeout=180,follow_redirects=True) as client:
                from server.happywan import meter
                meter(connect, database_path, pid, 'text')
                response=client.post(url,headers={'Authorization':f'Bearer {key}','Content-Type':'application/json'},
                    json={'model':settings.model,'messages':messages,'temperature':.15,'max_tokens':8000})
        except httpx.RequestError as error:
            raise HTTPException(502,'资产文字服务连接失败；已完成资料保留，未自动重复提交') from error
        retained=retain_chat_response(response.text,key);reply_id=str(uuid4())
        with connect(database_path) as c:
            c.execute('INSERT INTO asset_automation_replies VALUES(?,?,?,?,?,?,?,?)',
                (reply_id,pid,state['id'],encode([a.id for a in items]),encode(retained),'received','{}',now()))
        if not response.is_success:
            raise HTTPException(502,f'资产文字服务返回HTTP {response.status_code}；请检查接口、鉴权或额度，已完成资料保留')
        try:
            data=decode_chat_response(retained,list_key='assets')
            drafts,issues=parse_asset_drafts(data,items,card_result_type)
        except ModelReplyError as error:
            if error.code in ('refusal','envelope','empty'):
                # A refusal / wrong endpoint / empty response is not a field to
                # keep asking the model to fill. Stop without a request loop.
                raise HTTPException(502,str(error)+'；回复已保留，未自动重试') from error
            drafts=[];issues={a.id:str(error) for a in items}
        with connect(database_path) as c:
            c.execute('UPDATE asset_automation_replies SET status=?,issues=? WHERE id=?',
                ('complete' if not issues else 'partial' if drafts else 'invalid',encode(issues),reply_id))
        return drafts,issues

    def wants_pause(pid):
        with connect(database_path) as c:
            state=load(c,pid)
            if not state:return True
            if state.get('pauseRequested'):return True
            row,lib,script=read_library(c,pid);compatible(state,row,lib,script)
            return False

    def work(pid):
        with guard:
            if pid in active:return
            active.add(pid)
        try:
            # Do this before spending text quota on a new batch. Polling an
            # existing task must remain possible without the model catalogue.
            with connect(database_path) as c:
                initial=load(c,pid)
            if initial and not initial.get('batchId'):
                check_image_batch()
            while True:
                with write_lock,connect(database_path) as c:
                    c.execute('BEGIN IMMEDIATE')
                    state=load(c,pid);state,row,lib,script=assert_step(c,state)
                    if state.get('pauseRequested'):
                        state.update(status='paused',error='当前请求已保存；剩余项已暂停。');store(c,state);return
                    remaining=[a for a in lib.items if a.id in state['assetIds'] and a.id not in state['preparedIds']
                               and a.id not in state.get('blockedPreparation',{}) and not a.referenceImages]
                    if not remaining:break
                    attempts=state.setdefault('preparationAttempts',{})
                    retry=[a for a in remaining if attempts.get(a.id,0)>0]
                    group=(retry or remaining)[:state.get('textBatchSize',8) if retry else 8]
                    needs=[a for a in group if not all((a.description.strip(),a.visualAnchor.strip(),a.continuityNotes.strip()))]
                    for item in needs:attempts[item.id]=attempts.get(item.id,0)+1
                    state.update(progressMessage=f'正在补齐{len(group)}项资产资料；异常项会自动缩小批次处理。',
                                 activeAssetNames=[a.name for a in group],requestStartedAt=now())
                    store(c,state)
                drafts,issues=enrich(needs,lib,script,pid,state) if needs else ([],{})
                by_id={d.id:d for d in drafts}
                prepared=[]
                for original in group:
                    item=original.model_copy(deep=True);draft=by_id.get(item.id)
                    if original in needs and draft is None:continue
                    if draft:
                        for field in ('description','visualAnchor','continuityNotes'):
                            if not getattr(item,field).strip():setattr(item,field,getattr(draft,field))
                    # Existing manually ready prompts stay exact when the standard matches.
                    signature=standard_signature(lib.standard)
                    if not item.referencePrompt.strip() or item.promptStandardSignature!=signature:
                        item.referencePrompt=compile_auto_prompt(item,lib.standard,is_collective(item.kind,item.name,item.visualAnchor),aspect_ratio(lib.standard.visualStandard,item.kind,item.name,item.visualAnchor))
                        item.promptStandardSignature=signature
                    item.status='confirmed';item.confirmationSource='automation';prepared.append(item)
                with write_lock,connect(database_path) as c:
                    c.execute('BEGIN IMMEDIATE');current,current_row,current_lib,_=assert_step(c,state)
                    if current_row['updated_at']!=row['updated_at']:
                        current['retainedDrafts']=[d.model_dump() for d in drafts];store(c,current)
                        # Commit the paid reply before stopping; never overwrite concurrent edits.
                        c.commit();raise HTTPException(409,'资产在本步期间已被修改，本组模型回复已保留，未覆盖改动')
                    replacements={a.id:a for a in prepared}
                    current_lib.items=[replacements.get(a.id,a) for a in current_lib.items]
                    stamp=now();c.execute('UPDATE project_assets SET payload=?,updated_at=? WHERE project_id=?',(current_lib.model_dump_json(),stamp,pid))
                    current['preparedIds']=list(dict.fromkeys([*current['preparedIds'],*[a.id for a in prepared]]))
                    current.setdefault('preparationIssues',{}).update(issues)
                    for item in prepared:
                        current['preparationIssues'].pop(item.id,None)
                        current.setdefault('blockedPreparation',{}).pop(item.id,None)
                    for aid,reason in issues.items():
                        if current.get('preparationAttempts',{}).get(aid,0)>=3:
                            current.setdefault('blockedPreparation',{})[aid]=reason
                    if needs and not drafts and issues and len(needs)>1:
                        current['textBatchSize']=max(1,len(needs)//2)
                    elif not issues:
                        current['textBatchSize']=8
                    current.update(progressMessage='资料已保存，正在自动继续剩余项。',activeAssetNames=[],requestStartedAt=None)
                    if issues:current['progressMessage']='正在自动修复资料格式；合格资产已保存，不会重新生成。'
                    store(c,current)
            with write_lock,connect(database_path) as c:
                c.execute('BEGIN IMMEDIATE');state=load(c,pid);state,row,lib,script=assert_step(c,state)
                if state.get('pauseRequested'):state.update(status='paused',error='进度已保存');store(c,state);return
                selected=[a for a in lib.items if a.id in state['assetIds'] and a.id in state['preparedIds'] and not a.referenceImages]
                if not selected and not state.get('batchId'):
                    blocked=len(state.get('blockedPreparation',{}))
                    state.update(status='failed' if blocked else 'completed',error=f'{blocked}项资料在自动补试后仍不完整，请查看具体问题。' if blocked else '')
                    store(c,state);return
                if selected:
                    collision=c.execute("SELECT id FROM asset_generation_jobs WHERE project_id=? AND batch_id!=? AND status IN ('queued','running','interrupted') LIMIT 1",(pid,state.get('batchId',''))).fetchone()
                    if collision:raise HTTPException(409,'当前项目已有另一批图片任务，已补齐资料保留；先完成该队列后再点一键继续，避免重复扣费')
                    settings,_=image_credentials();batch_id=state.get('batchId') or str(uuid4());stamp=now()
                    samples=[i.cost for a in lib.items for i in a.referenceImages if i.cost is not None]
                    unit=round(sum(samples)/len(samples),4) if samples else None
                    plan=plan_type(items=[plan_item_type(assetId=a.id,assetKind=a.kind,name=a.name,prompt=a.referencePrompt,
                        aspectRatio=aspect_ratio(lib.standard.visualStandard,a.kind,a.name,a.visualAnchor),existingVersionCount=len(a.referenceImages)) for a in selected],
                        estimatedUnitCost=unit,estimatedTotalCost=round(unit*len(selected),4) if unit is not None else None,
                        costSampleCount=len(samples),assetLibraryUpdatedAt=row['updated_at'],confirmedAt=stamp)
                    c.execute('INSERT INTO asset_batch_plans VALUES(?,?,?) ON CONFLICT(project_id) DO UPDATE SET payload=excluded.payload,updated_at=excluded.updated_at',(pid,plan.model_dump_json(),stamp))
                    for item in plan.items:
                        if c.execute('SELECT 1 FROM asset_generation_jobs WHERE project_id=? AND batch_id=? AND asset_id=?',
                                     (pid,batch_id,item.assetId)).fetchone():continue
                        c.execute('''INSERT INTO asset_generation_jobs (id,project_id,batch_id,asset_id,asset_kind,title,prompt,aspect_ratio,model,status,created_at,updated_at)
                          VALUES(?,?,?,?,?,?,?,?,?,'queued',?,?)''',(str(uuid4()),pid,batch_id,item.assetId,item.assetKind,item.name+'参考图',item.prompt,item.aspectRatio,settings.model,stamp,stamp))
                    state['batchId']=batch_id
                state.update(status='generating',error='',progressMessage='资料已整理，正在批量生成已就绪资产的图片。');store(c,state)
            with connect(database_path) as c:
                _,lib,_=read_library(c,pid);by_id={a.id:a for a in lib.items}
                jobs=c.execute("SELECT asset_id,prompt FROM asset_generation_jobs WHERE project_id=? AND batch_id=? AND status!='completed'",(pid,state['batchId'])).fetchall()
                if any(j['asset_id'] not in by_id or by_id[j['asset_id']].referencePrompt!=j['prompt'] for j in jobs):
                    raise HTTPException(409,'待生成资产的文字已改变，原任务快照和完成图片保留；请先核对版本，未重复扣费')
            for recovery_round in range(3):
                process_batch(state['batchId'],lambda:wants_pause(pid))
                if recovery_round==2 or wants_pause(pid):break
                with connect(database_path) as c:
                    recoverable=c.execute("SELECT id FROM asset_generation_jobs WHERE project_id=? AND batch_id=? AND status='interrupted' AND provider_task_id!=''",
                        (pid,state['batchId'])).fetchall()
                    if not recoverable:break
                    c.executemany("UPDATE asset_generation_jobs SET status='queued',error='',updated_at=? WHERE id=? AND status='interrupted'",
                        [(now(),job['id']) for job in recoverable])
                    current=load(c,pid);current['progressMessage']='正在继续查询已有图片任务，不会重复提交生图。';store(c,current)
            with connect(database_path) as c:
                state=load(c,pid);progress=view(c,state)
                if state.get('pauseRequested'):state.update(status='paused',error='当前图片请求已结束，剩余队列已暂停。')
                elif progress['completed']==progress['total']:state.update(status='completed',error='',progressMessage='本批资产已完成。')
                elif state.get('blockedPreparation'):
                    count=len(state['blockedPreparation']);state.update(status='failed',error=f'其余就绪资产已继续制作；{count}项资料自动补试后仍未通过，请查看具体问题。')
                else:
                    unknown=c.execute("SELECT COUNT(*) FROM asset_generation_jobs WHERE project_id=? AND batch_id=? AND status='interrupted' AND provider_task_id=''",(pid,state['batchId'])).fetchone()[0]
                    message=(f'{unknown}项图片提交结果未知，未自动重发以免重复扣费；请在任务中心核对服务商记录。' if unknown else
                             '部分图片在自动恢复后仍未完成；已有图片和任务号保留，请查看任务中心。')
                    state.update(status='interrupted' if progress['queued'] else 'failed',error=message)
                store(c,state)
        except HTTPException as error:set_stopped(pid,str(error.detail))
        except Exception:set_stopped(pid,'一键制作中断；已保存的资料、图片与任务号保留，请点击继续。')
        finally:
            with guard:active.discard(pid)

    @app.get('/api/projects/{pid}/assets/automation')
    def status(pid:str):
        with connect(database_path) as c:
            if not c.execute('SELECT id FROM projects WHERE id=?',(pid,)).fetchone():raise HTTPException(404,'项目不存在')
            return view(c,load(c,pid))

    @app.post('/api/projects/{pid}/assets/automation')
    def start(pid:str,request:StartAssets,background_tasks:BackgroundTasks):
        with write_lock,connect(database_path) as c:
            c.execute('BEGIN IMMEDIATE');row,lib,script=read_library(c,pid);state=load(c,pid)
            if request.expectedUpdatedAt and request.expectedUpdatedAt!=row['updated_at']:raise HTTPException(409,'资产已在其他页面更新，请刷新后再一键制作')
            scope = requested_assets(c, pid, script, lib, request)
            targets = [a for a in scope if not a.referenceImages]
            target_ids = {a.id for a in targets}
            with guard:running=pid in active
            if running or (state and state['status'] in ('preparing','generating')):
                if request.assetIds and target_ids != set(state['assetIds']):
                    raise HTTPException(409, '另一批资产正在制作，本次选择未提交')
                return view(c,state)
            if not targets:
                if request.assetIds is None and state:return view(c,state)
                return dict(status='completed',total=0,prepared=0,completed=0,existingKept=len(scope),failed=0,running=0,queued=0,error='',assetIds=[],preparedIds=[],projectId=pid)
            # A paused full-library run must never enlarge an explicit selection.
            if state and state['status'] != 'completed':
                prior = set(state['assetIds'])
                remaining = {a.id for a in lib.items if a.id in prior and not a.referenceImages}
                if remaining != target_ids:
                    state = None
            resume_batch = state.get('batchId') if state and state['status'] != 'completed' else None
            if c.execute("""SELECT 1 FROM asset_generation_jobs WHERE project_id=? AND batch_id!=?
                          AND status IN ('queued','running','interrupted') LIMIT 1""", (pid,resume_batch or '')).fetchone():
                raise HTTPException(409,'上一批图片仍有待处理任务，请先继续原任务或到任务中心核对。本次选择未提交。')
            missing=[]
            if any(not all((a.description.strip(),a.visualAnchor.strip(),a.continuityNotes.strip())) for a in targets):
                try:text_credentials()
                except HTTPException:missing.append('文本模型接口、模型ID及密钥')
            try:image_credentials()
            except HTTPException:missing.append('图像模型接口、模型ID及密钥')
            if missing:raise HTTPException(409,'一键制作需要先配置：'+'；'.join(missing)+'。配置一次后即可整批执行，不必逐项确认。')
            if state and state['status']!='completed':
                compatible(state,row,lib,script)
                state.update(status='generating' if state.get('batchId') else 'preparing',error='',pauseRequested=False)
                # A new explicit click grants a fresh bounded recovery budget.
                state.update(preparationAttempts={},blockedPreparation={},preparationIssues={},progressMessage='正在继续尚未完成的资产。')
                if not state.get('batchId'):
                    ready={a.id for a in targets if all((a.description.strip(),a.visualAnchor.strip(),a.continuityNotes.strip(),a.referencePrompt.strip())) and a.promptStandardSignature==standard_signature(lib.standard)}
                    state['preparedIds']=[aid for aid in state['preparedIds'] if aid in ready]
                if state.get('batchId'):
                    current_by_id={a.id:a for a in lib.items}
                    pending=c.execute("SELECT asset_id,prompt FROM asset_generation_jobs WHERE project_id=? AND batch_id=? AND status!='completed'",(pid,state['batchId'])).fetchall()
                    if any(j['asset_id'] not in target_ids or j['prompt']!=current_by_id[j['asset_id']].referencePrompt for j in pending):
                        raise HTTPException(409,'待生成资产文字已改变，原任务快照和任务号保留，请核对版本后继续')
                    # Failed jobs get ONE user-authorized new attempt; interrupted
                    # jobs retain provider IDs and resume polling instead of submitting.
                    c.execute("UPDATE asset_generation_jobs SET status='queued',provider_task_id='',result_url='',cost=NULL,error='',attempt_count=attempt_count+1,updated_at=? WHERE project_id=? AND batch_id=? AND status='failed'",(now(),pid,state['batchId']))
                    c.execute("UPDATE asset_generation_jobs SET status='queued',error='',updated_at=? WHERE project_id=? AND batch_id=? AND status='interrupted' AND provider_task_id!=''",(now(),pid,state['batchId']))
            else:
                state=dict(id=str(uuid4()),projectId=pid,status='preparing',assetIds=[a.id for a in targets],preparedIds=[],
                    standard=lib.standard.model_dump(),screenplayVersion=script['updated_at'],existingKept=len(scope)-len(targets),error='',pauseRequested=False,createdAt=now())
            store(c,state);result=view(c,state)
        background_tasks.add_task(work,pid)
        return result

    @app.post('/api/projects/{pid}/assets/automation/pause')
    def pause(pid:str):
        with connect(database_path) as c:
            state=load(c,pid)
            if not state:raise HTTPException(404,'当前项目没有一键制作任务')
            state['pauseRequested']=True;store(c,state);return view(c,state)

    return start, status
