"""Local, explicitly selected model actions for the two canvas editions."""
import base64
from contextlib import ExitStack
from server import reference_delivery as delivery, video_providers as providers
import hashlib
import json
import os
import re
import shutil
import tempfile
import threading
from collections import deque
import time
from pathlib import Path
from urllib.parse import quote
from uuid import UUID, NAMESPACE_URL, uuid5

import httpx
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from typing import Literal

from server import happywan, production, hosted_assets, project_references


def decode_video(value):
    match=re.match(r"data:video/(mp4|webm|quicktime);base64,",value)
    if match:
        try:
            raw=base64.b64decode(value[match.end():],validate=True)
            kind=match[1]
            if 16<=len(raw)<=32*1024**2 and (raw.startswith(b"\x1aE\xdf\xa3") if kind=="webm" else raw[4:8]==b"ftyp"):
                return raw, ("mov" if kind=="quicktime" else kind)
        except ValueError:
            pass
    raise HTTPException(422,"参考视频请使用 32 MB 以内的 MP4、MOV 或 WebM")


class BoardMedia(BaseModel):
    videos: list[str] = Field(default_factory=list,max_length=10)
    model_config = ConfigDict(extra="forbid",strict=True)
    board: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")

    def library_id(self,edition):
        if self.board:
            return str(uuid5(NAMESPACE_URL, "mingyan-canvas/"+edition+"/"+self.board))
        return None


class ReferenceCheck(BoardMedia):
    prompt: str = Field(default="",max_length=25000)
    links: list[str] | None = Field(default=None,min_length=1,max_length=60)
    model_config = ConfigDict(extra="forbid", strict=True)
    version: str = Field(max_length=64)
    images: list[str] = Field(max_length=50)
    audios: list[str] = Field(default_factory=list, max_length=10)


class Request(BoardMedia):
    model_config = ConfigDict(extra="forbid",strict=True)
    kind: Literal["video","image","text"]
    version: str = Field(max_length=64)
    prompt: str = Field(min_length=1,max_length=25000)
    batch: str | None = Field(default=None,pattern=r"^[a-f0-9]{32}$")
    audios: list[str] = Field(default_factory=list,max_length=10)
    images: list[str] = Field(max_length=50)
    ratio: Literal["16:9","9:16","1:1"]
    seconds: int = Field(ge=0,le=45)
    expectedFen: int = Field(ge=0)
    nodeScope: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")


