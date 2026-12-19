import hashlib
import json
from uuid import uuid4

import httpx
import pytest

from server.hosted_assets import resolve


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def setup(root,base):
    (root/"asset-library.json").write_text(json.dumps(dict(origin=base,workbench=base+"/work",prefix="/media/")))


def test_project_hosted_assets(tmp_path):
    pid = str(uuid4())
    pic, sound = tmp_path / "i.png", tmp_path / "a.mp3"
    pic.write_bytes(b"source")
    sound.write_bytes(b"audio")
    base = "https://example.org"
    image = base + "/media/" + sha(b"image") + ".jpg"
    audio = base + "/media/" + sha(b"audio") + ".mp3"
    config = tmp_path / "asset-links" / (pid + ".json")
    config.parent.mkdir()
    data = {sha(b"source"):dict(url=image, size=5, sha256=sha(b"image")), sha(b"audio"):audio}
    def save():
        config.write_text(json.dumps(dict(project=pid, links=data)))
    seen = []
    def handle(req):
        assert req.method == "GET" and "authorization" not in req.headers
        seen.append(str(req.url))
        return httpx.Response(200, content=b"image" if str(req.url)==image else b"audio")
    def get(origin=base):
        return resolve(tmp_path, pid, origin, {"a":pic,"b":sound,"c":pic}, transport=httpx.MockTransport(handle))
    assert get() is None
    setup(tmp_path,base)
    save()
    with pytest.raises(RuntimeError):
        get("https://another.example")
    assert not seen
    assert get() == dict(a=image,b=audio,c=image)
    assert sorted(seen)==sorted([image,audio])
    data[sha(b"audio")]=data[sha(b"source")]
    save()
    with pytest.raises(RuntimeError):
        get()
    pic.write_bytes(b"changed")
    with pytest.raises(RuntimeError):
        get()


@pytest.mark.parametrize("status", [200,302])
def test_invalid_hosted_file_not_used(tmp_path, status):
    pid = str(uuid4())
    path = tmp_path / "i.jpg"
    path.write_bytes(b"source")
    base = "https://example.org"
    digest = sha(b"source")
    config = tmp_path / "asset-links" / (pid + ".json")
    config.parent.mkdir()
    setup(tmp_path,base)
    url = base + "/media/" + digest + ".jpg"
    config.write_text(json.dumps(dict(project=pid,links={digest:url})))
    def handle(req):
        assert str(req.url)==url
        return httpx.Response(status, content=b"spoof!",headers={"location":"https://elsewhere.example"})
    with pytest.raises(RuntimeError) as err:
        resolve(tmp_path,pid,base,{"file":path},transport=httpx.MockTransport(handle))
    assert digest not in str(err.value)


from fastapi.testclient import TestClient
from server.tests.owner import owner_headers
from server.tests.test_prepared_film import app, video, Service, bundle, synthetic_media
import io
import zipfile


