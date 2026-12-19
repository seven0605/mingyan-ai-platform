"""Local, project-scoped MP4 assembly. Never contacts a model or remote URL."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
from pathlib import Path
from uuid import UUID, uuid4

import imageio_ffmpeg
from fastapi import BackgroundTasks, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel
from server.video_continuation import reused_jobs
from server import film_cut, project_media


class ExportRequest(BaseModel):
    batchId: str


def initialize_local_exports(connection):
    connection.execute("""CREATE TABLE IF NOT EXISTS film_cut_sources (
        project_id TEXT NOT NULL, batch_id TEXT PRIMARY KEY, clips TEXT NOT NULL, created_at TEXT NOT NULL,
        FOREIGN KEY(project_id) REFERENCES projects(id) ON DELETE CASCADE)""")
    connection.execute('''CREATE TABLE IF NOT EXISTS local_video_exports (
        id TEXT PRIMARY KEY, project_id TEXT NOT NULL, batch_id TEXT NOT NULL,
        fingerprint TEXT NOT NULL, status TEXT NOT NULL, payload TEXT NOT NULL,
        created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
        FOREIGN KEY(project_id) REFERENCES projects(id) ON DELETE CASCADE)''')
    connection.execute('''CREATE TABLE IF NOT EXISTS video_auto_exports (
        batch_id TEXT PRIMARY KEY, project_id TEXT NOT NULL,
        requested_at TEXT NOT NULL, error TEXT NOT NULL DEFAULT '',
        FOREIGN KEY(project_id) REFERENCES projects(id) ON DELETE CASCADE)''')


def request_auto_export(connection, project_id, batch_id, stamp):
    """Only a newly submitted batch may opt in; never enroll historical jobs."""
    connection.execute('INSERT INTO video_auto_exports(batch_id,project_id,requested_at) VALUES(?,?,?)',
                       (batch_id,project_id,stamp()))


def clip_groups(value):
    """A provider clip may contain consecutive groups from the same episode."""
    parts=value.split('+')
    matches=[re.fullmatch(r'e([1-9]\d*)-g([1-9]\d*)',part) for part in parts]
    if not all(matches):
        return []
    groups=[tuple(map(int,match.groups())) for match in matches]
    if any(ep!=groups[0][0] or group!=groups[0][1]+index for index,(ep,group) in enumerate(groups)):
        return []
    return groups


def interrupt_local_exports(connection, stamp):
    for row in connection.execute("SELECT * FROM local_video_exports WHERE status IN ('queued','running')").fetchall():
        payload=json.loads(row['payload'])
        payload.update(stage='本地服务已重启，可重试导出', error='上次导出中断；原视频与已有成片保留。')
        connection.execute("UPDATE local_video_exports SET status='interrupted',payload=?,updated_at=? WHERE id=?",
                           (json.dumps(payload,ensure_ascii=False),stamp(),row['id']))


def file_hash(path):
    digest=hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda:stream.read(1024*1024),b''):
            digest.update(chunk)
    return digest.hexdigest()


def inspect_clip(path):
    reader=imageio_ffmpeg.read_frames(str(path),input_params=["-protocol_whitelist","file,pipe"])
    try:
        meta=next(reader)
        if not meta.get('duration') or min(meta['size'])<2:
            raise ValueError('无法读取视频尺寸或时长')
        return meta
    finally:
        reader.close()


def run_ffmpeg(args, timeout=300):
    # A list argument and local filenames only: no shell, input URL or user command.
    result=subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(),'-hide_banner','-nostdin','-y','-protocol_whitelist','file,pipe',*args],
                          stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,timeout=timeout)
    if result.returncode:
        raise RuntimeError('本地视频处理失败，请检查片段是否损坏或磁盘空间不足。')


def render_clips(paths, work, progress, size=None):
    """Normalize streams before concat; pad only absent/short audio, never stretch speech."""
    metadata=[]
    for index,path in enumerate(paths):
        try:metadata.append(inspect_clip(path))
        except Exception as error:raise RuntimeError(f'第{index+1}条本地视频无法读取，请先检查该片段能否播放。') from error
    width,height=size or metadata[0]['size'];width-=width%2;height-=height%2
    durations=[]
    ffmpeg=imageio_ffmpeg.get_ffmpeg_exe()
    for index,(path,meta) in enumerate(zip(paths,metadata)):
        progress(index,index,'正在统一第 '+str(index+1)+'/'+str(len(paths))+' 条片段')
        audio=subprocess.run([ffmpeg,'-hide_banner','-nostdin','-v','error','-protocol_whitelist','file,pipe','-i',str(path),
                              '-map','0:a:0','-t','0','-f','null','-'],
                             stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,timeout=30).returncode==0
        inputs=['-i',str(path)]
        if not audio:inputs+=['-f','lavfi','-i','anullsrc=r=48000:cl=stereo']
        target=work/f'{index}.mkv'
        run_ffmpeg([*inputs,'-map','0:v:0','-map','0:a:0' if audio else '1:a:0',
                    '-vf',f'scale={width}:{height}:force_original_aspect_ratio=decrease,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=24',
                    '-af','aresample=48000,apad','-ac','2','-ar','48000',
                    '-c:v','libx264','-preset','fast','-crf','18','-pix_fmt','yuv420p',
                    '-c:a','pcm_s16le','-shortest','-t',str(meta['duration']),str(target)],
                   timeout=max(120,meta['duration']*30))
        durations.append(inspect_clip(target)['duration'])
    progress(len(paths),len(paths),'正在按镜头顺序拼接')
    manifest=work/'concat.txt'
    manifest.write_text(''.join(f"file '{index}.mkv'\n" for index in range(len(paths))),encoding='utf-8')
    output=work/'assembled.mp4'
    run_ffmpeg(['-f','concat','-safe','1','-i',str(manifest),'-c:v','copy','-c:a','aac','-b:a','192k','-movflags','+faststart',str(output)],
               timeout=max(120,sum(durations)*5))
    progress(len(paths),len(paths)+1,'正在校验音视频')
    result=inspect_clip(output)
    if abs(result['duration']-sum(durations))>max(.3,len(paths)*.08):
        raise RuntimeError('拼接后时长与输入片段不一致，未发布成片。')
    run_ffmpeg(['-v','error','-xerror','-i',str(output),'-map','0:v:0','-map','0:a:0','-f','null','-'],
               timeout=max(120,result['duration']*10))
    return output,dict(durationSeconds=result['duration'],width=width,height=height,fps=24)


def render_episodes(paths, work, payload, destination_for, progress):
    """Normalize once per episode. A checkpoint is usable only with the original clips."""
    groups = {}
    for clip, path in zip(payload["clips"], paths):
        episode = clip_groups(clip["planItemId"])[0][0]
        groups.setdefault(episode, []).append(path)
    if len(groups) == 1:
        return render_clips(paths, work, progress)
    size = inspect_clip(paths[0])["size"]
    saved = {item["episodeNumber"]: item for item in payload.get("episodes", [])}
    episodes = payload["episodes"] = []
    offset = 0
    lines = []
    for index, (number, inputs) in enumerate(groups.items()):
        item = saved.get(number)
        if item:
            path = destination_for(item["fileId"])
            if not path.is_file() or file_hash(path) != item["sha256"]:
                item = None
        if not item:
            with tempfile.TemporaryDirectory(dir=work) as folder:
                def report(done, step, stage):
                    progress(offset+done, offset+done, f"第 {number} 集 · {stage}")
                result, info = render_clips(inputs, Path(folder), report, size)
                identifier = str(uuid4())
                path = destination_for(identifier)
                result.replace(path)
                item = dict(episodeNumber=number, fileId=identifier, clipCount=len(inputs),
                            sha256=file_hash(path), **info)
        episodes.append(item)
        offset += len(inputs)
        progress(offset, offset, f"已完成 {index+1}/{len(groups)} 集")
        os.link(path, work/f"{index}.mp4")
        lines.append(f"file '{index}.mp4'\nduration {item['durationSeconds']}\n")
    progress(offset, offset, "正在合并分集")
    manifest = work/"episodes.txt"
    manifest.write_text("".join(lines), encoding="utf-8")
    output = work/"assembled.mp4"
    expected = sum(item["durationSeconds"] for item in episodes)
    run_ffmpeg(["-f","concat","-safe","1","-i",str(manifest),"-c","copy",
                "-movflags","+faststart",str(output)], timeout=max(120, expected*5))
    progress(offset, offset+1, "正在校验整批音视频")
    info = inspect_clip(output)
    if abs(info["duration"]-expected) > max(.3, len(episodes)*.02):
        raise RuntimeError("整批时长不符，未发布成片。")
    run_ffmpeg(["-v","error","-xerror","-i",str(output),"-map","0:v:0","-map","0:a:0",
                "-f","null","-"], timeout=max(120, expected*10))
    return output, dict(durationSeconds=info["duration"], width=info["size"][0], height=info["size"][1], fps=24)


def register_local_exports(app,database_path,data_dir,connect,stamp):
    render_lock=threading.Lock()
    automatic_lock=threading.Lock()

    def require_project(connection,project_id):
        try:UUID(project_id)
        except ValueError:raise HTTPException(404,'项目不存在')
        if not connection.execute('SELECT 1 FROM projects WHERE id=?',(project_id,)).fetchone():
            raise HTTPException(404,'项目不存在')

    def media_path(project_id,kind,identifier):
        try:UUID(project_id);UUID(identifier)
        except ValueError:raise HTTPException(404,'本地素材不存在')
        return Path(data_dir)/'generated'/project_id/kind/(identifier+'.mp4')

    def present(path):
        return bool(project_media.size(path, path.parent.parent))

    def valid_result(path, result):
        expected = (result or {}).get("sha256")
        return present(path) and (not expected or project_media.matches(path, expected=expected, cached=True))

    def output_path(project_id, identifier):
        path = media_path(project_id, 'exports', identifier)
        if not project_media.safe_folder(path.parent, creating=True) or path.is_symlink():
            raise HTTPException(409, '素材路径无效')
        return path

    def batch_info(connection,project_id,batch_id,with_hash=False):
        rows=connection.execute('SELECT * FROM video_generation_jobs WHERE project_id=? AND batch_id=?',(project_id,batch_id)).fetchall()
        if not rows and not connection.execute(
                'SELECT 1 FROM film_cut_sources WHERE project_id=? AND batch_id=?',(project_id,batch_id)).fetchone():
            raise HTTPException(404,'本项目视频批次不存在')
        own_count=len(rows)
        reasons=[];ordered=[];clips=[];seen=set()
        reused=[]
        try:
            reused,_=reused_jobs(connection,project_id,batch_id,data_dir,check_hash=with_hash)
            reused += film_cut.load(connection,data_dir,project_id,batch_id,with_hash)
            rows=[*reused,*rows]
        except (HTTPException,OSError) as error:
            reasons.append(str(error.detail) if isinstance(error,HTTPException) else '沿用素材无法读取')
        for row in rows:
            groups=clip_groups(row['plan_item_id'])
            if not groups or any(group in seen for group in groups):
                reasons.append('批次镜头编号异常或重复');continue
            seen.update(groups);ordered.append((groups[0],row))
        ordered.sort(key=lambda item:item[0])
        completed=sum(row['status']=='completed' for row in rows)
        if completed!=len(rows):reasons.append(f'本批尚有 {len(rows)-completed} 条视频未完成')
        if connection.execute('SELECT 1 FROM video_batch_holds WHERE project_id=? AND batch_id=?',(project_id,batch_id)).fetchone():
            reasons.append('本批因质量问题暂停，暂不作为成片导出')
        for _,row in ordered:
            path=media_path(project_id,'videos',row['id'])
            if row['status']=='completed' and not present(path):reasons.append(row['plan_item_id']+' 的本地视频缺失')
            clips.append(dict(id=row['id'],planItemId=row['plan_item_id'],title=row['title'],
                              sha256=None))
        if with_hash and not reasons:
            for clip in clips:
                try:clip['sha256']=file_hash(media_path(project_id,'videos',clip['id']))
                except OSError as error:raise HTTPException(409,'本地视频无法读取，请刷新后重试') from error
        automatic=connection.execute('SELECT error FROM video_auto_exports WHERE project_id=? AND batch_id=?',
                                     (project_id,batch_id)).fetchone()
        pending=bool(automatic is not None and not automatic['error']
                     and all(row['status'] in ('queued','running','completed') for row in rows)
                     and not connection.execute('SELECT 1 FROM video_batch_holds WHERE project_id=? AND batch_id=?',
                                                (project_id,batch_id)).fetchone()
                     and not connection.execute('SELECT 1 FROM local_video_exports WHERE project_id=? AND batch_id=?',
                                                (project_id,batch_id)).fetchone())
        return dict(batchId=batch_id,createdAt=min((row['created_at'] for row in rows),default=''),
                    clipCount=len(rows),completedCount=completed,ready=not reasons,
                    reusedClipCount=len(reused),newClipCount=own_count,
                    reasons=list(dict.fromkeys(reasons)),clips=clips,
                    autoExportRequested=automatic is not None,autoExportPending=pending,
                    autoExportError=automatic['error'] if automatic else '')

    def public(row):
        payload=json.loads(row['payload'])
        available = row['status']=='completed' and present(media_path(row['project_id'],'exports',row['id']))
        return dict(id=row['id'],projectId=row['project_id'],batchId=row['batch_id'],status=row['status'],
                    createdAt=row['created_at'],updatedAt=row['updated_at'],
                    stage=payload['stage'],completedClips=payload.get('completedClips',0),clipCount=len(payload['clips']),
                    completedSteps=payload.get('completedSteps',0),stepCount=len(payload['clips'])+2,
                    error=payload.get('error',''),result=payload.get('result'),retryOf=payload.get('retryOf'),
                    episodes=[dict(episodeNumber=item["episodeNumber"], clipCount=item["clipCount"],
                              durationSeconds=item["durationSeconds"],
                              downloadUrl=f"/api/projects/{row['project_id']}/exports/{row['id']}/episodes/{item['episodeNumber']}/content")
                              for item in payload.get("episodes", []) if row["status"]=="completed"
                              and present(media_path(row["project_id"],"exports",item["fileId"]))],
                    downloadUrl=f"/api/projects/{row['project_id']}/exports/{row['id']}/content" if available else None)

    def run(export_id,project_id):
        with render_lock:
            with connect(database_path) as connection:
                row=connection.execute('SELECT * FROM local_video_exports WHERE id=? AND project_id=?',(export_id,project_id)).fetchone()
                if not row or row['status']!='queued':return
                payload=json.loads(row['payload'])
            def update(status,stage,completed=0,**extra):
                payload.update(stage=stage,completedClips=completed,**extra)
                with connect(database_path) as connection:
                    connection.execute('UPDATE local_video_exports SET status=?,payload=?,updated_at=? WHERE id=? AND project_id=?',
                                       (status,json.dumps(payload,ensure_ascii=False),stamp(),export_id,project_id))
            work=None
            try:
                update('running','正在核对本地片段')
                paths=[media_path(project_id,'videos',clip['id']) for clip in payload['clips']]
                def unchanged():
                    if any(not present(path) or file_hash(path)!=clip['sha256'] for path,clip in zip(paths,payload['clips'])):
                        raise RuntimeError('输入视频已变化或缺失，请刷新批次后重新导出。')
                unchanged()
                with connect(database_path) as connection:
                    info=batch_info(connection,project_id,row['batch_id'],with_hash=True)
                    if not info['ready']:raise RuntimeError('；'.join(info['reasons']))
                    if info["clips"] != payload["clips"]:
                        raise RuntimeError("原批次已改变，停止恢复。")
                destination=output_path(project_id,export_id)
                destination.parent.mkdir(parents=True,exist_ok=True)
                work=Path(tempfile.mkdtemp(prefix='work-',dir=destination.parent))
                output,result=render_episodes(paths,work,payload,
                    lambda identifier:output_path(project_id,identifier),
                    lambda done,step,stage:update('running',stage,done,completedSteps=step))
                unchanged()
                with connect(database_path) as connection:
                    final_info=batch_info(connection,project_id,row['batch_id'],with_hash=True)
                    if not final_info['ready']:raise RuntimeError('；'.join(final_info['reasons']))
                    if final_info["clips"] != payload["clips"]:
                        raise RuntimeError("批次镜头已改变，未发布成片。")
                output.replace(destination)
                # Drop temporary episode links before publishing their URLs.
                shutil.rmtree(work)
                work = None
                update('completed','导出完成',len(paths),completedSteps=len(paths)+2,result={**result,'sha256':file_hash(destination)},error='')
            except Exception as error:
                message=str(error) if isinstance(error,RuntimeError) else '本地导出失败，请检查片段能否播放、磁盘空间及处理组件后重试。'
                update('failed','导出失败，可重试',payload.get('completedClips',0),error=message)
            finally:
                if work is not None:shutil.rmtree(work,ignore_errors=True)

    def enqueue(project_id,batch_id,background,retry_of=None):
        with connect(database_path) as connection:
            connection.execute('BEGIN IMMEDIATE');require_project(connection,project_id)
            info=batch_info(connection,project_id,batch_id,with_hash=True)
            if not info['ready']:raise HTTPException(409,'；'.join(info['reasons']))
            multi=len({clip_groups(c['planItemId'])[0][0] for c in info['clips']})>1
            version='mp4-episodes-v2' if multi else 'mp4-normalize-v1'
            fingerprint=hashlib.sha256(json.dumps(dict(version=version,clips=info['clips']),sort_keys=True).encode()).hexdigest()
            for row in connection.execute("SELECT * FROM local_video_exports WHERE project_id=? AND fingerprint=? AND status IN ('queued','running','completed') ORDER BY created_at DESC",(project_id,fingerprint)):
                if row["status"] != "completed":
                    return public(row)
                existing = json.loads(row["payload"])
                if (valid_result(media_path(project_id, "exports", row["id"]), existing.get("result"))
                        and all(valid_result(media_path(project_id, "exports", item["fileId"]), item)
                                for item in existing.get("episodes", []))):
                    return public(row)
            export_id=str(uuid4());now=stamp();payload=dict(clips=info['clips'],stage='等待本地导出',completedClips=0,error='',retryOf=retry_of,
                                      autoResume=bool(info['autoExportRequested'] and not retry_of), resumeCount=0)
            if retry_of:
                old=connection.execute("SELECT payload FROM local_video_exports WHERE project_id=? AND id=? AND fingerprint=?",
                                       (project_id,retry_of,fingerprint)).fetchone()
                if old:payload['episodes']=json.loads(old[0]).get('episodes',[])
            connection.execute("UPDATE video_auto_exports SET error='' WHERE project_id=? AND batch_id=?",(project_id,batch_id))
            connection.execute('INSERT INTO local_video_exports VALUES(?,?,?,?,?,?,?,?)',
                               (export_id,project_id,batch_id,fingerprint,'queued',json.dumps(payload,ensure_ascii=False),now,now))
            row=connection.execute('SELECT * FROM local_video_exports WHERE id=?',(export_id,)).fetchone()
        if background is not None:
            background.add_task(run,export_id,project_id)
        return public(row)

    def finish_automatic(batch_id=None):
        """Only opted-in interrupted exports resume once. Failed exports require explicit retry."""
        with automatic_lock:
            if batch_id is None:
                with connect(database_path) as db:
                    interrupted=db.execute("""SELECT e.id,e.project_id,e.payload FROM local_video_exports e
                        JOIN video_auto_exports a ON a.project_id=e.project_id AND a.batch_id=e.batch_id
                        WHERE e.status='interrupted' AND json_extract(e.payload,'$.autoResume')=1
                        AND json_extract(e.payload,'$.resumeCount')=0
                        AND NOT EXISTS(SELECT 1 FROM video_batch_holds h WHERE h.batch_id=e.batch_id)
                        AND NOT EXISTS(SELECT 1 FROM local_video_exports n WHERE n.batch_id=e.batch_id
                                       AND n.project_id=e.project_id AND n.rowid>e.rowid)""").fetchall()
                for row in interrupted:
                    with connect(database_path) as db:
                        claimed=db.execute("""UPDATE local_video_exports SET status='queued',
                            payload=json_set(payload,'$.resumeCount',1,'$.error','')
                            WHERE id=? AND status='interrupted'""",(row['id'],)).rowcount
                    if claimed:run(row['id'],row['project_id'])
            with connect(database_path) as connection:
                intents=connection.execute('SELECT * FROM video_auto_exports'+(' WHERE batch_id=?' if batch_id else ''),
                                           (batch_id,) if batch_id else ()).fetchall()
            for intent in intents:
                project_id=intent['project_id'];bid=intent['batch_id']
                with connect(database_path) as connection:
                    if intent['error'] or connection.execute('SELECT 1 FROM local_video_exports WHERE project_id=? AND batch_id=?',
                                                             (project_id,bid)).fetchone():
                        continue
                    jobs=connection.execute('SELECT status FROM video_generation_jobs WHERE project_id=? AND batch_id=?',
                                            (project_id,bid)).fetchall()
                    if not jobs or any(job['status']!='completed' for job in jobs):
                        continue
                    if connection.execute('SELECT 1 FROM video_batch_holds WHERE project_id=? AND batch_id=?',
                                          (project_id,bid)).fetchone():
                        continue
                try:
                    # Use the same hashing, scope, deduplication and renderer as
                    # manual export. We execute locally instead of HTTP dispatch.
                    record=enqueue(project_id,bid,None)
                    run(record['id'],project_id)
                except Exception as error:
                    message=str(error.detail) if isinstance(error,HTTPException) else '自动拼接未能启动，可在成片导出页本地重试。'
                    with connect(database_path) as connection:
                        connection.execute('UPDATE video_auto_exports SET error=? WHERE project_id=? AND batch_id=?',
                                           (message,project_id,bid))

    @app.get('/api/projects/{project_id}/exports/batches')
    def batches(project_id:str):
        with connect(database_path) as connection:
            require_project(connection,project_id)
            ids=connection.execute("""SELECT batch_id FROM (
                SELECT batch_id,created_at FROM video_generation_jobs WHERE project_id=?
                UNION ALL SELECT batch_id,created_at FROM film_cut_sources WHERE project_id=?)
                GROUP BY batch_id ORDER BY MAX(created_at) DESC""",(project_id,project_id)).fetchall()
            return [batch_info(connection,project_id,row['batch_id']) for row in ids]

    @app.get('/api/projects/{project_id}/exports')
    def history(project_id:str):
        with connect(database_path) as connection:
            require_project(connection,project_id)
            return [public(row) for row in connection.execute('SELECT * FROM local_video_exports WHERE project_id=? ORDER BY created_at DESC',(project_id,))]

    @app.post('/api/projects/{project_id}/exports')
    def start(project_id:str,request:ExportRequest,background:BackgroundTasks):
        return enqueue(project_id,request.batchId,background)

    @app.post('/api/projects/{project_id}/exports/{export_id}/retry')
    def retry(project_id:str,export_id:str,background:BackgroundTasks):
        with connect(database_path) as connection:
            require_project(connection,project_id)
            row=connection.execute('SELECT * FROM local_video_exports WHERE project_id=? AND id=?',(project_id,export_id)).fetchone()
            if not row:raise HTTPException(404,'本项目导出记录不存在')
            if row['status'] not in ('failed','interrupted'):raise HTTPException(409,'此导出无需重试')
        return enqueue(project_id,row['batch_id'],background,export_id)

    @app.get('/api/projects/{project_id}/exports/{export_id}/episodes/{episode}/content')
    def episode_content(project_id:str,export_id:str,episode:int,download:bool=False):
        with connect(database_path) as db:
            row=db.execute("""SELECT payload FROM local_video_exports
                WHERE project_id=? AND id=? AND status='completed'""", (project_id,export_id)).fetchone()
        if row:
            for item in json.loads(row[0]).get("episodes", []):
                if item["episodeNumber"]!=episode:continue
                path=media_path(project_id,"exports",item["fileId"])
                if valid_result(path, item):
                    return FileResponse(path,media_type="video/mp4",
                        filename=f"mingyan-{export_id}-E{episode:03}.mp4" if download else None)
        raise HTTPException(404,"本项目分集成片不存在")

    @app.get('/api/projects/{project_id}/exports/{export_id}/content')
    def content(project_id:str,export_id:str,download:bool=False):
        with connect(database_path) as connection:
            row=connection.execute("SELECT * FROM local_video_exports WHERE project_id=? AND id=? AND status='completed'",(project_id,export_id)).fetchone()
        if not row:raise HTTPException(404,'本项目成片不存在')
        path=media_path(project_id,'exports',export_id)
        if not valid_result(path, json.loads(row["payload"]).get("result")):
            raise HTTPException(404, '本地成片缺失或内容已变化，可重新导出')
        return FileResponse(path,media_type='video/mp4',filename=f'mingyan-{export_id}.mp4' if download else None)

    return finish_automatic, enqueue
