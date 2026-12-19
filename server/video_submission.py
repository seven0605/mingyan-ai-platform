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
    connection.execute("""CREATE TABLE IF NOT EXISTS video_queue_receipts (
        project_id TEXT NOT NULL, request_id TEXT NOT NULL, digest TEXT NOT NULL,
        batch_id TEXT NOT NULL REFERENCES video_batch_submissions(batch_id),
        PRIMARY KEY(project_id, request_id))""")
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
            issue = ('本批第 ' + '、'.join(missing) + ' 集缺少分镜，请选择导演 Skill 生成并采用这些集的分镜') if missing else ''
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

def queue_digest(payload):
    # Keep old receipt hashes stable when retrying an older queued request.
    absent = {"expectedScopeIds", "expectedPlanUpdatedAt"} - payload.model_fields_set
    data = payload.model_dump(mode="json", exclude={"requestId", *absent})
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def record_queue_receipt(connection, project_id, payload, batch_id):
    if payload.requestId is not None:
        connection.execute("""INSERT INTO video_queue_receipts(project_id,request_id,digest,batch_id)
                            VALUES(?,?,?,?)""",
                           (project_id, str(payload.requestId), queue_digest(payload), batch_id))


def queue_receipt(connection, project_id, request_id):
    return connection.execute("""SELECT r.digest, r.batch_id, COUNT(j.id) AS job_count
        FROM video_queue_receipts r JOIN video_generation_jobs j
          ON j.project_id=r.project_id AND j.batch_id=r.batch_id
        WHERE r.project_id=? AND r.request_id=? AND NOT EXISTS
          (SELECT 1 FROM project_trash WHERE project_id=r.project_id)
        GROUP BY r.digest, r.batch_id""", (project_id, str(request_id))).fetchone()


def quote_version(profile, items, boards, assets, revision, audio, images=None, clips=None):
    """Bind the displayed estimate to the model, grouping inputs and reference versions."""
    ordered = sorted(items, key=lambda item: (item.episodeNumber, item.groupIndex))
    payload = dict(profile=profile.model_dump(), revision=revision, audio=audio, images=images, clips=clips,
                   inputs=submission_fingerprint(boards, assets, ordered, profile.model),
                   groups=[(i.id, i.episodeNumber, i.sceneIndex, i.groupIndex, i.durationSeconds,
                            i.aspectRatio, bool(getattr(i, "authored", False))) for i in ordered])
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
