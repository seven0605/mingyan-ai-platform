"""Read-only index of a project's local output. Never follow provider URLs."""
from contextlib import closing
from dataclasses import dataclass
import json
from pathlib import Path
import re
import subprocess
from uuid import UUID

from fastapi import HTTPException, Response
from fastapi.responses import FileResponse

from server import director, project_cover, project_media


@dataclass(frozen=True)
class Entry:
    key: str
    kind: str
    title: str
    detail: str
    path: Path | None
    date: str = ""
    primary: bool = False
    checksum: str | None = None


def _images(db, pid, image_file, master_file, key):
    row = db.execute("SELECT payload FROM project_assets WHERE project_id=?", (pid,)).fetchone()
    if not row:
        return
    for item in json.loads(row[0])["items"]:
        aid = item["id"]
        if not project_cover._uuid(aid) or item["kind"] not in ("character", "scene", "prop"):
            continue
        for index, ref in enumerate(item.get("referenceImages", []), 1):
            iid = ref["id"]
            if not project_cover._uuid(iid) or (key and key != 'image-' + iid):
                continue
            label = ref.get("stateLabel") or ("状态图" if ref.get("role") == "state" else "参考图")
            yield Entry("image-" + iid, item["kind"], item["name"], f"{label} · V{index}",
                        image_file(pid, aid, iid), ref.get("createdAt", ""), iid == item.get("primaryReferenceImageId"))
        for index, master in enumerate(item.get("identityMasters", []), 1):
            iid = master["id"]
            if project_cover._uuid(iid) and (not key or key == 'master-' + iid):
                yield Entry("master-" + iid, item["kind"], item["name"], f"身份母版 · V{index}",
                            master_file(pid, aid, iid), master.get("createdAt", ""), iid == item.get("identityMasterId"))


def _audio(db, root, pid):
    row = db.execute("""SELECT r.payload,s.payload FROM director_reviews r
        JOIN project_screenplays s ON s.project_id=r.project_id WHERE r.project_id=?""", (pid,)).fetchone()
    if not row:
        return
    takes = json.loads(row[0]).get("takes", {})
    if not takes:
        return
    for line in director.lines_for(pid, json.loads(row[1]).get("episodes", [])):
        take = takes.get(line["id"], {})
        key = take.get("key", "")
        if not re.fullmatch("[0-9a-f]{64}", key) or take.get("mode") not in ("render", "upload"):
            continue
        # Include the file hash so stale previews cannot play a replacement take.
        label = f"第 {line['episode']} 集 · 第 {line['scene']} 场"
        text = take.get("text") or line["text"]
        yield Entry(f"voice-{line['id']}-{key}", "voice", f"{line['speaker']} · {label}",
                    text, director.audio_path(root, pid, key))


def _clips(db, root, pid, key):
    query = """SELECT id,title,seconds,created_at FROM video_generation_jobs
               WHERE project_id=? AND status='completed'"""
    if key:
        rows = db.execute(query + " AND id=?", (pid, key.removeprefix("clip-")))
    else:
        rows = db.execute(query + " ORDER BY created_at DESC,rowid DESC", (pid,))
    for row in rows:
        if project_cover._uuid(row["id"]):
            yield Entry("clip-" + row["id"], "clip", row["title"], f"分镜 {row['seconds']} 秒",
                        root / "generated" / pid / "videos" / (row["id"] + ".mp4"), row["created_at"])


def _exports(db, root, pid):
    folder = root / "generated" / pid / "exports"
    for eid, raw, date in db.execute("""SELECT id,payload,created_at FROM local_video_exports
            WHERE project_id=? AND status='completed' ORDER BY created_at DESC,rowid DESC""", (pid,)):
        if not project_cover._uuid(eid):
            continue
        data = json.loads(raw)
        count = len(data.get("clips", []))
        yield Entry("export-" + eid, "export", "整批成片", f"{count} 个片段", folder / (eid + ".mp4"), date,
                    checksum=(data.get("result") or {}).get("sha256"))
        for item in data.get("episodes", []):
            number, file_id = item["episodeNumber"], item["fileId"]
            if project_cover._uuid(file_id) and isinstance(number, int):
                yield Entry(f"export-{eid}-{file_id}", "export", f"第 {number} 集",
                            f"{item['clipCount']} 个片段", folder / (file_id + ".mp4"), date,
                            checksum=item.get("sha256"))


