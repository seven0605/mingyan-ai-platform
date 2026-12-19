import json
from pathlib import Path
import sqlite3
import httpx
from fastapi.testclient import TestClient
from server.tests.owner import owner_headers
from server.tests.legacy_boards import create_fixture_app
from server.asset_tunnel import TemporaryAssetTunnel
from server.tests.test_api import FakeAssetTunnel
from server.tests.test_longform import Store, configure
from server.tests.test_asset_automation import AssetsModel, image_config
from server.tests.test_quick_draft import DirectModel
from server.tests.test_director_boards import BoardModel, start, finish, step, LIB
from server.tests.test_local_export import synthetic_media
from server.tests.test_one_click_video import seed_video, request


class Service(DirectModel):
    def __init__(self, media):
        super().__init__()
        self.video = (media / "red.mp4").read_bytes()
        self.assets = AssetsModel()
        self.director = BoardModel()
        self.created = []
        self.timeout = False

    def respond(self, req):
        path = req.url.path
        if path == "/v1/models" and req.url.host=="images.example.invalid":
            return self.assets.respond(req)
        if path == "/v1/models":
            return httpx.Response(200, json={"data":[{"id":"user-video"}]})
        if path == "/v1/videos":
            self.created.append(json.loads(req.content))
            if self.timeout:
                raise httpx.ReadTimeout("test", request=req)
            return httpx.Response(200, json={"task_id":str(len(self.created))})
        if path.endswith("/content"):
            return httpx.Response(200, content=self.video, headers={"Content-Type":"video/mp4"})
        if path.startswith("/v1/videos/"):
            return httpx.Response(200,json={"status":"completed"})
        if path.endswith("/chat/completions") and "七维描述" in req.content.decode():
            return self.director.respond(req)
        if path.endswith("/chat/completions") and "assignments" in req.content.decode():
            return super().respond(req)
        return self.assets.respond(req)


def app(path, service, limit=50000, real_gateway=False, tunnel=None):
    (path / "video-catalog.json").write_text(json.dumps(dict(limitFen=limit,models=[dict(
        baseUrl="https://video.invalid/v1",model="user-video",template="苏沐 H8",
        minSeconds=4,maxSeconds=45,maxImages=45,perClipFen=550,perSecondFen=0)])), encoding="utf-8")
    return create_fixture_app(data_dir=path,static_dir=Path('/missing'),credential_store=Store(),
        model_transport=httpx.MockTransport(service.respond),asset_tunnel_service=TemporaryAssetTunnel(path) if real_gateway else (tunnel or FakeAssetTunnel()))


def video(client):
    assert client.put('/api/settings/video-model', headers=owner_headers(client),json=dict(baseUrl="https://video.invalid/v1",
        model="user-video",apiKey="test-only",concurrency=1)).is_success
    assert client.put('/api/settings/video-backend', headers=owner_headers(client),json=dict(activeBackend="api")).is_success


def director_candidate(c,base,service):
    # Only the mock provider needs examples of the response structure.
    boards = c.get(base+"/storyboards/semantic-preview?aspectRatio=9:16").json()["boards"]
    for board in boards:
        for group in board["groups"]:
            group["videoPrompt"]=f"来信第{group['index']}镜，推近信封边缘。"
    service.director.boards = {board["episodeNumber"]:board for board in boards}
    skill=next(x for x in c.get(LIB).json() if x["id"]=="h8")
    run=start(c,base,skill,list(service.director.boards))
    return finish(c,base,run)