def test_provider_only_and_refund_reissue(tmp_path,synthetic_media):
    source={}
    class Library(Service):
        def respond(self, req):
            if req.url.path.startswith("/media/"):
                assert req.method=="GET" and "authorization" not in req.headers
                return httpx.Response(200,content=source[str(req.url)])
            if req.url.path=="/v1/videos/1":
                return httpx.Response(200,json={"status":"failed","error":"mock failure"})
            return super().respond(req)
    service=Library(synthetic_media)
    base="https://video.invalid"
    setup(tmp_path,base)
    with TestClient(app(tmp_path, service, real_gateway=True)) as c:
        video(c)
        path="/api/projects/"+c.post("/api/projects",json={"name":"测试"}).json()["id"]
        route=path+"/film/prepared"
        links=path+"/hosted-assets"
        assert c.post(path+"/asset-tunnel", headers=owner_headers(c)).status_code==409
        info=c.post(route+"/import",content=bundle(synthetic_media),headers={"Content-Type":"application/zip"}).json()
        launch=dict(revision=info["revision"],expectedFen=info["expectedFen"],acceptCharges=True)
        assert c.post(route+"/start",json=launch).status_code==409
        assert not service.created and len(c.get(links, headers=owner_headers(c)).json()["missing"])==3
        with zipfile.ZipFile(io.BytesIO(c.get(links+"/missing", headers=owner_headers(c)).content)) as z:
            assert len(z.namelist())==3
            for name in z.namelist():
                assert not name.endswith(".mp4")
                source[base+"/media/"+name]=z.read(name)
        assert c.post(links, headers=owner_headers(c),json=dict(urls=list(source))).json()=={"count":3}
        assert not c.get(links, headers=owner_headers(c)).json()["missing"]
        assert c.post(route+"/start",json=launch).is_success
        assert len(service.created)==2
        assert all(url in source for body in service.created for refs in body["metadata"]["__workbench_refs"].values() for url in refs)
        jobs=c.get(route).json()["jobs"]
        failed=jobs["e1-g2"]
        assert failed["status"]=="failed"
        reissue=dict(batch=c.get(route).json()["batch"],confirmedRefunds={"e1-g2":failed["receiptHash"]},
                     expectedFen=failed["estimateFen"],acceptCharges=True)
        assert c.post(route+"/reissue",json={**reissue,"expectedFen":1}).status_code==409
        assert c.post(route+"/reissue",json={**reissue,"confirmedRefunds":{"e1-g3":failed["receiptHash"]}}).status_code==409
        assert c.post(route+"/reissue",json=reissue).is_success
        assert c.post(route+"/reissue",json=reissue).status_code==409
        assert len(service.created)==3 and service.created[2]==service.created[0]
        assert c.get(path+"/exports").json()[0]["status"]=="completed"


def test_library_isolated_canvas_and_missing(tmp_path,synthetic_media,monkeypatch):
    import time
    from server import creative_canvas, hosted_assets
    from server.tests.test_canvas_models import PNG, open_editor, send, request
    monkeypatch.setattr(creative_canvas,"PORTS",{"studio":0,"classic":0})
    base="https://video.invalid"
    url=base+"/media/"+sha(PNG)+".png"
    class Library(Service):
        def respond(self,req):
            if str(req.url)==url:
                assert req.method=="GET" and "authorization" not in req.headers
                return httpx.Response(200,content=PNG)
            return super().respond(req)
    setup(tmp_path,base)
    service=Library(synthetic_media)
    p=tmp_path/"clip.png"
    p.write_bytes(PNG)
    with TestClient(app(tmp_path,service,real_gateway=True)) as c:
        video(c)
        editor=open_editor(c,"studio")
        for scope in [str(uuid4()),"canvas"]:
            hosted_assets.bind(tmp_path,scope,base,{"a":p},[url],transport=httpx.MockTransport(service.respond))
            payload=request(editor,"video")
            payload["batch"]="b"*32
            assert send(editor,"submit",payload).status_code==202
            for _ in range(100):
                state=send(editor,"status",{"id":payload["id"]}).json()
                if state["state"]!="running":break
                time.sleep(.02)
            if scope=="canvas":
                assert state["state"]=="done"
                assert service.created[0]["metadata"]["__workbench_refs"]["reference_image_urls"]==[url]
            else:
                assert state["state"]=="failed" and "素材库" in state["message"]
                assert not service.created


def test_library_rejects_wrong_host_and_ambiguous_match(tmp_path,monkeypatch):
    from server import hosted_assets
    base="https://example.org"
    setup(tmp_path,base)
    files={k:tmp_path/k for k in ["a.png","b.png"]}
    for name,path in files.items():
        path.write_bytes(name.encode())
    seen=[]
    def mock(req):
        seen.append(req.url)
        return httpx.Response(200,content=b"converted")
    monkeypatch.setattr(hosted_assets,"thumbnail",lambda b:bytes(32))
    url=base+"/media/"+sha(b"converted")+".jpg"
    for bad in [url+"?sig=1",url.replace("example.org","other.example"),url]:
        with pytest.raises(RuntimeError):
            hosted_assets.bind(tmp_path,str(uuid4()),base,files,[bad],transport=httpx.MockTransport(mock))
    assert len(seen)==1 and not (tmp_path/"asset-links").exists()