def _size(path, folder):
    return project_media.size(path, folder)


def _available(item, folder, *, listing=False):
    size = _size(item.path, folder)
    if size and item.kind == "voice" and not project_media.matches(item.path, cached=listing):
        return 0
    # Avoid scanning multi-GB exports on each list request. Hash on first
    # playback/download, then reuse that digest for byte-range requests.
    if size and not listing and item.checksum and not project_media.matches(
            item.path, expected=item.checksum, cached=True):
        return 0
    return size


def register(app, connect, database, root, image_file, master_file):
    route = "/api/projects/{project_id}/media-library"
    sections = [
        ("图片", ("image-", "master-"), lambda db, pid, key: _images(db, pid, image_file, master_file, key)),
        ("配音", ("voice-",), lambda db, pid, key: _audio(db, root, pid)),
        ("视频片段", ("clip-",), lambda db, pid, key: _clips(db, root, pid, key)),
        ("成片", ("export-",), lambda db, pid, key: _exports(db, root, pid)),
    ]

    def entries(pid, warnings, key=""):
        with connect(database) as db:
            db.execute("BEGIN")
            if not db.execute("""SELECT 1 FROM projects WHERE id=? AND NOT EXISTS
                    (SELECT 1 FROM project_trash WHERE project_id=?)""", (pid, pid)).fetchone():
                raise HTTPException(404, "项目不存在或已移入回收站")
            for label, prefixes, load in sections:
                if key and not key.startswith(prefixes):
                    continue
                try:
                    for entry in load(db, pid, key):
                        if not key or entry.key == key:
                            yield entry
                except (KeyError, ValueError, TypeError, AttributeError, OSError):
                    warnings.append(label)

    @app.get(route)
    def index(project_id: UUID, response: Response):
        response.headers["Cache-Control"] = "no-store"
        pid = str(project_id)
        folder = root / "generated" / pid
        warnings, items = [], []
        seen = set()
        for item in entries(pid, warnings):
            if item.key in seen or not isinstance(item.title, str) or not isinstance(item.detail, str):
                if "素材" not in warnings:
                    warnings.append("素材")
                continue
            seen.add(item.key)
            size = _available(item, folder, listing=True)
            items.append(dict(key=item.key, kind=item.kind, title=item.title, detail=item.detail,
                              date=item.date, primary=item.primary, bytes=size))
        return dict(projectId=pid, items=items, warnings=warnings)

    @app.get(route + "/{key}")
    def content(project_id: UUID, key: str, thumbnail: bool = False, download: bool = False):
        pid = str(project_id)
        if not re.fullmatch(r"[a-z0-9-]{10,150}", key):
            raise HTTPException(404, "素材不存在")
        with closing(entries(pid, [], key)) as stream:
            item = next(stream, None)
        path = item.path if item else None
        size = _available(item, root / "generated" / pid) if item else 0
        if not size:
            raise HTTPException(404, "本地素材已更新或文件缺失，请刷新素材库")
        headers = {"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"}
        if thumbnail:
            if item.kind == "voice":
                raise HTTPException(404, "配音没有缩略图")
            try:
                raw = project_cover._jpeg(path, path.stat().st_mtime_ns, size)
                if raw:
                    return Response(raw, media_type="image/jpeg", headers=headers)
            except (OSError, RuntimeError, subprocess.SubprocessError):
                pass
            return Response(status_code=204, headers=headers)
        # Use a readable name while keeping the server path private.
        title = re.sub(r"[^\w -]", "", item.title).strip()[:36] or item.kind
        filename = f"mingyan-{title}-{key[-10:]}{path.suffix}" if download else None
        return FileResponse(path, filename=filename, headers=headers)
