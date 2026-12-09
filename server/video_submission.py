"""Offline batch scope, immutable prompt snapshots, and duplicate submission protection."""
from __future__ import annotations
import hashlib
import json


def initialize_video_submissions(connection):
    connection.execute("""CREATE TABLE IF NOT EXISTS video_batch_holds (
        batch_id TEXT PRIMARY KEY, project_id TEXT NOT NULL, reason TEXT NOT NULL, created_at TEXT NOT NULL)""")
    connection.execute("""CREATE TABLE IF NOT EXISTS video_batch_submissions (
        batch_id TEXT PRIMARY KEY, project_id TEXT NOT NULL,
        fingerprint TEXT NOT NULL, created_at TEXT NOT NULL,
        UNIQUE(project_id, fingerprint))""")
    connection.execute("""CREATE TABLE IF NOT EXISTS video_prompt_replies (
        job_id TEXT NOT NULL, request_signature TEXT NOT NULL, payload TEXT NOT NULL,
        saved_at TEXT NOT NULL, PRIMARY KEY(job_id, request_signature))""")
    connection.execute("""CREATE TABLE IF NOT EXISTS video_prompt_snapshots (
        job_id TEXT PRIMARY KEY, payload TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'pending')""")


def current_batch_scope(connection, project_id, items):
    """Latest published chapter batch, including episodes whose boards are missing."""
    for row in connection.execute('SELECT payload FROM project_longform_runs WHERE project_id=? ORDER BY rowid DESC', (project_id,)):
        state = json.loads(row['payload'])
        if state.get('publishedAt') and state.get('settings', {}).get('workflow') == 'chapter-batches':
            start = state.get('episodeOffset', 0) + 1
            end = start + state['settings']['episodeCount'] - 1
            scoped = [item for item in items if start <= item.episodeNumber <= end]
            present = {item.episodeNumber for item in scoped}
            missing = [str(number) for number in range(start, end + 1) if number not in present]
            issue = ('本批第 ' + '、'.join(missing) + ' 集缺少分镜，请先一键制作本批分镜') if missing else ''
            return scoped, issue
    return items, ''


def submission_fingerprint(storyboard_version, asset_version, items, backend, replaces=None, continuation=None):
    # Includes selected reference versions. No prompt, credentials or source text
    # is stored in this index. Equal requests always reuse the original jobs.
    payload = dict(referenceRouting="complete-characters-v1",replaces=replaces,storyboard=storyboard_version, assets=asset_version, backend=backend,
                   items=[dict(id=item.id, refs=[(ref.assetId, ref.imageId, ref.identityMasterId)
                          for ref in item.assetReferences]) for item in sorted(items, key=lambda item: (item.episodeNumber,item.groupIndex))])
    if continuation is not None:payload['continuation']=continuation
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def find_video_submission(connection,project_id,storyboard_version,asset_version,items,backend,replaces=None,continuation=None):
    """Recognize an unchanged replacement after refresh without losing its provenance."""
    origins=[replaces] if replaces is not None else [None,*[row['batch_id'] for row in connection.execute('SELECT batch_id FROM video_batch_holds WHERE project_id=?',(project_id,))]]
    fingerprints=[submission_fingerprint(storyboard_version,asset_version,items,backend,origin,continuation) for origin in origins]
    marks=','.join('?' for _ in fingerprints)
    return connection.execute('SELECT batch_id FROM video_batch_submissions WHERE project_id=? AND fingerprint IN ('+marks+') ORDER BY created_at DESC,batch_id DESC LIMIT 1',[project_id,*fingerprints]).fetchone()
