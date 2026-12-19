"""Only ephemeral loopback ports and mock provider transports."""
import base64
import time
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from server.tests.owner import owner_headers

from server import creative_canvas
from server.tests.test_film_h8 import Service, app, video, configure, image_config, synthetic_media
from server.tests.test_asset_automation import PNG

IMAGE="data:image/png;base64,"+base64.b64encode(PNG).decode()


class SharedService(Service):
    def respond(self,req):
        if req.url.path.endswith("/chat/completions"):
            return httpx.Response(200,json={"choices":[{"message":{"content":"测试文本"}}]})
        return super().respond(req)


def ready(client):
    video(client)
    configure(client)
    image_config(client)


def open_editor(client,edition):
    return client.get("/api/creative-canvas/"+edition).json()["url"].removesuffix("/canvas")


def send(origin,action,data,**headers):
    return httpx.post(origin+"/bridge/models/"+action,json=data,trust_env=False,
                      headers={"Origin":origin,"X-Mingyan-Canvas":"1",**headers})


def request(origin,kind):
    cfg=send(origin,"config",dict(kind=kind))
    assert cfg.status_code==200 and "test-only" not in cfg.text and "baseUrl" not in cfg.text
    return dict(id=str(uuid4()),kind=kind,prompt="镜头缓慢推进，窗外细雨。",version=cfg.json()["version"],
                seconds=5 if kind=="video" else 0,expectedFen=550 if kind=="video" else 0,ratio="9:16",images=[IMAGE])


@pytest.mark.parametrize("edition",["studio","classic"])
def test_shared_models(tmp_path,synthetic_media,monkeypatch,edition):
    monkeypatch.setattr(creative_canvas,"PORTS",{"studio":0,"classic":0})
    service=SharedService(synthetic_media)
    with TestClient(app(tmp_path,service)) as c:
        ready(c)
        origin=open_editor(c,edition)
        other=open_editor(c,"classic" if edition=="studio" else "studio")
        for kind in ("image","text","video"):
            payload=request(origin,kind)
            if kind=="video":
                payload["audios"]=["data:audio/mpeg;base64,"+base64.b64encode(bytes([255,251,144,i])+bytes(414)).decode() for i in range(3)]
            ticket={"id":payload["id"]}
            response=send(origin,"submit",payload)
            assert response.status_code==202,response.text
            assert send(origin,"submit",payload).status_code==409
            assert send(other,"result",ticket).status_code==404
            for _ in range(80):
                state=send(origin,"status",ticket).json()
                if state["state"]!="running":break
                time.sleep(.025)
            assert state["state"]=="done",state
            raw=send(origin,"result",ticket)
            assert raw.content==dict(text="测试文本".encode(),image=PNG,video=service.video)[kind]
        assert len(service.created)==1 and service.created[0]["prompt"]==payload["prompt"]
        refs=service.created[0]["metadata"]["__workbench_refs"]
        assert len(refs["reference_image_urls"])==1
        assert len(set(refs["reference_audio_urls"]))==3
        assert c.get("/api/settings/video-catalog", headers=owner_headers(c)).json()["reservedFen"]==550
        assert c.get("/api/projects").json()==[]


def test_reject_foreign_changed_and_unpriced_requests(tmp_path,synthetic_media,monkeypatch):
    monkeypatch.setattr(creative_canvas,"PORTS",{"studio":0,"classic":0})
    service=SharedService(synthetic_media)
    with TestClient(app(tmp_path,service,limit=1)) as c:
        ready(c)
        origin=open_editor(c,"studio")
        payload=request(origin,"video")
        assert send(origin,"submit",payload,Origin="https://other.invalid").status_code==403
        for patch in (dict(baseUrl="https://other.invalid"),dict(images=["file:///invalid"]),dict(seconds=46),
                      dict(ratio="1:1"),dict(images=[IMAGE]*46),dict(version="old"),dict(expectedFen=20)):
            assert send(origin,"submit",{**payload,**patch}).status_code in (409,422)
        assert not service.created and c.get("/api/settings/video-catalog", headers=owner_headers(c)).json()["reservedFen"]==0