def test_film_from_source_through_local_export(tmp_path,synthetic_media):
    service=Service(synthetic_media)
    with TestClient(app(tmp_path, service)) as c:
        configure(c)
        image_config(c)
        video(c)
        pid=c.post("/api/projects",json={"name":"试拍"}).json()["id"]
        base="/api/projects/"+pid
        src=c.put(base+"/source",json={"title":"来信","content":"第一章 来信\n值班员在站台查看信件。"}).json()
        options=dict(sourceUpdatedAt=src["updatedAt"],acceptCharges=True,textFen=200,imageFen=100,kind="script")
        assert c.post(base+"/film",json=dict(options,scriptOnly=True)).is_success
        state=c.get(base+"/film").json()
        assert state["status"]=="paused" and "导演 Skill" in state["message"]
        assert c.get(base+"/storyboards").json()==[]
        assert not service.created and not service.assets.submissions and not service.director.shots
        assert c.post(base+"/film",json=options).status_code==409
        run=director_candidate(c,base,service)
        assert c.get(base+"/film/boards").json()["candidate"]==dict(done=4,total=4)
        assert c.post(base+"/film",json=options).status_code==409
        assert not service.created and not service.assets.submissions
        adopted=step(c,base,run,"adopt").json()
        options["boardToken"]=c.get(base+"/film/boards").json()["token"]
        assert options["boardToken"]
        assert c.post(base+"/film",json=dict(options,boardToken="stale")).status_code==409
        assert c.post(base+"/film",json=options).is_success
        state=c.get(base+"/film").json()
        assert c.get(base+"/storyboards").json()==adopted
        assert state["status"]=="completed",state
        assert c.get(base+"/screenplay").json()["approvalBasis"]=="automatic"
        assert [x["seconds"] for x in service.created]==[45,15]
        summary=c.get(base+"/source-summary").json()
        assert summary=={k:src[k] for k in ("title","charCount","updatedAt")}
        task=next(t for t in c.get(base+"/tasks").json() if t["type"]=="video")
        route="/video-takes/"+task["id"]
        take=c.get(base+route).json()
        assert take["prompt"] in [x["prompt"] for x in service.created]
        assert take["references"] and set(take["references"][0])=={"assetId","name","imageId","role"}
        assert c.get("/api/projects/other"+route).status_code==404
        assert len(service.assets.submissions)>0
        sent="\n".join(payload["prompt"] for payload in service.created)
        assert all(sent.count(group["videoPrompt"])==1 for group in adopted[0]["groups"])
        for payload in service.created:
            assert "【参考素材绑定】" in payload["prompt"] and "来信第" in payload["prompt"]
            refs=payload["metadata"]["__workbench_refs"]["reference_image_urls"]
            assert refs and payload["prompt"].count("@图片")==len(refs)
            assert payload["metadata"]["__workbench_passthrough"]==dict(aspect_ratio="9:16",resolution="720p")
        assert c.get(base+"/exports").json()[0]["status"]=="completed"
        assert c.get("/api/settings/video-catalog", headers=owner_headers(c)).json()["reservedFen"]>1100
        assert c.post(base+"/film",json=options).is_success
        assert len(service.created)==2
        assert c.get("/api/projects/other/film").json() is None


def test_batch_ignores_legacy_cost_cap(tmp_path,synthetic_media):
    service=Service(synthetic_media)
    with TestClient(app(tmp_path,service,800)) as c:
        base, plan, *_ = seed_video(c,tmp_path,1)
        video(c)
        r=c.post(base+"/video-plan/queue",json=request(plan))
        assert r.is_success,r.text
        assert service.created and c.get("/api/settings/video-catalog", headers=owner_headers(c)).json()["reservedFen"]>800


class VideoClock:
    def __init__(self):
        self.elapsed = 0

    def monotonic(self):
        return self.elapsed

    def sleep(self, seconds):
        self.elapsed += seconds

    def __getattr__(self, name):
        import time
        return getattr(time, name)


