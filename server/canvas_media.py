"""Resolve only local, episode-scoped originals. Never send file paths to the editor."""
import hashlib
import json
import mimetypes
from pathlib import Path
from fastapi import HTTPException


def key(*parts):
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False).encode()).hexdigest()


class CanvasMedia:
    def __init__(self, root, plan, planned_refs, jobs, image, identity):
        self.root = Path(root) / "generated"
        self.plan, self.planned_refs, self.jobs = plan, planned_refs, jobs
        self.image, self.identity = image, identity

    def manifest(self, pid, episode):
        if type(episode) is not int or episode < 1:
            raise HTTPException(400, "请选择集数")
        items = [i for i in self.plan(pid).items if i.episodeNumber == episode]
        if not items:
            raise HTTPException(404, "本集还没有分镜")
        project_root = self.root / pid
        if not pid or Path(pid).name != pid or pid in {".", ".."} or project_root.is_symlink() or project_root.resolve().parent != self.root.resolve():
            raise HTTPException(403, "无法读取当前项目素材")
        files, media, shots, missing = {}, {}, [], []
        by_id = {i.id: i for i in items}
        completed = set()

        def add(path, kind, title, *parts):
            if not path or not path.is_file() or not path.stat().st_size or path.is_symlink():
                return None
            if path.parent.is_symlink() or not path.resolve().is_relative_to(project_root.resolve()):
                return None
            mime = mimetypes.guess_type(path.name)[0]
            if mime not in {"image/jpeg", "image/png", "image/webp", "video/mp4"}:
                return None
            stat = path.stat()
            fingerprint = key(pid, kind, *parts, stat.st_size, stat.st_mtime_ns)
            files[fingerprint] = (path, mime, stat.st_size, stat.st_mtime_ns)
            media[fingerprint] = dict(key=fingerprint, title=title, type=kind, size=stat.st_size)
            return fingerprint

        def shot(groups, refs, seconds, prompt, video=None, task=None):
            links = []
            for index, ref in enumerate(refs, 1):
                aid, iid = ref.get("assetId"), ref.get("imageId")
                title = ref.get("name") or "参考图"
                role = ref.get("role")
                file = None
                if role == "continuity":
                    missing.append("前序帧不属于资产原图")
                    continue
                if all(isinstance(v,str) and v and Path(v).name == v and v not in {".",".."} for v in (aid,iid)):
                    resolve = self.identity if role == "identity" else self.image
                    if role == "identity":
                        title += " · 身份母版"
                    path = resolve(pid, aid, iid)
                    if path and path.parent == project_root / aid:
                        file = add(path, "image", title, aid, iid, role == "identity")
                if not file:
                    missing.append(title)
                links.append(dict(key=file, name=title, index=index))
            numbers = [i.groupIndex for i in groups]
            shots.append(dict(key=key(pid, episode, numbers, task, links, prompt, video), groups=numbers,
                              refs=links, seconds=seconds, video=video, prompt=prompt, recorded=bool(task)))

        # A completed job can cover several adjacent groups. Bind it once, with
        # its recorded versions and order, never a fallback to today's images.
        for row in self.jobs(pid):
            ids = row["plan_item_id"].split("+")
            if not all(i in by_id for i in ids):
                continue
            if any(i in completed for i in ids):
                continue
            task = row["id"]
            if not task or Path(task).name != task:
                continue
            title = row["title"]
            video = add(project_root / "videos" / (task+".mp4"), "video", title, task)
            if not video:
                missing.append(title)
                continue
            shot([by_id[i] for i in ids], json.loads(row["reference_assets"] or "[]"),
                 row["seconds"], row["prompt"], video, task)
            completed.update(ids)
        for item in items:
            if item.id not in completed:
                shot([item], self.planned_refs([item]), item.durationSeconds, item.prompt)
        shots.sort(key=lambda s: s["groups"][0])
        return dict(project=key(pid),episode=episode, media=list(media.values()), shots=shots,
                    missing=list(dict.fromkeys(missing))), files