def test_seconds_pricing_and_changed_quote(tmp_path,synthetic_media,monkeypatch):
    import json
    monkeypatch.setattr(creative_canvas,"PORTS",{"studio":0,"classic":0})
    service=SharedService(synthetic_media)
    with TestClient(app(tmp_path,service,limit=800)) as c:
        ready(c)
        origin=open_editor(c,"studio")
        old=request(origin,"video")
        catalog=tmp_path/"video-catalog.json"
        prices=json.loads(catalog.read_text(encoding='utf-8'))
        prices["models"][0].update(perClipFen=0,perSecondFen=17)
        catalog.write_text(json.dumps(prices), encoding='utf-8')
        assert send(origin,"submit",old).status_code==409
        payload=dict(request(origin,"video"),seconds=45,expectedFen=765)
        assert send(origin,"submit",payload).status_code==202
        for _ in range(100):
            state=send(origin,"status",dict(id=payload["id"])).json()["state"]
            if state!="running":break
            time.sleep(.025)
        assert state=="done"
        assert len(service.created)==1 and service.created[0]["seconds"]==45
        assert c.get("/api/settings/video-catalog", headers=owner_headers(c)).json()["reservedFen"]==765
        assert send(origin,"submit",payload).status_code==409
        second=dict(payload,id=str(uuid4()))
        assert send(origin,"submit",second).status_code==202
        for _ in range(120):
            state=send(origin,"status",dict(id=second["id"])).json()["state"]
            if state!="running":break
            time.sleep(.025)
        assert state=="done" and len(service.created)==2
        assert c.get("/api/settings/video-catalog", headers=owner_headers(c)).json()["reservedFen"]==1530


def test_scoped_concurrent_routes(tmp_path,monkeypatch):
    from server.asset_tunnel import TemporaryAssetTunnel
    from server.canvas_models import CanvasModels
    from types import SimpleNamespace
    g=TemporaryAssetTunnel(tmp_path)
    def start(batch,files):
        links=g.start_local(batch,files)
        g._public_url=next(iter(links.values())).split("/media/")[0]
        return links
    monkeypatch.setattr(g,"start",start)
    monkeypatch.setattr(g,"status",lambda:SimpleNamespace(running=True))
    c=CanvasModels(tmp_path,None,None,{},None,lambda:g)
    img=tmp_path/"img.png"
    img.write_bytes(PNG)
    first=c.batch_links("batch","a",{"0":img},lambda *_:None)
    second=c.batch_links("batch","b",{"0":img},lambda *_:None)
    assert first!=second
    with pytest.raises(RuntimeError):
        g.attach("other","c",{"0":img})
    assert httpx.get(first["0"],trust_env=False).content==PNG
    c.release_links("batch","a")
    assert httpx.get(first["0"],trust_env=False).status_code==404
    assert httpx.get(second["0"],trust_env=False).content==PNG
    c.release_links("batch","b")
    assert not c.batches and not g._routes


