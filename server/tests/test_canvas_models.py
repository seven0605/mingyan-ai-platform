"""Only ephemeral loopback ports and mock provider transports."""
import base64
import time
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient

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
        assert c.get("/api/settings/video-catalog").json()["reservedFen"]==550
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
                      dict(ratio="1:1"),dict(images=[IMAGE]*46),dict(version="old"),dict(expectedFen=20),{}):
            assert send(origin,"submit",{**payload,**patch}).status_code in (409,422)
        assert not service.created and c.get("/api/settings/video-catalog").json()["reservedFen"]==0


def test_seconds_pricing_and_changed_quote(tmp_path,synthetic_media,monkeypatch):
    import json
    monkeypatch.setattr(creative_canvas,"PORTS",{"studio":0,"classic":0})
    service=SharedService(synthetic_media)
    with TestClient(app(tmp_path,service,limit=800)) as c:
        ready(c)
        origin=open_editor(c,"studio")
        old=request(origin,"video")
        catalog=tmp_path/"video-catalog.json"
        prices=json.loads(catalog.read_text())
        prices["models"][0].update(perClipFen=0,perSecondFen=17)
        catalog.write_text(json.dumps(prices))
        assert send(origin,"submit",old).status_code==409
        payload=dict(request(origin,"video"),seconds=45,expectedFen=765)
        assert send(origin,"submit",payload).status_code==202
        for _ in range(100):
            state=send(origin,"status",dict(id=payload["id"])).json()["state"]
            if state!="running":break
            time.sleep(.025)
        assert state=="done"
        assert len(service.created)==1 and service.created[0]["seconds"]==45
        assert c.get("/api/settings/video-catalog").json()["reservedFen"]==765
        assert send(origin,"submit",dict(payload,id=str(uuid4()))).status_code==409
        assert len(service.created)==1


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
