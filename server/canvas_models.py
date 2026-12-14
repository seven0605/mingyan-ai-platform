"""Local, explicitly selected model actions for the two canvas editions."""
import base64
import hashlib
import json
import re
import shutil
import tempfile
import threading
import time
from pathlib import Path
from urllib.parse import quote
from uuid import UUID

import httpx
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from typing import Literal

from server import happywan, production


class Request(BaseModel):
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
        self.batch_lock=threading.Lock()
        self.batches={}
        self.slots=threading.BoundedSemaphore(8)

    def settings(self,kind):
        if kind not in self.credentials:raise HTTPException(422,"未知模型类型")
        with self.connect(self.path) as db:
            row=db.execute("SELECT base_url,model,updated_at FROM model_settings WHERE kind=?", (kind,)).fetchone()
        if not row or not row[0] or not row[1]:
            raise HTTPException(409,"请先在明琰「API 设置」保存对应模型")
        profile=happywan.selected(self.root,row[0],row[1]) if kind=="video" else None
        if kind=="video" and not profile:
            raise HTTPException(409,"请在明琰选择已配置价格的 API 视频模型")
        limits=dict(minSeconds=profile.minSeconds,maxSeconds=profile.maxSeconds,
                    maxImages=profile.maxImages,perClipFen=profile.perClipFen,
                    perSecondFen=profile.perSecondFen) if profile else dict(maxImages=8)
        version=hashlib.sha256(json.dumps([kind,*row,limits]).encode()).hexdigest()
        return dict(model=row[1],version=version,**limits),row[0],profile

    def handle(self,handler,action):
        def reply(data,status=200):
            handler.respond(json.dumps(data,ensure_ascii=False).encode(),"application/json",status)
        try:
            if handler.headers.get("Content-Type","").split(";")[0]!="application/json" or handler.headers.get("X-Mingyan-Canvas")!="1":
                raise HTTPException(403,"仅允许本机画布请求")
            length=int(handler.headers.get("Content-Length","0"))
            if not 0<length<=(64*1024**2 if action=="submit" else 1024):
                raise HTTPException(413,"参考图合计过大，请压缩后重试")
            data=json.loads(handler.rfile.read(length))
            if not isinstance(data,dict):raise ValueError()
            if action=="config":
                return reply(self.settings(data.get("kind"))[0])
            token=UUID(data.pop("id"))
            if token.version!=4:raise ValueError()
            key=hashlib.sha256((handler.server.edition+str(token)).encode()).hexdigest()
            if action=="submit":
                self.submit(key,handler.server.edition,Request.model_validate(data))
                return reply({"state":"running"},202)
            if action not in ("status","result"):raise ValueError()
            with self.lock:
                entry=self.results.get(key)
            if not entry:raise HTTPException(404,"会话已结束，请先核对服务商订单")
            if action=="status":
                return reply(dict(state=entry[0],message=entry[1]))
            if entry[0]!="done":raise HTTPException(409,"任务未完成")
            mime,path=entry[2:]
            with path.open("rb") as stream:
                handler.send_response(200)
                handler.send_header("Content-Type",mime)
                handler.send_header("Content-Length",str(path.stat().st_size))
                handler.send_header("Cache-Control","no-store")
                handler.send_header("X-Content-Type-Options","nosniff")
                handler.end_headers()
                shutil.copyfileobj(stream,handler.wfile,256*1024)
        except HTTPException as exc:
            reply({"detail":exc.detail},exc.status_code)
        except (ValidationError,ValueError,TypeError,KeyError,AttributeError):
            reply({"detail":"画布请求参数无效"},422)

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
        if req.audios and req.kind!="video":raise HTTPException(422,"仅视频支持参考音频")
        for value in req.audios:decode_audio(value)
        for value in req.images:decode_image(value)
        if not self.slots.acquire(blocking=False):raise HTTPException(429,"画布任务繁忙，请稍后再试")
        try:
            with self.connect(self.path) as db:
                db.execute("BEGIN IMMEDIATE")
                if db.execute("SELECT 1 FROM canvas_model_jobs WHERE id=?",(key,)).fetchone():
                    raise HTTPException(409,"任务已受理，禁止重复提交")
                if profile:
                    happywan.reserve(db,self.root,price)
                    row=db.execute("SELECT concurrency FROM model_settings WHERE kind='video'").fetchone()
                    active=db.execute("""SELECT COUNT(*) FROM canvas_model_jobs WHERE kind='video'
                                      AND state IN ('preparing','submitted','polling')""").fetchone()[0]
                    if active>=max(1,int(row[0])):
                        raise HTTPException(429,"已达到画布视频并发上限")
                db.execute("INSERT INTO canvas_model_jobs(id,edition,kind,estimate_fen,state) VALUES(?,?,?,?,'preparing')",
                           (key,edition,req.kind,price))
            self.update(key,"running","准备中")
            threading.Thread(target=self.run,args=(key,req,base,config),daemon=True).start()
        except Exception:
            self.slots.release()
            raise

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

    def run(self,key,req,base,config):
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
            try:
                audio_urls=[]
                if req.kind=="video" and (req.images or req.audios):
                    files={}
                    for i,value in enumerate(req.images):
                        raw,suffix=decode_image(value)
                        files[str(i)]=work/f"{i}.{suffix}"
                        files[str(i)].write_bytes(raw)
                    for i,value in enumerate(req.audios):
                        audio=work/f"voice{i}.mp3"
                        audio.write_bytes(decode_audio(value))
                        files[f"voice{i}"]=audio
                    def report(msg,_):
                        self.update(key,"running",msg or "通道已就绪")
                    if req.batch:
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
                        return response_data(client.post(root+endpoint,headers=headers,json=body,timeout=300))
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
                            metadata={"__workbench_passthrough":{"aspect_ratio":req.ratio,"resolution":"720p"},
                                      "__workbench_refs":{"reference_image_urls":urls,"reference_video_urls":[],"reference_audio_urls":audio_urls}}))
                        task=receipt(value.get("id") or value.get("task_id"))
                        url=root+"/videos/"+task
                        self.poll(client,headers,url,True)
                        self.update(key,"running","正在下载视频")
                        # Redirects are only enabled for fetching an already generated movie.
                        client.follow_redirects=True
                        production.download(client,url+"/content",headers,path,metered=True)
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
                if req.batch:self.release_links(req.batch,key)
                if gateway:gateway.stop()
            completed=True
            result=("done","已生成",mime,path)
        except Exception as error:
            message="生成中断，请先核对服务商订单，未自动重发" if posted else "准备失败，未提交，请核对接口及参考图"
            if isinstance(error,HTTPException) and not posted and error.status_code==409:
                message="未提交，请核对明琰 API 配置、授权及价格"
            result=("failed",message)
        finally:
            try:
                with self.connect(self.path) as db:
                    db.execute("""UPDATE canvas_model_jobs SET state=?,estimate_fen=CASE WHEN ? THEN estimate_fen ELSE 0 END
                            WHERE id=?""",("done" if completed else "check" if posted else "not_sent",posted,key))
            finally:
                self.update(key,*result)
                self.slots.release()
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
            state=str(data.get("status") or data.get("state") or "").lower()
            if (video and state=="completed") or (not video and data.get("is_final") and state=="success"):return data
            if state in ("failed","error","cancelled","canceled") or not video and data.get("is_final"):raise ValueError()
            time.sleep(5)
        raise TimeoutError()