def test_canvas_fetch_completed_video_after_restart_no_post(tmp_path,synthetic_media,monkeypatch):
    import sqlite3
    from hashlib import sha256
    monkeypatch.setattr(creative_canvas,"PORTS",{"studio":0,"classic":0})
    service=SharedService(synthetic_media)
    scope={"nodeScope":"a"*64}
    with TestClient(app(tmp_path,service)) as c:
        ready(c)
        origin=open_editor(c,"studio")
        data={**request(origin,"video"),**scope}
        assert send(origin,"submit",data).status_code==202
        for _ in range(120):
            state=send(origin,"status",{"id":data["id"]}).json()
            if state["state"]!="running":break
            time.sleep(.03)
        assert state["state"]=="done"
        history=send(origin,"video-history",scope)
        item,=history.json()["items"]
        assert item['linked'] and item['local'] and 'receipt' not in history.text
        assert send(origin,"video-history",{"nodeScope":"b"*64}).json()["items"]==[]
        key=item["key"]
        assert len(service.created)==1
    with TestClient(app(tmp_path,service)) as c:
        origin=open_editor(c,"studio")
        other=open_editor(c,"classic")
        recover={**scope,"key":key}
        assert send(other,"recover-video",recover).status_code==404
        assert send(origin,"recover-video",dict(recover,nodeScope="b"*64)).status_code==404
        assert send(origin,"recover-video",dict(recover,receipt="other")).status_code==422
        assert send(origin,"recover-video",recover).content==service.video
        assert send(origin,"result",{"id":data["id"]}).content==service.video
        video(c)  # Fresh fixture store after restart, configured before the legacy receipt.
        legacy=sha256(b"legacy").hexdigest()
        with sqlite3.connect(tmp_path/"mingyan.sqlite3") as db:
            db.execute("""INSERT INTO canvas_model_jobs(id,edition,kind,estimate_fen,state,receipt)
                VALUES(?,'studio','video',420,'done','old-order')""",(legacy,))
        entry=send(origin,"video-history",scope).json()["items"][0]
        assert entry['key']==legacy and not entry["linked"] and not entry["local"]
        response=send(origin,"recover-video",dict(recover,key=legacy))
        assert response.content==service.video,response.text[:160]
        assert send(origin,"video-history",scope).json()['items'][0]['local']
        assert len(service.created)==1


def test_video_parts_reassemble_without_generation(tmp_path,synthetic_media,monkeypatch):
    import sqlite3
    import hashlib
    monkeypatch.setattr(creative_canvas,"PORTS",{"studio":0,"classic":0})
    service=SharedService(synthetic_media)
    with TestClient(app(tmp_path,service)) as c:
        origin=open_editor(c,"studio")
        ticket=str(uuid4())
        key=hashlib.sha256(("studio"+ticket).encode()).hexdigest()
        with sqlite3.connect(tmp_path/"mingyan.sqlite3") as db:
            db.execute("INSERT INTO canvas_model_jobs(id,edition,kind,estimate_fen,state,receipt) VALUES(?,'studio','video',420,'done','old')",(key,))
        directory=tmp_path/"canvas-results"
        directory.mkdir(exist_ok=True)
        raw=bytes(range(256))*7500
        (directory/(key+".mp4")).write_bytes(raw)
        for action,data in (("recover-video",dict(nodeScope="c"*64,key=key)),("result",dict(id=ticket))):
            body=bytearray()
            for _ in range(3):
                part=send(origin,action,dict(data,offset=len(body))).json()
                assert part["offset"]==len(body) and part["total"]==len(raw)
                body.extend(base64.b64decode(part["chunk"],validate=True))
            assert bytes(body)==raw
            assert send(origin,action,dict(data,offset=len(body))).status_code==416
            assert send(origin,action,dict(data,offset=-1)).status_code==422
        assert not service.created