def test_default_desktop_refuses_missing_or_removed_library_without_reserving(tmp_path, synthetic_media, monkeypatch):
    """No implicit sharing when the library configuration is missing or withdrawn."""
    import sqlite3
    from server import creative_canvas
    from server.tests.legacy_boards import create_fixture_app
    from server.asset_tunnel import TemporaryAssetTunnel
    from server.tests.test_longform import Store
    from server.tests.test_canvas_models import open_editor, send, request as canvas_request
    from server.tests.test_one_click_video import seed_video, VideoModel, request

    def unexpected_tunnel(*_):
        raise AssertionError("desktop should not construct a temporary tunnel")
    monkeypatch.setattr(TemporaryAssetTunnel, "__init__", unexpected_tunnel)
    monkeypatch.setattr(creative_canvas, "PORTS", {"studio": 0, "classic": 0})
    catalog = dict(limitFen=50000, models=[dict(
        baseUrl="https://video.invalid/v1", model="user-video", template="苏沐 H8",
        minSeconds=4, maxSeconds=45, maxImages=45, perClipFen=550, perSecondFen=0)])
    (tmp_path / "video-catalog.json").write_text(json.dumps(catalog), encoding="utf-8")
    model = VideoModel(tmp_path)
    api = create_fixture_app(data_dir=tmp_path, credential_store=Store(), model_transport=httpx.MockTransport(model.respond))
    with TestClient(api) as c:
        prefix, plan, *_ = seed_video(c, tmp_path, 1)
        video(c)
        before = list(model.network)
        assert c.get("/api/runtime/media").json() == {"provider":"asset-library", "installed":False}
        assert c.post(prefix+"/asset-tunnel", headers=owner_headers(c)).status_code == 409
        editor = open_editor(c, "studio")
        payload = canvas_request(editor, "video")
        original = tmp_path / "generated" / prefix.rsplit("/", 1)[1] / "prepared"
        headers = {"Content-Type":"application/zip"}
        assert c.post(prefix+"/film/prepared/import", content=bundle(synthetic_media), headers=headers).status_code == 409
        assert not original.exists()
        prepared_id = c.post("/api/projects",json={"name":"空白自备项目"}).json()["id"]
        path = f"/api/projects/{prepared_id}/film/prepared"
        assert c.post(path+"/import", content=bundle(synthetic_media,bad=True), headers=headers).status_code == 409
        assert not (tmp_path / "generated" / prepared_id / "prepared").exists()
        result = c.post(path+"/import", content=bundle(synthetic_media), headers=headers)
        assert result.is_success, result.text
        info = result.json()
        assert info["libraryOnly"]
        launch = dict(revision=info["revision"], expectedFen=info["expectedFen"], acceptCharges=True)
        src = c.get(prefix+"/source").json()
        film = dict(sourceUpdatedAt=src["updatedAt"], acceptCharges=True, textFen=1, imageFen=1)
        for condition in ("absent", "other", "removed"):
            if condition == "other":
                setup(tmp_path, "https://other.invalid")
            if condition == "removed":
                setup(tmp_path, "https://video.invalid")
                assert c.get("/api/runtime/media").json()["installed"]
                (tmp_path / "asset-library.json").unlink()
            assert not c.get("/api/runtime/media").json()["installed"]
            for result in (c.post(prefix+"/film", json=film), c.post(prefix+"/video-plan/queue",json=request(plan)),
                           c.post(path+"/start", json=launch), send(editor, "submit", payload)):
                assert result.status_code == 409 and "素材库" in result.text, result.text
        assert model.network == before
        assert c.get("/api/settings/video-catalog", headers=owner_headers(c)).json()["reservedFen"] == 0
        with sqlite3.connect(tmp_path/"mingyan.sqlite3") as db:
            for table in ("canvas_model_jobs", "api_video_requests", "video_generation_jobs", "film_runs"):
                assert not db.execute(f"SELECT 1 FROM {table}").fetchall()