def test_uncertain_request_is_not_reposted(tmp_path,synthetic_media,monkeypatch):
    from server import app as api
    clock = VideoClock()
    monkeypatch.setattr(api, 'time', clock)
    service=Service(synthetic_media)
    service.timeout=True
    with TestClient(app(tmp_path,service)) as c:
        base, plan, *_ = seed_video(c,tmp_path,1)
        video(c)
        job=c.post(base+"/video-plan/queue",json=request(plan,testClipCount=1)).json()[0]
        r=c.post(base+"/tasks/"+job["id"]+"/retry")
        assert r.status_code==409 and "未知" in r.text,r.text
        assert len(service.created)==1
        assert clock.elapsed == 5 * 60


def test_delayed_receipt_and_poll_outage_keep_assets_available(tmp_path, synthetic_media, monkeypatch):
    from server import app as api
    tunnel = FakeAssetTunnel()
    service = Service(synthetic_media)
    handle = service.respond
    polls = []
    clock = VideoClock()
    monkeypatch.setattr(api, 'time', clock)
    def simulate(req):
        if req.url.path == '/v1/videos':
            assert tunnel.running
            assert req.extensions['timeout']['read'] == 300
            clock.sleep(299)
            assert tunnel.running
        elif req.url.path == '/v1/videos/1':
            assert tunnel.running
            polls.append(req.method)
            if len(polls) == 4:
                # The receipt wait does not eat into the 45-minute render window.
                assert req.extensions['timeout']['read'] == 281
                clock.sleep(280)
                assert tunnel.running
                return handle(req)
            assert req.extensions['timeout']['read'] == 2400
            if len(polls) == 1:
                raise httpx.ReadTimeout('transient outage', request=req)
            if len(polls) == 2:
                return httpx.Response(503)
            clock.sleep(2399)
            assert tunnel.running
            return httpx.Response(200, json={"status": "running"})
        return handle(req)
    service.respond = simulate
    with TestClient(app(tmp_path, service, tunnel=tunnel)) as c:
        base, plan, *_ = seed_video(c,tmp_path,1)
        video(c)
        response = c.post(base+'/video-plan/queue',json=request(plan,testClipCount=1))
        assert response.is_success
        assert len(service.created) == 1 and polls == ['GET'] * 4
        assert clock.elapsed == 299 + (45 * 60 - 1)
        assert not tunnel.running
        with sqlite3.connect(tmp_path/'mingyan.sqlite3') as db:
            assert db.execute('SELECT status FROM video_generation_jobs').fetchall() == [('completed',)]


def test_preflight_rate_limited_no_generation(tmp_path, synthetic_media, monkeypatch):
    from server.asset_tunnel import TemporaryAssetTunnel
    from queue import Queue
    service = Service(synthetic_media)
    waits = []
    monkeypatch.setattr("server.production.sleep", waits.append)
    def rate_limit(tunnel, pid, files):
        assert list(files) == ["probe"]
        lines = Queue()
        lines.put("quick tunnel provisioning failed with status 429")
        return tunnel._wait_for_public_url(lines)
    monkeypatch.setattr(TemporaryAssetTunnel, "cloudflared_path", lambda self: Path("/fake"))
    monkeypatch.setattr(TemporaryAssetTunnel, "start", rate_limit)
    with TestClient(app(tmp_path, service, real_gateway=True)) as c:
        video(c)
        base = "/api/projects/" + c.post("/api/projects",json={"name":"测试"}).json()["id"]
        src = c.put(base+"/source", json={"title":"来信","content":"远处传来汽笛声。"}).json()
        r = c.post(base+"/film",json=dict(sourceUpdatedAt=src["updatedAt"],acceptCharges=True,textFen=1,imageFen=1))
        assert r.is_success
        state = c.get(base+"/film").json()
        assert waits == [80, 155, 310, 550]
        assert state["status"] == "paused" and "429" in state["message"]
        assert not service.created and not service.assets.submissions
        assert c.get("/api/settings/video-catalog", headers=owner_headers(c)).json()["reservedFen"] == 0