def test_auto_resume_exact_job_after_interruption(tmp_path,synthetic_media,monkeypatch):
    import sqlite3,hashlib,json
    monkeypatch.setattr(creative_canvas,"PORTS",{"studio":0,"classic":0})
    service=SharedService(synthetic_media)
    with TestClient(app(tmp_path,service)) as c:
        ready(c)
        studio=open_editor(c,"studio")
        classic=open_editor(c,"classic")
        ticket=dict(id=str(uuid4()),nodeScope="e"*64)
        key=hashlib.sha256(("studio"+ticket["id"]).encode()).hexdigest()
        directory=tmp_path/"canvas-results"
        directory.mkdir(exist_ok=True)
        (directory/(key+".json")).write_text(json.dumps({"scope":ticket["nodeScope"]}))
        with sqlite3.connect(tmp_path/"mingyan.sqlite3") as db:
            db.execute("INSERT INTO canvas_model_jobs(id,edition,kind,estimate_fen,state,receipt) VALUES(?,'studio','video',550,'check','original')",(key,))
        assert send(studio,"status",dict(ticket,nodeScope="a"*64)).status_code==404
        assert send(classic,"status",ticket).status_code==404
        status=send(studio,"status",ticket)
        assert status.json()["state"]=="done" and "original" not in status.text
        assert send(studio,"status",ticket).json()["state"]=="done"
        assert send(studio,"result",dict(id=ticket['id'])).content==service.video
        assert not service.created
        with sqlite3.connect(tmp_path/"mingyan.sqlite3") as db:
            assert db.execute("SELECT state,estimate_fen FROM canvas_model_jobs WHERE id=?",(key,)).fetchone()==("done",550)


def test_board_matching_and_reuse(tmp_path,synthetic_media,monkeypatch):
    import hashlib
    from server import hosted_assets
    from server.tests.test_hosted_assets import setup
    monkeypatch.setattr(creative_canvas,"PORTS",{"studio":0,"classic":0})
    base="https://video.invalid"
    setup(tmp_path,base)
    sound=bytes([255,251,144,1])+bytes(414)
    audio="data:audio/mpeg;base64,"+base64.b64encode(sound).decode()
    converted=b"verified converted bytes"
    def link(blob,ext):return base+"/media/"+hashlib.sha256(blob).hexdigest()+ext
    pic=link(converted,".jpg")
    mp3=link(sound,".mp3")
    class Provider(SharedService):
        def respond(self,req):
            if str(req.url) in (pic,mp3):
                assert req.method=="GET" and "authorization" not in req.headers
                return httpx.Response(200,content=converted if str(req.url)==pic else sound)
            return super().respond(req)
    service=Provider(synthetic_media)
    monkeypatch.setattr(hosted_assets,"thumbnail",lambda b:bytes(32))
    with TestClient(app(tmp_path,service)) as c:
        ready(c)
        origin=open_editor(c,"studio")
        payload=dict(request(origin,"video"),board="b"*64,audios=[audio])
        check={k:payload[k] for k in ("board","images","audios","version")}
        assert send(origin,"references",check).status_code==409
        assert send(origin,"references",dict(check,links=[pic+"?x=1",mp3])).status_code==409
        matched=send(origin,"references",dict(check,links=[mp3,pic]))
        assert matched.status_code==200,matched.text
        assert "https" not in matched.text
        assert send(origin,"references",check).status_code==200
        assert send(origin,"references",dict(check,board="a"*64)).status_code==409
        assert send(open_editor(c,"classic"),"references",check).status_code==409
        assert not service.created
        assert send(origin,"submit",payload).status_code==202
        for _ in range(100):
            state=send(origin,"status",dict(id=payload["id"])).json()
            if state["state"]!="running":break
            time.sleep(.02)
        assert state["state"]=="done",state
        refs=service.created[0]["metadata"]["__workbench_refs"]
        assert refs["reference_image_urls"]==[pic] and refs["reference_audio_urls"]==[mp3]


def wait_movie(origin, payload):
    for _ in range(150):
        state = send(origin, "status", {k:payload[k] for k in ("id","nodeScope")}).json()
        if state["state"] != "running":
            return state
        time.sleep(.025)
    pytest.fail("movie timeout")


