"""Explicit, idempotent correction of wrong initial character cards.

Uses the normal durable image queue; no inherited face from a rejected card.
This entry point never changes an established identity master.
"""
import json
from uuid import UUID, uuid4

from fastapi import BackgroundTasks, HTTPException
from pydantic import BaseModel, Field
from server.asset_auto_prompt import compile_auto_prompt
from server.asset_automation import assert_asset_automation_idle


class RecastRequest(BaseModel):
    requestId: UUID
    expectedUpdatedAt: str
    sourceImages: dict[str, str] = Field(min_length=1, max_length=20)
    repairLayout: bool = False
    reason: str = Field(min_length=1, max_length=1000)


def initialize_asset_recast(connection):
    connection.execute('''CREATE TABLE IF NOT EXISTS asset_recast_jobs (
        job_id TEXT PRIMARY KEY REFERENCES asset_generation_jobs(id) ON DELETE CASCADE,
        source_image_id TEXT NOT NULL, reason TEXT NOT NULL, created_at TEXT NOT NULL)''')


def register_asset_recast(app,database_path,connect,*,library_type,credentials,signature,
                         aspect_ratio,is_collective,process_batch,row_to_task,now,write_lock,require_scope):
    @app.post('/api/projects/{pid}/assets/recast',response_model=list)
    def recast(pid: str, request: RecastRequest, background: BackgroundTasks):
        require_scope(pid);batch=str(request.requestId)
        with write_lock,connect(database_path) as c:
            c.execute('BEGIN IMMEDIATE')
            # A request token cannot be reused for another project or selection.
            previous=c.execute('SELECT * FROM asset_generation_jobs WHERE batch_id=?',(batch,)).fetchall()
            if previous:
                if any(j['project_id']!=pid for j in previous) or {j['asset_id'] for j in previous}!=set(request.sourceImages):
                    raise HTTPException(409,'重绘请求已用于其他项目或资产')
                for job in previous:
                    marker=c.execute('SELECT * FROM asset_recast_jobs WHERE job_id=?',(job['id'],)).fetchone()
                    if job['title'].endswith('按模板重绘')!=request.repairLayout or not marker or marker['source_image_id']!=request.sourceImages[job['asset_id']] or marker['reason']!=request.reason:
                        raise HTTPException(409,'重绘请求内容已改变，请核对原任务')
                # A repeated request may only poll an already accepted task.
                known=[j for j in previous if j['status']=='interrupted' and j['provider_task_id']]
                for job in known:c.execute("UPDATE asset_generation_jobs SET status='queued',error='',updated_at=? WHERE id=?",(now(),job['id']))
                if known:background.add_task(process_batch,batch)
                return [row_to_task(j).model_dump() for j in previous]
            assert_asset_automation_idle(c,pid)
            row=c.execute('SELECT * FROM project_assets WHERE project_id=?',(pid,)).fetchone()
            script=c.execute('SELECT * FROM project_screenplays WHERE project_id=?',(pid,)).fetchone()
            if not row or not script or script['status']!='approved' or row['screenplay_updated_at']!=script['updated_at']:
                raise HTTPException(409,'请先采用当前剧本并同步资产')
            source=c.execute('SELECT updated_at FROM project_sources WHERE project_id=?',(pid,)).fetchone()
            plan=c.execute('SELECT updated_at FROM project_script_plans WHERE project_id=?',(pid,)).fetchone()
            if not source or not plan or source['updated_at']!=script['source_updated_at'] or plan['updated_at']!=script['plan_updated_at']:
                raise HTTPException(409,'原文或策划已改变，请先核对当前剧本版本')
            if row['updated_at']!=request.expectedUpdatedAt:raise HTTPException(409,'资产已更新，请刷新后核对重绘项')
            lib=library_type.model_validate(json.loads(row['payload']));by_id={a.id:a for a in lib.items}
            targets=[]
            for aid,image in request.sourceImages.items():
                asset=by_id.get(aid)
                if not asset or (not request.repairLayout and (asset.kind!='character' or is_collective(asset.kind,asset.name,asset.visualAnchor))):raise HTTPException(409,'只能纠正当前项目的单人角色卡')
                if asset.identityMasters or asset.identityMasterId:raise HTTPException(409,'该角色已有身份母版，初始卡纠正不能替换已建立的身份')
                if image!=asset.primaryReferenceImageId or image not in {i.id for i in asset.referenceImages}:raise HTTPException(409,'原主图已改变，请重新核对')
                if not all((asset.description.strip(),asset.visualAnchor.strip(),asset.continuityNotes.strip())) or (not request.repairLayout and (not asset.referencePrompt.strip() or asset.promptStandardSignature!=signature(lib.standard))):raise HTTPException(409,'请先保存已修正的角色资料和提示词')
                if c.execute("SELECT 1 FROM asset_generation_jobs WHERE project_id=? AND asset_id=? AND status IN ('queued','running','interrupted')",(pid,aid)).fetchone():raise HTTPException(409,'该角色已有未完成图片任务，请勿重复提交')
                targets.append(asset)
            settings,_=credentials();stamp=now();jobs=[]
            for asset in targets:
                job=str(uuid4())
                ratio=aspect_ratio(lib.standard.visualStandard,asset.kind,asset.name,asset.visualAnchor)
                prompt=compile_auto_prompt(asset,lib.standard,
                    is_collective(asset.kind,asset.name,asset.visualAnchor),ratio) if request.repairLayout else asset.referencePrompt
                c.execute('''INSERT INTO asset_generation_jobs (id,project_id,batch_id,asset_id,asset_kind,title,prompt,aspect_ratio,model,status,created_at,updated_at)
                    VALUES(?,?,?,?,?,?,?,?,?,'queued',?,?)''',(job,pid,batch,asset.id,asset.kind,asset.name+('按模板重绘' if request.repairLayout else '初始卡纠正'),prompt,ratio,settings.model,stamp,stamp))
                c.execute('INSERT INTO asset_recast_jobs VALUES(?,?,?,?)',(job,request.sourceImages[asset.id],request.reason,stamp))
                jobs.append(row_to_task(c.execute('SELECT * FROM asset_generation_jobs WHERE id=?',(job,)).fetchone()).model_dump())
        background.add_task(process_batch,batch)
        return jobs