@pytest.mark.parametrize("edition",["studio","classic"])
def test_canvas_reuses_active_project_without_operator(tmp_path,synthetic_media,monkeypatch,edition):
    import base64, sqlite3, time
    from server import creative_canvas, hosted_assets
    from server.tests.test_canvas_models import PNG, IMAGE, open_editor, send, request
    monkeypatch.setattr(creative_canvas,"PORTS",{"studio":0,"classic":0})
    base="https://video.invalid"
    url=base+"/media/"+sha(PNG)+".png"
    calls=[]
    class Library(Service):
        def respond(self,req):
            if str(req.url)==url:
                assert req.method=="GET" and "authorization" not in req.headers
                calls.append(req.url)
                return httpx.Response(200,content=PNG if not stale else b"wrong")
            return super().respond(req)
    setup(tmp_path,base)
    service=Library(synthetic_media)
    stale=False
    with TestClient(app(tmp_path,service,real_gateway=True)) as c:
        video(c)
        pid=c.post("/api/projects",json={"name":"已入库项目"}).json()["id"]
        hosted_assets.save_links(tmp_path,pid,{sha(PNG):url})
        assert c.get(f"/api/projects/{pid}/hosted-assets").status_code==403
        editor=open_editor(c,edition)
        data=request(editor,"video")
        data["images"]=[IMAGE]*10
        refs={k:data[k] for k in ("images","version")}
        assert send(editor,"references",{**refs,"project":pid}).status_code==422
        bad=send(editor,"references",{**refs,"images":[IMAGE,"data:image/png;base64,"+base64.b64encode(PNG+b"1").decode()]})
        assert bad.status_code==409 and "参考图 2" in bad.text and "管理员" not in bad.text
        assert not calls
        stale=True
        assert send(editor,"references",refs).status_code==409
        stale=False
        check=send(editor,"references",refs)
        assert check.status_code==200 and "10 张图" in check.text and url not in check.text and pid not in check.text
        assert not service.created and len(calls)==2
        with sqlite3.connect(tmp_path/"mingyan.sqlite3") as db:
            assert db.execute("SELECT COUNT(*) FROM canvas_model_jobs").fetchone()==(0,)
        assert send(editor,"submit",data).status_code==202
        for _ in range(180):
            state=send(editor,"status",{"id":data["id"]}).json()
            if state["state"]!="running":break
            time.sleep(.03)
        assert state["state"]=="done",state
        assert len(service.created)==1 and len(calls)==3
        assert service.created[0]["metadata"]["__workbench_refs"]["reference_image_urls"]==[url]*10
        assert send(editor,"submit",data).status_code==409
        assert len(service.created)==1 and not (tmp_path/"asset-links/canvas.json").exists()
        assert c.delete("/api/projects/"+pid).is_success
        assert send(editor,"references",refs).status_code==409
        assert len(calls)==3


def test_canvas_verifies_project_image_receipt_without_new_order(tmp_path,monkeypatch):
    from server import creative_canvas, project_references
    from server.tests.test_project_references import Provider, setup_plan
    from server.tests.test_canvas_models import IMAGE, open_editor, send, request
    monkeypatch.setattr(creative_canvas,"PORTS",{"studio":0,"classic":0})
    setup(tmp_path,"https://video.invalid")
    model=Provider(tmp_path)
    monkeypatch.setattr(project_references,"public_image",lambda url,key:url==model.url)
    with TestClient(app(tmp_path,model)) as c:
        prefix,revision=setup_plan(c,tmp_path)
        route=prefix+"/reference-preparation"
        params=dict(source="plan",revision=revision)
        params["version"]=c.get(route,params=params).json()["version"]
        assert c.post(route+"/prepare",params=params).json()=={"count":1}
        editor=open_editor(c,"studio")
        refs=dict(images=[IMAGE],version=request(editor,"video")["version"])
        result=send(editor,"references",refs)
        assert result.status_code==200,result.text
        assert model.url not in result.text and "fixture" not in result.text
        assert not (tmp_path/"asset-links/canvas.json").exists()
