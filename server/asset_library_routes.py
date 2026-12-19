"""Link a local selection to assets already in the provider's workbench."""
import hashlib
import json
from pathlib import Path
import tempfile
from uuid import UUID
from typing import Literal
from server import video_providers as providers
import zipfile

from fastapi import BackgroundTasks, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from server import hosted_assets as library, prepared_film, project_media


class ProjectLinks(BaseModel):
    model_config = {"extra": "forbid", "hide_input_in_errors": True}
    urls: list[str] = Field(min_length=1, max_length=100)


class Binding(BaseModel):
    urls: list[str] = Field(min_length=1, max_length=100)
    canvas: bool = False


def register(app, root, connect, database, plan_files, job_files, transport, director_files, reusable_images):
    route = "/api/projects/{pid}/hosted-assets"

    def selection(pid, director=False):
        try:
            if str(UUID(pid)) != pid:
                raise ValueError()
        except ValueError:
            raise HTTPException(404, "项目不存在")
        with connect(database) as db:
            if not db.execute("SELECT 1 FROM projects WHERE id=?", (pid,)).fetchone():
                raise HTTPException(404, "项目不存在")
            row = db.execute("SELECT base_url FROM model_settings WHERE kind='video'").fetchone()
            base = row[0] if row else ""
            cfg = library.policy(root, base)
            if director:
                return base, cfg, director_files(pid)
            own = db.execute("SELECT payload FROM prepared_films WHERE project_id=?", (pid,)).fetchone()
            if own:
                data = json.loads(own[0])
                pack = prepared_film.Package.model_validate(data["pack"])
                voices = {v.name: v for v in pack.voices}
                files = {}
                for clip in pack.clips:
                    if not clip.video and not clip.hold:
                        for name in [*clip.images, *(voices[v].file for v in clip.speakers)]:
                            files[name] = prepared_film.resolve(root / "generated" / pid / "prepared", data["media"][name])
            else:
                files = {}
                for job in db.execute("""SELECT * FROM video_generation_jobs WHERE project_id=? AND backend='api'
                    AND status IN ('queued','interrupted','failed') AND batch_id=(
                    SELECT batch_id FROM production_batches WHERE project_id=? ORDER BY rowid DESC LIMIT 1)""",(pid,pid)):
                    files.update(job_files(job)[1])
        if not files and not own:
            files = plan_files(pid)
        return base, cfg, files

    def version(files, digests):
        entries = sorted((key, path.name, digests[path]) for key, path in files.items())
        return hashlib.sha256(json.dumps(entries).encode()).hexdigest()

    def verified_selection(pid, director, expected):
        base, cfg, files = selection(pid, director)
        digests = library.fingerprints(files)
        if (director or expected) and version(files, digests) != expected:
            raise HTTPException(409, "制作清单或素材内容已变化，请刷新后重新核对。")
        return base, cfg, files, digests

    @app.get(route)
    def info(pid: str, director: bool = False):
        if not library.enabled(root):
            return {"enabled":False}
        try:
            _, cfg, files = selection(pid, director)
            digests = library.fingerprints(files)
            indexed, missing = library.inventory(root, pid, files, digests=digests)
            names = {path: name for name, path in files.items()}
            return dict(enabled=True, total=len(indexed), missing=[names[p] for p in missing.values()],
                        workbench=cfg["workbench"], version=version(files, digests),
                        voices=sum(p.suffix.lower() in (".mp3",".wav") for p in indexed.values()))
        except HTTPException as exc:
            if exc.status_code == 404:
                raise
            return dict(enabled=True, message=str(exc.detail))
        except (OSError, ValueError, RuntimeError, KeyError):
            raise HTTPException(409, "请检查素材库配置或本地文件")

    @app.get(route + "/missing")
    def package(pid: str, background: BackgroundTasks, director: bool = False, version: str = ""):
        try:
            _, _, files, digests = verified_selection(pid, director, version)
            _, missing = library.inventory(root, pid, files, digests=digests)
            return archive_missing(pid, background, missing)
        except (OSError, ValueError, RuntimeError, KeyError):
            raise HTTPException(409, "暂时无法打包素材，请检查本地文件和空间")

    @app.post(route)
    def bind(pid: str, request: Binding, director: bool = False, version: str = ""):
        if not library.enabled(root):
            raise HTTPException(409, "未开启素材库")
        try:
            if director and request.canvas:
                raise HTTPException(409, "导演制作清单仅限原项目使用。")
            base, cfg, files, original = verified_selection(pid, director, version)

            def recheck():
                current, policy, selected, digests = verified_selection(pid, director, version)
                if current != base or cfg != policy or selected != files or original != digests:
                    raise HTTPException(409, "素材或服务设置已变化，未保存绑定。")
                return digests

            scope = "canvas" if request.canvas else pid
            count = library.bind(root, scope, base, files, request.urls, transport=transport, recheck=recheck)
            return dict(count=count)
        except RuntimeError as exc:
            raise HTTPException(409, str(exc)) from None
        except (OSError, ValueError, KeyError) as exc:
            raise HTTPException(409, "素材库暂不可用，请刷新清单。") from exc

    def archive_missing(pid, background, missing):
        if not missing:
            raise HTTPException(409, "本批没有待入库的素材")
        folder = tempfile.TemporaryDirectory(dir=root)
        try:
            target = Path(folder.name) / "references.zip"
            with zipfile.ZipFile(target, "w") as archive:
                for digest, path in missing.items():
                    suffix = path.suffix.lower()
                    size = project_media.size(path, root / "generated" / pid)
                    if not size or suffix not in {".jpg",".jpeg",".png",".webp",".mp3",".wav"}:
                        raise ValueError()
                    with path.open("rb") as source, archive.open(digest + suffix, "w") as dest:
                        copied = hashlib.sha256()
                        remaining = size
                        while chunk := source.read(1024 * 1024):
                            remaining -= len(chunk)
                            if remaining < 0:
                                raise ValueError()
                            copied.update(chunk)
                            dest.write(chunk)
                        if remaining or copied.hexdigest() != digest:
                            raise HTTPException(409, "打包时素材内容已变化，请刷新后重试。")
            response = FileResponse(target, filename="references.zip", background=background)
        except Exception:
            folder.cleanup()
            raise
        background.add_task(folder.cleanup)
        return response

    # This surface has no canvas switch, settings, credential or hosted-link readback.
    public = "/api/projects/{pid}/reference-preparation"

    def snapshot(pid, source, revision, expected=None):
        try:
            base, cfg, files = selection(pid, source == "plan")
            if source == "plan":
                with connect(database) as db:
                    row=db.execute("SELECT updated_at FROM video_production_plans WHERE project_id=?", (pid,)).fetchone()
                if not row or row[0]!=revision:
                    raise HTTPException(409,"本项目已另存清单，请刷新资料再操作。")
            digests=library.fingerprints(files)
            indexed,missing=library.inventory(root,pid,files,digests=digests)
            state=[pid,source,revision,base,cfg,version(files,digests),sorted(missing)]
            key=hashlib.sha256(json.dumps(state,sort_keys=True).encode()).hexdigest()
            if expected is not None and key!=expected:
                raise HTTPException(409,"素材或清单已更新，请刷新后再操作。")
            return base,cfg,indexed,missing,key
        except (OSError,ValueError,RuntimeError,KeyError,TypeError):
            raise HTTPException(409,"素材库或本地文件暂不可用，请检查项目配置。") from None

    @app.get(public)
    def overview(pid:str,source:Literal["plan","production"],revision:str=""):
        if not library.enabled(root):
            return {"enabled":False}
        base,cfg,indexed,missing,key=snapshot(pid,source,revision)
        if providers.automatic(root,base):
            return dict(enabled=True,automatic=True,total=len(indexed),missing=0,available=len(indexed),
                        version=key,voices=sum(p.suffix.lower() in (".mp3",".wav") for p in indexed.values()))
        with connect(database) as db:
            from server import project_references
            available=len(project_references.candidates(db,root,pid,missing))
        return dict(enabled=True,version=key,total=len(indexed),missing=len(missing),available=available,
                    voices=sum(p.suffix.lower() in (".mp3",".wav") for p in missing.values()),workbench=None)

    @app.get(public+"/files")
    def download_project(pid:str,background:BackgroundTasks,source:Literal["plan","production"],
                         version:str,revision:str=""):
        _,_,_,missing,_=snapshot(pid,source,revision,version)
        try:
            return archive_missing(pid,background,missing)
        except (OSError,RuntimeError,ValueError,KeyError):
            raise HTTPException(409,"文件已变化，请刷新资料再下载。") from None

    @app.post(public+"/prepare")
    def prepare_project(pid:str,source:Literal["plan","production"],version:str,revision:str=""):
        _,cfg,_,missing,_=snapshot(pid,source,revision,version)
        if len(missing)>100:
            raise HTTPException(409,"请分集准备，每次最多 100 项。")
        verified=reusable_images(pid,missing)
        snapshot(pid,source,revision,version)
        if verified:
            try:
                library.save_links(root,pid,{d:dict(imageJob=pair[0],destination=cfg["origin"])
                                             for d,pair in verified.items()},missing_only=True)
            except (OSError,RuntimeError,ValueError):
                raise HTTPException(409,"素材已变化，请刷新后重试。") from None
        return {"count":len(verified)}

    @app.post(public+"/match")
    def match_project(pid:str,request:ProjectLinks,source:Literal["plan","production"],version:str,revision:str=""):
        base,_,_,missing,_=snapshot(pid,source,revision,version)
        if not missing:
            raise HTTPException(409,"本项目已准备完成。")
        def recheck():
            latest=snapshot(pid,source,revision,version)[3]
            return {path:digest for digest,path in latest.items()}
        try:
            count=library.bind(root,pid,base,missing,request.urls,transport=transport,
                               recheck=recheck,missing_only=True)
            return {"count":count}
        except RuntimeError as exc:
            raise HTTPException(409,str(exc)) from None
