"""Match a current API cut to existing local takes without resubmitting them."""
import hashlib
import json

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict

from server import happywan
from server.video_continuation import digest, media_file


class FinishRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    fingerprint: str
    acceptCharges: bool = False


def signature(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def references(refs):
    return [(r.get("assetId"), r.get("role"), r.get("imageId")) for r in refs]


def preview(db, root, pid, items, groups, profile, versions, make_refs, images):
    candidates = {}
    for row in db.execute("""
            SELECT j.id,j.batch_id,j.plan_item_id,j.reference_assets,j.aspect_ratio,j.seconds,j.prompt
            FROM video_generation_jobs j WHERE j.project_id=? AND j.status='completed'
            AND j.backend='api' AND NOT EXISTS (
              SELECT 1 FROM video_batch_holds h WHERE h.project_id=j.project_id AND h.batch_id=j.batch_id)
            ORDER BY j.updated_at DESC,j.rowid DESC""", (pid,)):
        candidates.setdefault(row["plan_item_id"], []).append(row)
    clips, files = [], []
    for part in happywan.pack(items, profile):
        refs = make_refs(part)
        prompt = happywan.compile_prompt(part, groups, refs, profile)
        ids = [i.id for i in part]
        seconds = max(profile.minSeconds, sum(i.durationSeconds for i in part))
        clip = dict(ids=ids, seconds=seconds, priceFen=profile.price(seconds), prompt=prompt, takeId=None)
        for row in candidates.get("+".join(ids), []):
            stored = json.loads(row["reference_assets"])
            if any(r.get("localSha256") and images.get(r["logicalId"]) != r["localSha256"] for r in stored):
                continue
            if (row["prompt"] != prompt or row["seconds"] != seconds or row["aspect_ratio"] != part[0].aspectRatio
                    or references(stored) != references(refs)):
                continue
            try:
                stat = media_file(root, pid, row["id"]).stat()
            except (HTTPException, OSError):
                continue
            if not stat.st_size:
                continue
            clip["takeId"] = row["id"]
            files.append((row["id"], stat.st_size, stat.st_mtime_ns))
            break
        clips.append(clip)
    fingerprint = signature([pid, versions, profile.model_dump(), clips, files, references(make_refs(items)), images])
    return dict(clips=clips, fingerprint=fingerprint, model=profile.model, template=profile.template)


def freeze(root, pid, clips):
    return [dict(id=c["takeId"], planItemId="+".join(c["ids"]),
                 sha256=digest(media_file(root, pid, c["takeId"]))) for c in clips if c["takeId"]]


def save(db, root, pid, batch, sources, stamp):
    db.execute("INSERT INTO film_cut_sources VALUES(?,?,?,?)",
               (pid, batch, json.dumps(sources), stamp))
    load(db, root, pid, batch, True)


def load(db, root, pid, batch, check_hash):
    entry = db.execute("SELECT clips FROM film_cut_sources WHERE project_id=? AND batch_id=?",
                       (pid, batch)).fetchone()
    if not entry:
        return []
    rows = []
    for clip in json.loads(entry[0]):
        job = db.execute("""SELECT j.* FROM video_generation_jobs j
            WHERE j.project_id=? AND j.id=? AND j.plan_item_id=? AND j.status='completed'
            AND NOT EXISTS (SELECT 1 FROM video_batch_holds h WHERE h.project_id=j.project_id
                            AND h.batch_id=j.batch_id)""", (pid, clip["id"], clip["planItemId"])).fetchone()
        if not job:
            raise HTTPException(409, "沿用片段已暂停或不可用，请重新核对")
        path = media_file(root, pid, job["id"])
        if check_hash and digest(path) != clip["sha256"]:
            raise HTTPException(409, "沿用片段已变化，请重新核对后粗剪")
        rows.append(job)
    return rows