@pytest.mark.parametrize("code,body,reserved", [
    (422, {"error":"private details"}, 0),
    (401, {}, 0),
    (429, {}, 0),
    (400, {"task_id":"existing"}, 550),
    (409, {}, 550),
    (408, {}, 550),
    (502, {}, 550),
    (200, {}, 550),
])
def test_video_submit_response(tmp_path, synthetic_media, monkeypatch, code, body, reserved):
    monkeypatch.setattr(creative_canvas,"PORTS",{"studio":0,"classic":0})
    class Rejected(SharedService):
        def respond(self, req):
            if req.url.path == "/v1/videos":
                self.created.append(1)
                return httpx.Response(code,json=body)
            return super().respond(req)
    service = Rejected(synthetic_media)
    with TestClient(app(tmp_path,service)) as c:
        ready(c)
        origin = open_editor(c,"studio")
        payload = dict(request(origin,"video"),nodeScope="b"*64)
        assert send(origin,"submit",payload).status_code == 202
        state = wait_movie(origin,payload)
        assert state["state"] == "failed" and "private" not in state["message"]
        assert len(service.created) == 1
        assert c.get("/api/settings/video-catalog",headers=owner_headers(c)).json()["reservedFen"] == reserved
        assert ("请勿重复生成" if reserved else "未受理") in state["message"]


def test_same_video_node_two_windows(tmp_path, synthetic_media, monkeypatch):
    from threading import Event
    monkeypatch.setattr(creative_canvas,"PORTS",{"studio":0,"classic":0})
    gate, entered = Event(), Event()
    class Delayed(SharedService):
        def respond(self,req):
            if req.url.path == "/v1/videos":
                entered.set()
                assert gate.wait(8)
            return super().respond(req)
    service = Delayed(synthetic_media)
    with TestClient(app(tmp_path,service)) as c:
        ready(c)
        assert c.put('/api/settings/video-model', headers=owner_headers(c),json=dict(
            baseUrl="https://video.invalid/v1",model="user-video",apiKey="test-only",concurrency=3)).is_success
        origin = open_editor(c,"studio")
        payload = dict(request(origin,"video"),nodeScope="a"*64)
        second = dict(payload,id=str(uuid4()))
        other = dict(payload,id=str(uuid4()),nodeScope="c"*64)
        try:
            assert send(origin,"submit",payload).status_code == 202
            assert entered.wait(4)
            duplicate = send(origin,"submit",second)
            accepted = send(origin,"submit",other)
        finally:
            gate.set()
        assert wait_movie(origin,payload)["state"] == "done"
        assert accepted.status_code == 202 and wait_movie(origin,other)["state"] == "done"
        assert duplicate.status_code == 409 and "此节点" in duplicate.json()["detail"]
        assert len(service.created) == 2
        assert send(origin,"submit",second).status_code == 202
        assert wait_movie(origin,second)["state"] == "done"
        assert len(service.created) == 3

@pytest.mark.parametrize("status,state,expect_success",[("已完成","success",True),("success","failed",False)])
def test_localized_image_status(status,state,expect_success):
    from server.canvas_models import CanvasModels
    def upstream(request):
        assert request.method=="GET"
        return httpx.Response(200,json=dict(status=status,state=state,is_final=True))
    with httpx.Client(transport=httpx.MockTransport(upstream)) as client:
        if expect_success:
            assert CanvasModels.poll(client,{},"https://demo.invalid/status",False)["state"]=="success"
        else:
            with pytest.raises(ValueError):
                CanvasModels.poll(client,{},"https://demo.invalid/status",False)

def test_canvas_queues_overflow_without_dropping_or_repeating(tmp_path):
    import threading
    from types import SimpleNamespace
    from server.canvas_models import CanvasModels
    models=CanvasModels(tmp_path,None,None,{},None,None)
    seen=[]
    released=threading.Event()
    finished=threading.Event()
    def work(key,*args):
        seen.append(key)
        released.wait(3)
        if len(seen)==12:finished.set()
    models.run=work
    with models.queue_lock:
        for i in range(12):
            models.waiting.append((str(i),SimpleNamespace(kind='video'),'',{},'studio',2))
        models._dispatch()
        assert models.worker_count==2 and len(models.waiting)==10
    released.set()
    assert finished.wait(4)
    assert sorted(map(int,seen))==list(range(12))
