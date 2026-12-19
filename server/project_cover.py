"""Small, read-only local previews for the project picker."""
from functools import lru_cache
import json
from pathlib import Path
import subprocess
from threading import BoundedSemaphore
from uuid import UUID

from fastapi import HTTPException, Response
import imageio_ffmpeg
from server import project_media

_workers = BoundedSemaphore(2)


@lru_cache(maxsize=96)
def _jpeg(path: Path, modified: int, size: int) -> bytes:
    # Cache only the thumbnail. The stat fields invalidate it on local replacement.
    movie = path.suffix == ".mp4"
    with _workers:
        proc = subprocess.run([
            imageio_ffmpeg.get_ffmpeg_exe(), "-nostdin", "-v", "error",
            "-protocol_whitelist", "file", "-threads", "1",
            *(["-ss", "0.4", "-f", "mov"] if movie else ["-f", "image2pipe"]),
            "-i", str(path), "-an", "-frames:v", "1",
            "-vf", "scale=512:288:force_original_aspect_ratio=increase,crop=512:288",
            "-threads", "1", "-f", "image2pipe", "-vcodec", "mjpeg", "-q:v", "4", "pipe:1"
        ], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=5)
    return proc.stdout if proc.returncode == 0 else b""


def register(app, root, database, connect):
    @app.get("/api/projects/{project_id}/cover")
    def cover(project_id: UUID):
        pid = str(project_id)
        with connect(database) as db:
            if not db.execute("SELECT 1 FROM projects WHERE id=?", (pid,)).fetchone():
                raise HTTPException(404, "项目不存在")
            videos = db.execute("""SELECT id FROM video_generation_jobs
                WHERE project_id=? AND status='completed' ORDER BY created_at DESC, rowid DESC LIMIT 2""", (pid,)).fetchall()
            assets = db.execute("SELECT payload FROM project_assets WHERE project_id=?", (pid,)).fetchone()
        folder = root / "generated" / pid
        options = [folder / "videos" / (r[0] + ".mp4") for r in videos if _uuid(r[0])]
        if assets:
            try:
                items = json.loads(assets[0])["items"]
                for item in sorted(items, key=lambda i: i.get("kind") != "scene"):
                    ref = item.get("primaryReferenceImageId")
                    if _uuid(item.get("id")) and _uuid(ref):
                        options.extend(folder / item["id"] / (ref + ext)
                                       for ext in (".jpg", ".png", ".jpeg", ".webp"))
                        if len(options) >= 12:
                            break
            except (AttributeError, KeyError, TypeError, ValueError):
                pass
        for path in options:
            try:
                if not project_media.size(path, folder):
                    continue
                stat = path.stat()
                raw = _jpeg(path, stat.st_mtime_ns, stat.st_size)
                if raw:
                    return Response(raw, media_type="image/jpeg", headers={"Cache-Control":"private, max-age=60"})
            except (OSError, RuntimeError, subprocess.SubprocessError):
                continue
        return Response(status_code=204)


def _uuid(value):
    try:
        return isinstance(value, str) and str(UUID(value)) == value
    except ValueError:
        return False
