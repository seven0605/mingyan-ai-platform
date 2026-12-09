"""Reuse an exact completed episode prefix without copying or regenerating it."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from uuid import UUID

from fastapi import HTTPException
from server.video_submission import submission_fingerprint


def initialize_video_continuations(connection):
    connection.execute('''CREATE TABLE IF NOT EXISTS video_batch_continuations (
        batch_id TEXT PRIMARY KEY, project_id TEXT NOT NULL,
        source_batch_id TEXT NOT NULL, payload TEXT NOT NULL, created_at TEXT NOT NULL,
        FOREIGN KEY(project_id) REFERENCES projects(id) ON DELETE CASCADE)''')


def media_file(data_dir, project_id, job_id, terminal=False):
    try:
        UUID(project_id);UUID(job_id)
    except (ValueError,TypeError):
        raise HTTPException(409,'续做来源编号无效')
    base=(Path(data_dir)/'generated'/project_id).resolve()
    # Refuse a whole-project symlink as well as per-file cross-project links.
    expected=Path(data_dir).resolve()/'generated'/project_id
    if base!=expected:
        raise HTTPException(409,'续做素材路径不属于本项目')
    path=base/'videos'/(job_id+('-last-frame.png' if terminal else '.mp4'))
    if not path.resolve().is_relative_to(base) or not path.is_file():
        raise HTTPException(409,'已完成片段或终帧缺失，不能直接续做')
    return path


def digest(path):
    result=hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda:stream.read(1024*1024),b''):
            result.update(chunk)
    return result.hexdigest()


def source_context(connection,project_id,source_batch_id,items,storyboard_version,asset_version,data_dir):
    rows=connection.execute('SELECT * FROM video_generation_jobs WHERE project_id=? AND batch_id=? ORDER BY created_at,id',
                            (project_id,source_batch_id)).fetchall()
    if not rows or any(row['backend']!='comfyui' or row['status']!='completed' for row in rows):
        raise HTTPException(409,'续做来源必须是本项目已经完成的H3片段')
    # One episode, from its first group, with no gaps or packed provider clips.
    by_id={item.id:item for item in items}
    if any(row['plan_item_id'] not in by_id for row in rows):
        raise HTTPException(409,'来源分镜已变化，请先核对已有片段')
    rows=sorted(rows,key=lambda row:(by_id[row['plan_item_id']].episodeNumber,by_id[row['plan_item_id']].groupIndex))
    episode=by_id[rows[0]['plan_item_id']].episodeNumber
    episode_items=sorted((item for item in items if item.episodeNumber==episode),key=lambda item:item.groupIndex)
    source_items=[by_id[row['plan_item_id']] for row in rows]
    if len(rows)>=len(episode_items) or [item.id for item in source_items]!=[item.id for item in episode_items[:len(rows)]]:
        raise HTTPException(409,'只能沿用同一集从第一组开始的连续前段，并续做这一集剩余镜头')
    saved=connection.execute('SELECT fingerprint FROM video_batch_submissions WHERE project_id=? AND batch_id=?',
                             (project_id,source_batch_id)).fetchone()
    origins=[None,*[row['batch_id'] for row in connection.execute('SELECT batch_id FROM video_batch_holds WHERE project_id=?',(project_id,))]]
    if saved is None or saved['fingerprint'] not in {submission_fingerprint(storyboard_version,asset_version,source_items,'comfyui',origin) for origin in origins}:
        raise HTTPException(409,'剧本分镜、资产或参考图版本已变化，不能直接沿用旧试片')
    if any(not row['provider_task_id'] for row in rows):
        raise HTTPException(409,'来源片段缺少原视频任务号，不能直接续做')
    hold=connection.execute('SELECT reason FROM video_batch_holds WHERE project_id=? AND batch_id=?',
                            (project_id,source_batch_id)).fetchone()
    clips=[dict(id=row['id'],planItemId=row['plan_item_id'],title=row['title'],
                sha256=digest(media_file(data_dir,project_id,row['id'])),
                terminalSha256=digest(media_file(data_dir,project_id,row['id'],True))) for row in rows]
    frozen=dict(sourceBatchId=source_batch_id,episodeNumber=episode,clips=clips,
                storyboardUpdatedAt=storyboard_version,assetLibraryUpdatedAt=asset_version,
                acceptedSourceHoldReason=hold['reason'] if hold else None)
    fingerprint=hashlib.sha256(json.dumps(frozen,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    remaining=episode_items[len(rows):]
    public=dict(sourceBatchId=source_batch_id,sourceFingerprint=fingerprint,episodeNumber=episode,
                reusedCount=len(clips),remainingCount=len(remaining),
                remainingSeconds=sum(item.durationSeconds for item in remaining),
                totalSeconds=sum(item.durationSeconds for item in episode_items),
                remainingItemIds=[item.id for item in remaining])
    return public,frozen,remaining


def latest_continuation(connection,project_id,items,storyboard_version,asset_version,data_dir):
    latest=connection.execute('SELECT batch_id FROM video_generation_jobs WHERE project_id=? ORDER BY created_at DESC,id DESC LIMIT 1',
                              (project_id,)).fetchone()
    if latest is None:
        return None
    try:
        return source_context(connection,project_id,latest['batch_id'],items,storyboard_version,asset_version,data_dir)[0]
    except (HTTPException,OSError):
        return None


def reused_jobs(connection,project_id,batch_id,data_dir,check_hash=False):
    link=connection.execute('SELECT * FROM video_batch_continuations WHERE project_id=? AND batch_id=?',
                            (project_id,batch_id)).fetchone()
    if link is None:
        return [],[]
    payload=json.loads(link['payload'])
    hold=connection.execute('SELECT reason FROM video_batch_holds WHERE project_id=? AND batch_id=?',
                            (project_id,link['source_batch_id'])).fetchone()
    if (hold['reason'] if hold else None)!=payload['acceptedSourceHoldReason']:
        raise HTTPException(409,'来源片段的验收状态已变化，请核对后再继续')
    rows=[]
    for clip in payload['clips']:
        row=connection.execute("SELECT * FROM video_generation_jobs WHERE project_id=? AND batch_id=? AND id=? AND status='completed'",
                               (project_id,link['source_batch_id'],clip['id'])).fetchone()
        if row is None or row['plan_item_id']!=clip['planItemId']:
            raise HTTPException(409,'沿用片段的完成状态或镜头编号已变化')
        path=media_file(data_dir,project_id,clip['id'])
        if check_hash and digest(path)!=clip['sha256']:
            raise HTTPException(409,'沿用视频已变化，已停止续做或导出')
        if check_hash and digest(media_file(data_dir,project_id,clip['id'],True))!=clip['terminalSha256']:
            raise HTTPException(409,'沿用终帧已变化，已停止续做或导出')
        rows.append(row)
    return rows,payload['clips']