def initialize(db):
    db.execute("""CREATE TABLE IF NOT EXISTS canvas_model_jobs(
        id TEXT PRIMARY KEY, edition TEXT NOT NULL, kind TEXT NOT NULL,
        estimate_fen INTEGER NOT NULL, state TEXT NOT NULL, receipt TEXT DEFAULT '',
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
    # Only pre-submit reservations may be released automatically after a restart.
    db.execute("UPDATE canvas_model_jobs SET state='not_sent',estimate_fen=0 WHERE state='preparing'")
    db.execute("UPDATE canvas_model_jobs SET state='check' WHERE state IN ('submitted','polling')")


def decode_image(value):
    match=re.match(r"data:image/(png|jpeg|webp);base64,",value)
    if not match:
        raise HTTPException(422,"仅支持 PNG、JPG 或 WebP 本地图片")
    try:
        raw=base64.b64decode(value[match.end():],validate=True)
    except ValueError:
        raise HTTPException(422,"参考图无法解码")
    suffix=match[1]
    if len(raw)>12*1024*1024 or not image_type(raw)==suffix:
        raise HTTPException(422,"参考图格式不符或单张超过 12 MB")
    return raw, suffix


def decode_audio(value):
    prefix = "data:audio/mpeg;base64,"
    if not value.startswith(prefix):
        raise HTTPException(422,"请使用本地 MP3 音频")
    try:
        raw = base64.b64decode(value[len(prefix):], validate=True)
    except ValueError:
        raise HTTPException(422,"音频解码失败")
    start = 0
    if raw.startswith(b"ID3") and len(raw) >= 10:
        start = 10
        for n, part in enumerate(raw[6:10]):
            start += part << (7*(3-n))
    if (len(raw)>12*1024**2 or len(raw)<start+4 or raw[start]!=255
            or raw[start+1]&0xe6!=0xe2 or raw[start+2]&0x0c==0x0c):
        raise HTTPException(422,"MP3 格式不符或单条超过 12 MB")
    return raw


def image_type(data):
    if data.startswith(b"\x89PNG\r\n\x1a\n"):return "png"
    if data.startswith(b"\xff\xd8\xff"):return "jpeg"
    if data.startswith(b"RIFF") and data[8:12]==b"WEBP":return "webp"


class VideoRejected(Exception):
    """A definite refusal with a locally generated, user-safe message."""


def video_rejection(response):
    # Only a clear refusal of the initial POST can release an estimate.
    # Never apply this to polling, downloading or an ambiguous response.
    code = response.status_code
    if code not in (400,401,403,413,415,422,429):
        return None
    try:
        body = response.json() if response.content else {}
    except ValueError:
        return None
    if not isinstance(body,dict):
        return None
    if any(body.get(k) for k in ("id","task_id","taskId","job_id","data","result","output","status")):
        return None
    if code in (401,403):
        return "视频服务未受理，请联系平台维护人员检查服务配置"
    if code == 429:
        return "视频服务繁忙，未受理本次请求，请稍后再试"
    if code == 413:
        return "参考素材过大，视频服务未受理，请压缩后重试"
    return "视频服务未受理，请检查提示词、素材格式和时长"


def response_data(response):
    if not response.is_success:
        raise HTTPException(502,f"服务商返回 HTTP {response.status_code}，请核对任务记录后再操作")
    value=response.json()
    if not isinstance(value,dict):raise ValueError()
    return value


class CanvasModels:
    def __init__(self,root,connect,path,credentials,transport,gateway):
        self.root,self.connect,self.path=root,connect,path
        self.credentials,self.transport,self.gateway=credentials,transport,gateway
        self.lock=threading.Lock()
        self.results={}
        self.retrieving=set()
        self.batch_lock=threading.Lock()
        self.batches={}
        self.slots=threading.BoundedSemaphore(8)
        self.queue_lock=threading.Lock()
        self.waiting=deque()
        self.worker_count=0
        self.video_count=0

    def settings(self,kind):
        if kind not in self.credentials:raise HTTPException(422,"未知模型类型")
        with self.connect(self.path) as db:
            row=db.execute("SELECT base_url,model,updated_at FROM model_settings WHERE kind=?", (kind,)).fetchone()
        if not row or not row[0] or not row[1]:
            raise HTTPException(409,"此模型尚未启用，请联系平台管理员")
        profile=happywan.selected(self.root,row[0],row[1]) if kind=="video" else None
        if kind=="video" and not profile:
            raise HTTPException(409,"此视频模型尚未启用，请联系平台管理员")
        limits=dict(minSeconds=profile.minSeconds,maxSeconds=profile.maxSeconds,
                    maxImages=profile.maxImages,perClipFen=profile.perClipFen,
                    perSecondFen=profile.perSecondFen) if profile else dict(maxImages=8)
        policy=providers.policy(self.root,row[0]).model_dump() if profile else None
        version=hashlib.sha256(json.dumps([kind,*row,limits,policy]).encode()).hexdigest()
        return dict(model=row[1],version=version,**limits),row[0],profile

    def unclaimed(self,edition):
        # Older clients have no node binding for images. Only the managed
        # service can enforce receipt ownership for these orphaned orders.
        with self.connect(self.path) as db:
            rows=db.execute("""SELECT receipt,created_at,id FROM canvas_model_jobs
                WHERE kind='image' AND state='check' AND receipt!='' AND edition=?
                ORDER BY rowid DESC LIMIT 3""",(edition,)).fetchall()
        if not rows:return []
        settings,secret=self.credentials["image"]()
        if settings.baseUrl!="https://image.mingyan.invalid/v1":return []
        items=[]
        with httpx.Client(transport=self.transport,timeout=25,follow_redirects=False) as client:
            for task,created,key in rows:
                try:
                    status=response_data(client.get(settings.baseUrl+"/media/status",
                        headers={"Authorization":"Bearer "+secret},params={"task_id":task}))
                    if not status.get("is_final") or status.get("state")!="success":continue
                    url=httpx.URL(status["result_url"])
                    if url.scheme!="https" or not url.host:continue
                    raw=bytearray()
                    with client.stream("GET",url) as res:
                        if res.status_code!=200:continue
                        for chunk in res.iter_bytes(512*1024):
                            if len(raw)+len(chunk)>12*1024*1024:raise ValueError
                            raw.extend(chunk)
                    mime=image_type(raw[:16])
                    if mime:
                        items.append(dict(key=key,created=created,
                           url="data:image/"+mime+";base64,"+base64.b64encode(raw).decode("ascii")))
                except (ValueError,KeyError,httpx.HTTPError,HTTPException):continue
        return items

    def handle(self,handler,action):
        def reply(data,status=200):
            handler.respond(json.dumps(data,ensure_ascii=False).encode(),"application/json",status)
        try:
            if handler.headers.get("Content-Type","").split(";")[0]!="application/json" or handler.headers.get("X-Mingyan-Canvas")!="1":
                raise HTTPException(403,"仅允许本机画布请求")
            length=int(handler.headers.get("Content-Length","0"))
            if not 0<length<=(64*1024**2 if action in ("submit","references") else 1024):
                raise HTTPException(413,"参考图合计过大，请压缩后重试")
            data=json.loads(handler.rfile.read(length))
            if not isinstance(data,dict):raise ValueError()
            if action=="image-interruptions":
                return reply(self.unclaimed(handler.server.edition))
            if action=="config":
                return reply(self.settings(data.get("kind"))[0])
            if action == "references":
                return reply(self.check_references(ReferenceCheck.model_validate(data),handler.server.edition))
            offset = data.pop("offset",None) if action in ("result","recover-video") else None
            if offset is not None and (type(offset) is not int or offset<0 or offset>=2**31):
                raise ValueError()
            if action in ("video-history","recover-video"):
                edition = handler.server.edition
                scope = data.get("nodeScope")
                if not isinstance(scope,str) or not re.fullmatch("[0-9a-f]{64}",scope):
                    raise ValueError()
                if action == "video-history":
                    return reply({"items": self.video_history(edition,scope)})
                key = data.get("key")
                if set(data) != {"key","nodeScope"} or not isinstance(key,str) or not re.fullmatch("[0-9a-f]{64}",key):
                    raise ValueError()
                return self.send_file(handler,"video/mp4",self.recover_video(edition,scope,key),offset)
            token=UUID(data.pop("id"))
            if token.version!=4:raise ValueError()
            key=hashlib.sha256((handler.server.edition+str(token)).encode()).hexdigest()
            if action=="submit":
                self.submit(key,handler.server.edition,Request.model_validate(data))
                return reply({"state":"running"},202)
            if action not in ("status","result"):raise ValueError()
            with self.lock:
                entry=self.results.get(key)
            if action=="status" and data.get("nodeScope") is not None:
                return reply(self.video_status(handler.server.edition,key,data["nodeScope"],entry))
            if not entry or (entry[0]=="failed" and self.movie_path(key).is_file()):
                movie = self.movie_path(key)
                if movie.is_file():
                    entry = ("done","视频已保存到本机", "video/mp4", movie)
                else:
                    raise HTTPException(404,"会话已结束，请勿重复生成。")
            if action=="status":
                return reply(dict(state=entry[0],message=entry[1]))
            if entry[0]!="done":raise HTTPException(409,"任务未完成")
            return self.send_file(handler,*entry[2:],offset)
        except OSError:
            reply({"detail":"本机无法读写视频，请检查磁盘空间后重新取回。"},409)
        except HTTPException as exc:
            reply({"detail":exc.detail},exc.status_code)
        except (ValidationError,ValueError,TypeError,KeyError,AttributeError):
            reply({"detail":"画布请求参数无效"},422)

    @staticmethod
    def send_file(handler,mime,path,offset=None):
        with path.open("rb") as stream:
            if offset is not None:
                # Read bounded chunks without depending on a browser's native
                # MP4 response handler. Both normal and restored jobs use this.
                size=os.fstat(stream.fileno()).st_size
                if mime!="video/mp4" or offset>=size:
                    raise HTTPException(416,"视频分段位置无效，请重新取回。")
                stream.seek(offset)
                raw=stream.read(768*1024)
                part=dict(offset=offset,total=size,chunk=base64.b64encode(raw).decode("ascii"))
                return handler.respond(json.dumps(part).encode(),"application/json")
            handler.send_response(200)
            handler.send_header("Content-Type",mime)
            handler.send_header("Content-Length",str(path.stat().st_size))
            handler.send_header("Cache-Control","no-store")
            handler.send_header("X-Content-Type-Options","nosniff")
            handler.end_headers()
            shutil.copyfileobj(stream,handler.wfile,256*1024)

    def movie_path(self,key):
        if not re.fullmatch("[0-9a-f]{64}",key):
            raise ValueError()
        folder = self.root / "canvas-results"
        target = folder / (key+".mp4")
        if folder.is_symlink() or target.is_symlink() or target.with_suffix(".json").is_symlink():
            raise ValueError()
        return target

    def video_status(self,edition,key,scope,entry):
        # Resume only this exact submission. Never infer a target from order,
        # price or creation time, and never run submit from a status request.
        path=self.movie_path(key)
        meta=path.with_suffix(".json")
        if not meta.is_file() or not isinstance(scope,str) or json.loads(meta.read_text())["scope"]!=scope:
            raise HTTPException(404,"没有找到此节点的任务")
        if entry and entry[0]=="running":
            return dict(state="running",message=entry[1])
        if path.is_file():
            return dict(state="done",message="正在保存视频")
        with self.connect(self.path) as db:
            row=db.execute("SELECT state,receipt FROM canvas_model_jobs WHERE id=? AND edition=? AND kind='video'",(key,edition)).fetchone()
        if not row or row[0]=="not_sent":
            return dict(state="failed",message=entry[1] if entry else "未提交成功，未占用本地额度")
        if row[0] in ("submitted","polling","preparing"):
            return dict(state="running",message="正在生成视频")
        if not row[1]:
            return dict(state="failed",message="未收到提交确认，请勿重复生成")
        try:
            self.recover_video(edition,scope,key)
        except HTTPException as exc:
            if exc.status_code in (425,502) or exc.detail=="正在取回此视频，请稍候。":
                return dict(state="running",message="正在同步原任务进度")
            return dict(state="failed",message=exc.detail)
        with self.connect(self.path) as db:
            db.execute("UPDATE canvas_model_jobs SET state='done' WHERE id=? AND state='check'",(key,))
        self.update(key,"done","视频已保存到本机","video/mp4",path)
        return dict(state="done",message="正在保存视频")

    def video_history(self,edition,scope):
        # Old orders have no node metadata. They require explicit selection.
        with self.connect(self.path) as db:
            rows = db.execute("""SELECT id,created_at,estimate_fen,state FROM canvas_model_jobs
                WHERE edition=? AND kind='video' AND state IN ('done','check')
                AND receipt<>'' ORDER BY rowid DESC""",(edition,)).fetchall()
        items=[]
        for key,created,fen,state in rows:
            try:
                movie=self.movie_path(key)
                meta=movie.with_suffix(".json")
                linked=meta.exists()
                if linked and json.loads(meta.read_text())["scope"] != scope:
                    continue
                if not linked and state!="done":
                    continue
                items.append(dict(key=key,created=created,fen=fen,linked=linked,local=movie.is_file()))
            except (OSError,TypeError,KeyError,ValueError):
                continue
        return items

    def save_video(self,client,url,headers,key):
        target=self.movie_path(key)
        target.parent.mkdir(mode=0o700,exist_ok=True)
        with tempfile.TemporaryDirectory(dir=target.parent) as directory:
            part=Path(directory)/"download"
            production.download(client,url,headers,part,metered=True)
            part.chmod(0o600)
            os.replace(part,target)
        return target

    def recover_video(self,edition,scope,key):
        if not any(item["key"]==key for item in self.video_history(edition,scope)):
            raise HTTPException(404,"未找到此画布的可取回记录")
        target=self.movie_path(key)
        if target.is_file():
            return target
        with self.lock:
            if key in self.retrieving:
                raise HTTPException(409,"正在取回此视频，请稍候。")
            self.retrieving.add(key)
        try:
            # Only retrieve an existing server-recorded order. No prompt, external
            # URL, provider id, new submission or budget reservation from the UI.
            with self.connect(self.path) as db:
                order=db.execute("""SELECT receipt,base_url,model FROM canvas_model_jobs j
                    JOIN model_settings m ON m.kind=j.kind WHERE j.id=? AND edition=?
                    AND j.kind='video' AND j.state IN ('done','check')
                    AND datetime(m.updated_at)<=datetime(j.created_at)""",(key,edition)).fetchone()
            if not order or not order[0] or order[0] in (".",".."):
                raise HTTPException(409,"视频服务配置已更改，不能向新服务查询原订单。")
            settings,secret=self.credentials["video"]()
            if settings.baseUrl!=order[1] or settings.model!=order[2]:
                raise HTTPException(409,"视频服务已切换，本次未取回。")
            url=settings.baseUrl.rstrip("/")+"/videos/"+quote(order[0],safe="")
            headers={"Authorization":"Bearer "+secret}
            with httpx.Client(transport=self.transport,timeout=120,follow_redirects=False) as client:
                status=response_data(client.get(url,headers=headers))
                state=str(status.get("status") or status.get("state")).lower()
                if state in ("running","processing","queued","pending","in_progress","submitted"):
                    raise HTTPException(425,"正在生成视频")
                if state!="completed":
                    raise HTTPException(409,"原订单还没有可下载的视频，未重新生成。")
                client.follow_redirects=True
                return self.save_video(client,url+"/content",headers,key)
        except (httpx.HTTPError,ValueError):
            raise HTTPException(502,"原视频暂时无法取回，请稍后再试。未重复生成。") from None
        finally:
            with self.lock:
                self.retrieving.discard(key)

    def reference_files(self, req, work):
        files = {}
        for i, value in enumerate(req.images):
            raw, suffix = decode_image(value)
            files[str(i)] = work / f"{i}.{suffix}"
            files[str(i)].write_bytes(raw)
        for i, value in enumerate(req.audios):
            audio = work / f"voice{i}.mp3"
            audio.write_bytes(decode_audio(value))
            files[f"voice{i}"] = audio
        for i,value in enumerate(req.videos):
            raw,suffix=decode_video(value)
            path=work / f"movie{i}.{suffix}"
            path.write_bytes(raw)
            files[f"movie{i}"]=path
        return files

    def check_slots(self,req,base):
        if req.videos and not providers.automatic(self.root,base):
            raise HTTPException(422,"当前模型不支持参考视频")
        try:
            providers.check(providers.policy(self.root,base),req.videos,req.audios)
            delivery.validate_prompt(req.prompt,len(req.images),len(req.audios),len(req.videos))
        except ValueError as exc:
            raise HTTPException(409,str(exc)) from None

    def library_links(self, base, files, board=None):
        # The desktop canvas has no project id. Only local, active projects
        # are eligible. No project identifier, URL or credential goes to JS.
        with self.connect(self.path) as db:
            projects = [row[0] for row in db.execute("""
                SELECT id FROM projects WHERE NOT EXISTS
                (SELECT 1 FROM project_trash WHERE project_id=projects.id)
                ORDER BY updated_at DESC""")]
        def originals(pid, pending, receipts):
            return project_references.reusable(self.connect, self.path, self.root, pid, pending,
                                               self.credentials["image"], self.transport, expected=receipts)
        try:
            return hosted_assets.resolve_canvas(self.root, base, files, projects,
                                                transport=self.transport, originals=originals, board=board)
        except RuntimeError as exc:
            raise HTTPException(409, "素材库检查未通过。" + str(exc)) from None

    def check_references(self, req, edition):
        config, base, _ = self.settings("video")
        if req.version != config["version"]:
            raise HTTPException(409, "视频服务已变化，请重新打开节点。")
        if len(req.images) > config["maxImages"]:
            raise HTTPException(422, "参考图数量超过模型上限")
        self.check_slots(req,base)
        if not self.slots.acquire(blocking=False):
            raise HTTPException(429, "画布繁忙，请稍后再检查")
        try:
            with tempfile.TemporaryDirectory(prefix="mingyan-check-") as folder:
                files = self.reference_files(req, Path(folder))
                if not files:
                    return {"message":"此节点没有连接参考图或样音。未提交视频。"}
                board=req.library_id(edition)
                if providers.automatic(self.root,base):
                    try:
                        with delivery.deliver(self.root,board,files,transport=self.transport):
                            extra=f"，{len(req.videos)} 条视频" if req.videos else ""
                            return {"ready":True,"message":f"素材已逐份核对 · {len(req.images)} 张图，{len(req.audios)} 条样音{extra}。未生成视频，未扣费。"}
                    except RuntimeError as error:
                        raise HTTPException(409,str(error)) from None
                if req.links is not None:
                    if not board or any(len(u)>512 for u in req.links):
                        raise HTTPException(422,"请在当前画布内匹配素材直链。")
                    try:
                        hosted_assets.bind(self.root,board,base,files,req.links,transport=self.transport)
                    except RuntimeError as error:
                        raise HTTPException(409,"素材库匹配未通过。"+str(error)) from None
                self.library_links(base, files, board)
                return {"ready":True,"message":f"素材就绪 · {len(req.images)} 张图，{len(req.audios)} 条样音。未生成视频，未扣费。"}
        finally:
            self.slots.release()

    def submit(self,key,edition,req):
        config,base,profile=self.settings(req.kind)
        if req.version!=config["version"]:
            raise HTTPException(409,"模型或价格已变化，请重新打开明琰生成")
        if not req.prompt.strip() or len(req.images)>config["maxImages"]:
            raise HTTPException(422,"请填写提示词并核对参考图数量")
        if profile and (req.ratio=="1:1" or not profile.minSeconds<=req.seconds<=profile.maxSeconds):
            raise HTTPException(422,"模型不支持此画幅或时长")
        price=profile.price(req.seconds) if profile else 0
        if req.expectedFen!=price:raise HTTPException(409,"视频费用已变化，请重新核对")
        if req.batch:
            req.batch=hashlib.sha256((edition+req.batch).encode()).hexdigest()
        if req.kind=="video":
            self.check_slots(req,base)
        if req.videos and req.kind!="video":
            raise HTTPException(422,"此节点不接收参考视频")
        for value in req.videos:decode_video(value)
        if req.audios and req.kind!="video":raise HTTPException(422,"仅视频支持参考音频")
        for value in req.audios:decode_audio(value)
        for value in req.images:decode_image(value)
        if req.kind=="video" and (req.images or req.audios) and self.gateway is None and not providers.automatic(self.root,base):
            try:
                hosted_assets.policy(self.root, base)
            except RuntimeError as exc:
                raise HTTPException(409,"平台素材库尚未就绪，请联系管理员。未提交视频。") from exc
        concurrency=8
        with self.connect(self.path) as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM canvas_model_jobs WHERE id=?",(key,)).fetchone():
                raise HTTPException(409,"任务已受理，禁止重复提交")
            if profile:
                active=db.execute("""SELECT id,edition FROM canvas_model_jobs WHERE kind='video'
                                  AND state IN ('preparing','submitted','polling')""").fetchall()
                # Windows create independent request IDs. Serialize the scope check
                # with insertion while holding the same SQLite write transaction.
                if req.nodeScope:
                    for existing,editor in active:
                        if editor!=edition:continue
                        previous=self.movie_path(existing).with_suffix(".json")
                        if previous.is_file() and json.loads(previous.read_text())["scope"]==req.nodeScope:
                            raise HTTPException(409,"此节点正在生成视频，请在原窗口查看进度，本次未重复提交")
                row=db.execute("SELECT concurrency FROM model_settings WHERE kind='video'").fetchone()
                concurrency=max(1,int(row[0]))
                if req.nodeScope:
                    meta=self.movie_path(key).with_suffix(".json")
                    meta.parent.mkdir(mode=0o700,exist_ok=True)
                    meta.write_text(json.dumps(dict(scope=req.nodeScope)),encoding="utf-8")
            db.execute("INSERT INTO canvas_model_jobs(id,edition,kind,estimate_fen,state) VALUES(?,?,?,?,'preparing')",
                       (key,edition,req.kind,price))
        self.update(key,"running","排队中，轮到此任务会自动开始")
        with self.queue_lock:
            self.waiting.append((key,req,base,config,edition,concurrency))
            self._dispatch()

    def _dispatch(self):
        # Keep request ids and node bindings while waiting. Never retry a paid POST.
        while self.waiting and self.worker_count<8:
            item=next((x for x in self.waiting if x[1].kind!="video" or self.video_count<x[5]),None)
            if item is None:return
            self.waiting.remove(item)
            self.worker_count+=1
            self.video_count+=int(item[1].kind=="video")
            threading.Thread(target=self._worker,args=item[:5],daemon=True).start()

    def _worker(self,key,req,base,config,edition):
        try:
            with self.slots:
                self.update(key,"running","准备中")
                self.run(key,req,base,config,edition)
        finally:
            with self.queue_lock:
                self.worker_count-=1
                self.video_count-=int(req.kind=="video")
                self._dispatch()

    def update(self,key,*value):
        with self.lock:self.results[key]=value

    def expire(self,key,folder):
        with self.lock:self.results.pop(key,None)
        if folder:folder.cleanup()

    def batch_links(self, batch, key, files, report):
        # Concurrent clips share one transport, but never share live file routes.
        with self.batch_lock:
            if batch not in self.batches:
                gateway=self.gateway()
                try:
                    mapped={key+"/"+k:v for k,v in files.items()}
                    urls=production.prepare_gateway(gateway,batch,mapped,report)
                    links={k:urls[key+"/"+k] for k in files}
                except Exception:
                    gateway.stop()
                    raise
                self.batches[batch]=(gateway,{key})
                return links
            gateway,keys=self.batches[batch]
            links=gateway.attach(batch,key,files)
            keys.add(key)
        try:
            gateway.verify_urls(links)
            return links
        except Exception:
            self.release_links(batch,key)
            raise

    def release_links(self,batch,key):
        with self.batch_lock:
            if batch not in self.batches:return
            gateway,keys=self.batches[batch]
            if key not in keys:return
            gateway.detach(batch,key)
            keys.remove(key)
            if not keys:
                self.batches.pop(batch)
                gateway.stop()

    def run(self,key,req,base,config,edition):
        folder=None
        posted=False
        completed=False
        result=("failed","提交中断，先核对服务商记录")
        try:
            folder=tempfile.TemporaryDirectory(prefix="mingyan-canvas-")
            work=Path(folder.name)
            path=work/"result"
            urls=[]
            gateway=None
            transfer=ExitStack()
            try:
                audio_urls=[]
                video_urls=[]
                if req.kind=="video" and (req.images or req.audios or req.videos):
                    files = self.reference_files(req, work)
                    def report(msg,_):
                        self.update(key,"running",msg or "通道已就绪")
                    if providers.automatic(self.root,base):
                        try:
                            links=transfer.enter_context(delivery.deliver(self.root,req.library_id(edition),files,
                                transport=self.transport,report=report))
                        except RuntimeError as exc:
                            raise HTTPException(409,str(exc)) from None
                        video_urls=[links[f"movie{i}"] for i in range(len(req.videos))]
                    elif self.gateway is None or hosted_assets.enabled(self.root):
                        self.update(key, "running", "正在校验素材库")
                        links = self.library_links(base, files, req.library_id(edition))
                    elif req.batch:
                        links=self.batch_links(req.batch,key,files,report)
                        # Validate actual body delivery as well as the HEAD response.
                        with httpx.Client(timeout=45,follow_redirects=False) as check:
                            for k in (["0"] if req.images else [])+(["voice0"] if req.audios else []):
                                body=check.get(links[k]).raise_for_status().content
                                if body!=files[k].read_bytes():raise ValueError()
                    else:
                        gateway=self.gateway()
                        links=production.prepare_gateway(gateway,key,files,report)
                    urls=[links[str(i)] for i in range(len(req.images))]
                    audio_urls=[links[f"voice{i}"] for i in range(len(req.audios))]
                settings,secret=self.credentials[req.kind]()
                if (self.settings(req.kind)[0]!=config or settings.baseUrl!=base
                        or settings.model!=config["model"]):
                    raise HTTPException(409,"明琰 API 已切换，本次未提交")
                root=base.rstrip("/")
                if req.kind!="video" and not root.endswith("/v1"):root+="/v1"
                headers={"Authorization":"Bearer "+secret}
                with httpx.Client(transport=self.transport,timeout=httpx.Timeout(180,connect=30),
                                  follow_redirects=False) as client:
                    def post(endpoint,body):
                        nonlocal posted
                        with self.connect(self.path) as db:
                            db.execute("UPDATE canvas_model_jobs SET state='submitted' WHERE id=?",(key,))
                        posted=True
                        self.update(key,"running","正在等待模型回执")
                        response=client.post(root+endpoint,headers=headers,json=body,timeout=300)
                        if req.kind=="video" and (reason:=video_rejection(response)):
                            posted=False
                            raise VideoRejected(reason)
                        return response_data(response)
                    def receipt(identifier):
                        identifier=production.receipt(identifier)
                        if not identifier or len(identifier)>512 or identifier in (".",".."):
                            raise HTTPException(502,"未获得可靠订单号，请核对服务商记录，未自动重发")
                        with self.connect(self.path) as db:
                            db.execute("UPDATE canvas_model_jobs SET state='polling',receipt=? WHERE id=?",(identifier,key))
                        self.update(key,"running","已获得任务号，等待生成")
                        return quote(identifier,safe="")
                    if req.kind=="video":
                        value=post("/videos",dict(model=settings.model,prompt=req.prompt,seconds=req.seconds,
                            size="1280x720" if req.ratio=="16:9" else "720x1280",
                            **providers.fields(providers.policy(self.root,base),req.ratio,urls,video_urls,audio_urls)))
                        task=receipt(value.get("id") or value.get("task_id"))
                        url=root+"/videos/"+task
                        self.poll(client,headers,url,True)
                        self.update(key,"running","正在下载视频")
                        # Redirects are only enabled for fetching an already generated movie.
                        client.follow_redirects=True
                        path=self.save_video(client,url+"/content",headers,key)
                        mime="video/mp4"
                    elif req.kind=="image":
                        params=dict(version="flare",aspect_ratio=req.ratio,resolution="1K",quality="auto",background="opaque")
                        if req.images:params["images"]=req.images
                        result=post("/media/generate",dict(model=settings.model,prompt=req.prompt,params=params))
                        task=receipt(result["data"]["task_id"])
                        status=self.poll(client,headers,root+"/media/status?task_id="+task,False)
                        link=httpx.URL(status["result_url"])
                        if link.scheme!="https" or not link.host:raise ValueError()
                        with client.stream("GET",link) as resp:
                            if resp.status_code!=200:raise ValueError()
                            with path.open("wb") as out:
                                for chunk in resp.iter_bytes(256*1024):
                                    if out.tell()+len(chunk)>30*1024*1024:raise ValueError()
                                    out.write(chunk)
                        with path.open("rb") as f:kind=image_type(f.read(16))
                        if not kind:raise ValueError()
                        mime="image/"+kind
                    else:
                        content=req.prompt
                        if req.images:
                            content=[dict(type="text",text=req.prompt)]+[dict(type="image_url",image_url={"url":v}) for v in req.images]
                        result=post("/chat/completions",dict(model=settings.model,messages=[dict(role="user",content=content)],stream=False))
                        text=result["choices"][0]["message"]["content"]
                        if not isinstance(text,str) or not text.strip():raise ValueError()
                        path.write_text(text,encoding="utf-8")
                        mime="text/plain; charset=utf-8"
            finally:
                transfer.close()
                if req.batch:self.release_links(req.batch,key)
                if gateway:gateway.stop()
            completed=True
            result=("done","视频已保存到本机" if req.kind=="video" else "已生成",mime,path)
        except Exception as error:
            message="暂时无法确认生成结果。已暂停，未自动重复提交" if posted else "准备失败，未提交，请核对接口及参考图"
            if isinstance(error,HTTPException) and not posted and error.status_code==409:
                message=str(error.detail) if "素材" in str(error.detail) else "未提交，请核对明琰 API 配置、授权及价格"
            if isinstance(error,VideoRejected):
                message=str(error)
            result=("failed",message)
        finally:
            try:
                with self.connect(self.path) as db:
                    db.execute("""UPDATE canvas_model_jobs SET state=?,estimate_fen=CASE WHEN ? THEN estimate_fen ELSE 0 END
                            WHERE id=?""",("done" if completed else "check" if posted else "not_sent",posted,key))
            finally:
                self.update(key,*result)
                timer=threading.Timer(600,self.expire,args=(key,folder))
                timer.daemon=True
                timer.start()

    @staticmethod
    def poll(client,headers,url,video):
        deadline=time.monotonic()+(2700 if video else 300)
        failures=0
        while time.monotonic()<deadline:
            try:
                response=client.get(url,headers=headers,timeout=httpx.Timeout(60,connect=30,read=max(1,min(2400 if video else 60,deadline-time.monotonic()))))
                if response.status_code in (408,429,500,502,503,504):raise httpx.ReadError("retry")
            except httpx.TransportError:
                if failures>=3:raise
                failures+=1
                time.sleep(5*failures)
                continue
            failures=0
            data=response_data(response)
            # Image responses may include localized status text alongside machine state.
            state=str((data.get("status") if video else data.get("state")) or
                      data.get("state") or data.get("status") or "").lower()
            if (video and state=="completed") or (not video and data.get("is_final") and state=="success"):return data
            if state in ("failed","error","cancelled","canceled") or not video and data.get("is_final"):raise ValueError()
            time.sleep(5)
        raise TimeoutError()
