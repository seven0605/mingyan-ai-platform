"""Production app routes, handoff without a video account, and archived project compatibility."""
import json
import sqlite3
import httpx
from fastapi.testclient import TestClient
from server.app import create_app
from server.tests.test_longform import Store,configure
from server.tests.test_director_boards import BoardModel,setup,start,step,finish,LIB
from server.tests.legacy_boards import create_fixture_app
from server.tests.test_film_h8 import app, Service, video
from server.tests.test_local_export import synthetic_media


def test_production_script_stops_at_skill_without_video_account_or_legacy_routes(tmp_path):
    model = BoardModel()
    (tmp_path/"video-catalog.json").write_text(json.dumps(dict(limitFen=1000,models=[])))
    api = create_app(data_dir=tmp_path,static_dir=tmp_path/"missing",credential_store=Store(),
                     model_transport=httpx.MockTransport(model.respond))
    with TestClient(api) as c:
        configure(c)
        pid = c.post("/api/projects",json=dict(name="剧本接入")).json()["id"]
        base = "/api/projects/"+pid
        src = c.put(base+"/source",json=dict(title="来信",content="第一章 来信\n值班员在站台查看信件。")).json()
        options = dict(sourceUpdatedAt=src["updatedAt"],acceptCharges=True,scriptOnly=True,textFen=100)
        assert c.post(base+"/film",json=options).is_success
        state = c.get(base+"/film").json()
        assert state["status"]=="paused" and "Skill" in state["message"]
        assert len(model.calls)==1 and not model.shots
        status = c.get(base+"/film/boards").json()
        assert status["missing"]==[1] and status["ready"]==0 and status["token"] is None
        script = c.get(base+"/screenplay").json()
        assert script["status"]=="approved"
        assert c.post(base+"/film",json=options).status_code==409
        retired = ["quick-build/all","semantic-preview","adopt-semantic"]
        assert not any(r.path.endswith(tuple(retired)) for r in api.routes)
        for route in retired:
            path = base+"/storyboards/"+route
            response = c.get(path) if route=="semantic-preview" else c.post(path,json={
                "screenplayUpdatedAt":script["updatedAt"],"storyboardUpdatedAt":""})
            assert response.status_code>=400
        assert c.get(base+"/storyboards").json()==[]
        assert c.get(base+"/assets").json() is None
        assert c.get(base+"/tasks").json()==[]
        assert len(model.calls)==1 and not model.shots


def test_legacy_manual_and_paused_handoff_only_reads_public_counts(tmp_path):
    model = BoardModel()
    store = Store()
    args = dict(data_dir=tmp_path,static_dir=tmp_path/"missing",credential_store=store,
                model_transport=httpx.MockTransport(model.respond))
    with TestClient(create_fixture_app(**args)) as c:
        base = setup(c,model)
        current = c.get(base+"/storyboards").json()
        manual = current[1]
        manual["groups"][0]["videoPrompt"]="手动镜头原文"
        assert c.put(base+"/storyboards/2",json=manual).is_success
        script = c.get(base+"/screenplay").json()
        old = c.get(base+"/storyboards").json()
        skill = c.post(LIB,json=dict(name="私用手册",files={"规则.md":"持伞镜头用长焦"})).json()
        run = step(c,base,start(c,base,skill,[1,3])).json()
    with TestClient(create_app(**args)) as c:
        snapshot = c.get(base+"/film/boards").json()
        assert snapshot["edited"]==[2] and snapshot["local"]==[1,3]
        assert snapshot["candidate"]==dict(done=1,total=8)
        assert all(v not in str(snapshot) for v in ["私用手册","持伞镜头用长焦","手动镜头原文"])
        assert len(model.shots)==1 and c.get(base+"/storyboards").json()==old
        assert c.get(base+"/director-boards").json()["revision"]==run["revision"]
        completed = finish(c,base,run)
        assert c.get(base+"/film/boards").json()["stage"]=="storyboard"
        adopted = step(c,base,completed,"adopt").json()
        assert adopted[1]==old[1] and len(model.shots)==8
        after = c.get(base+"/film/boards").json()
        assert after["ready"]==3 and after["token"] and after["candidate"] is None
        assert c.get(base+"/screenplay").json()==script


def test_existing_drafts_do_not_start_preflight_or_rewrite_the_previous_run(tmp_path,synthetic_media):
    service = Service(synthetic_media)
    with TestClient(app(tmp_path,service)) as c:
        base = setup(c,service.director)
        video(c)
        before = c.get(base+"/storyboards").json()
        src = c.get(base+"/source").json()
        plan = dict(sourceUpdatedAt=src["updatedAt"],acceptCharges=True)
        with sqlite3.connect(tmp_path/"mingyan.sqlite3") as db:
            paused = dict(status="paused",message="用户主动暂停",stage=3)
            db.execute("INSERT INTO film_runs VALUES (?,?)",(base.split("/")[-1],json.dumps(paused)))
        response = c.post(base+"/film",json=plan)
        assert response.status_code==409 and "Skill" in response.text
        assert c.get(base+"/film").json()==paused
        assert c.get(base+"/storyboards").json()==before
        assert not service.created and not service.assets.submissions and not service.director.shots