def test_dedicated_gateway_rotates_urls_and_rejects_other_project(tmp_path, monkeypatch):
    from server.asset_tunnel import TemporaryAssetTunnel
    from types import SimpleNamespace
    import pytest
    gateway = TemporaryAssetTunnel(tmp_path)
    gateway._project_id = "first"
    gateway._public_url = "https://synthetic.invalid"
    monkeypatch.setattr(gateway, "status", lambda: SimpleNamespace(running=True))
    pixel = tmp_path / "pixel.png"
    pixel.write_bytes(b"synthetic")
    a = gateway.publish("first", {"one":pixel})
    with pytest.raises(RuntimeError):
        gateway.publish("other", {"one":pixel})
    b = gateway.publish("first", {"two":pixel})
    assert a["one"] != b["two"] and "one" not in gateway._route_keys


def test_skill_body_reaches_happywan_without_rewriting_or_duplicate_dialogue(tmp_path,synthetic_media):
    service=Service(synthetic_media)
    with TestClient(app(tmp_path,service)) as c:
        base, _, *_ = seed_video(c,tmp_path,1)
        video(c)
        with sqlite3.connect(tmp_path/"mingyan.sqlite3") as db:
            payload=json.loads(db.execute("SELECT payload FROM project_storyboards").fetchone()[0])
            payload["directorSkill"]=dict(id="user-1",name="雨巷",version="one",builtin=False)
            prompts=[]
            for g in payload["groups"]:
                g["videoPrompt"]=f"雨巷镜头{g['index']}：从雨滴焦点切换到信封边缘。\n只听车站钟声。"
                prompts.append(g["videoPrompt"])
            db.execute("UPDATE project_storyboards SET payload=?",(json.dumps(payload),))
        plan=c.get(base+"/video-plan").json()
        assert all(body in item["prompt"] for item, body in zip(plan["items"], prompts, strict=True))
        queued=c.post(base+"/video-plan/queue",json=request(plan))
        assert queued.is_success,queued.text
        assert [x["seconds"] for x in service.created]==[45,15]
        sent="\n".join(x["prompt"] for x in service.created)
        assert all(sent.count(prompt)==1 for prompt in prompts)
        assert "@图片1" in sent and "真人电影自然写实" not in sent and "全片 15–30 秒" in sent

def test_archived_board_video_prompt_compatibility(tmp_path,synthetic_media):
    service=Service(synthetic_media)
    with TestClient(app(tmp_path,service)) as c:
        base, plan, *_ = seed_video(c,tmp_path,1)
        video(c)
        assert c.post(base+"/video-plan/queue",json=request(plan)).is_success
        assert len(service.created)==2
        for payload in service.created:
            assert "【分镜设计】" in payload["prompt"] and "不自发光" in payload["prompt"]


def test_long_video_keeps_polling_one_receipt_and_stops_at_limit(tmp_path,synthetic_media,monkeypatch):
    from server import app as api
    clock=VideoClock()
    monkeypatch.setattr(api,'time',clock)
    for finish in (True,False):
        root=tmp_path/str(finish)
        root.mkdir()
        service=Service(synthetic_media)
        original=service.respond
        polls=[]
        def delay(req):
            if req.url.path=='/v1/videos/1':
                polls.append(req.method)
                if not finish or len(polls)<=2:
                    clock.sleep(req.extensions['timeout']['read']-1)
                    return httpx.Response(200,json={"status":"running"})
            return original(req)
        service.respond=delay
        with TestClient(app(root,service)) as c:
            base,plan,*_=seed_video(c,root,1)
            video(c)
            response=c.post(base+'/video-plan/queue',json=request(plan,testClipCount=1))
            assert response.is_success
            assert len(service.created)==1
            assert polls==['GET']*(3 if finish else 6)
            with sqlite3.connect(root/'mingyan.sqlite3') as db:
                assert db.execute('SELECT status,provider_task_id FROM video_generation_jobs').fetchone()==(
                    'completed' if finish else 'interrupted','1')
                assert db.execute('SELECT attempts,pending FROM api_video_requests').fetchone()==(1,0)
