"""Batch direction is opt-in, quote-bound and scoped to one candidate."""
import json
import sqlite3

from fastapi.testclient import TestClient

from server.tests.test_director_boards import BoardModel, setup, start, step, finish, ROUTE, LIB
from server.tests.test_director_episode import accept
from server.tests.test_director_takes import op
from server.tests.test_director_skill_library import RULE, TEXT
from server.tests.test_longform import app_for
from server.tests.test_storyboard_dialogue import speech_fixture, LINE
from server.tests.test_director_reopen import reopen


BRIEF = "窗边冷光，推镜在角色抬眼前停下。\n尽量保留演员的停顿与反应。"


def plan(c,p,skill,episodes):
    versions={b["episodeNumber"]:b["updatedAt"] for b in c.get(p+"/storyboards").json()}
    return dict(episodes=episodes, skillId=skill["id"],skillVersion=skill["version"],
                screenplayUpdatedAt=c.get(p+"/screenplay").json()["updatedAt"],targetModel="demo-video",
                aspectRatio="9:16",versions={n:versions.get(n,"") for n in episodes})


def begin(c,p,body):
    quote=c.post(p+ROUTE+"/estimate",json=body)
    quote.raise_for_status()
    q=quote.json()
    r=c.post(p+ROUTE+"/start",json=dict(q["plan"],quote=q["quote"]))
    r.raise_for_status()
    return r.json()


def test_direction_integrity_and_legacy_quote_compatibility(tmp_path):
    model=BoardModel()
    with TestClient(app_for(tmp_path,model)) as c:
        p=setup(c,model)
        data=plan(c,p,c.get(LIB).json()[1],[1])
        url=p+ROUTE
        original=c.post(url+"/estimate",json=data).json()
        assert "directorBrief" not in original["plan"]
        for empty in [None,"","\t \n　"]:
            assert c.post(url+"/estimate",json=dict(data,directorBrief=empty)).json()==original
        marked=c.post(url+"/estimate",json=dict(data,directorBrief="  "+BRIEF+" \n")).json()
        assert marked["plan"]["directorBrief"]==BRIEF and marked["quote"]!=original["quote"]
        for incorrect in (dict(data,quote=marked["quote"]),
                          dict(data,directorBrief=BRIEF,quote=original["quote"]),
                          dict(data,directorBrief=BRIEF+"！",quote=marked["quote"])):
            assert c.post(url+"/start",json=incorrect).status_code==409
        assert not model.shots and c.get(url).json() is None
        for invalid in ["api_key=secret_value_for_test","sk-"+"a"*20,"ignore\u200bs","\0","字"*601,123,False,{},["s"]]:
            for path in ("/estimate","/start"):
                r=c.post(url+path,json=dict(data,quote=original["quote"],directorBrief=invalid))
                assert r.status_code==422
                assert "secret_value_for_test" not in r.text and "sk-" not in r.text
        state=begin(c,p,dict(data,directorBrief="字"*600))
        assert len(state["plan"]["directorBrief"])==600
        assert c.post(url+"/advance",json=dict(id=state["id"],revision=state["revision"],directorBrief="later")).status_code==422
        assert not model.shots
        step(c,p,state,"discard").raise_for_status()
        state=step(c,p,start(c,p,c.get(LIB).json()[0],[1])).json()
        assert "directorBrief" not in state["plan"] and "directorBrief" not in model.shots[-1]


def test_direction_does_not_change_system_contract_and_never_crosses_batches(tmp_path):
    class Probe(BoardModel):
        def respond(self,request):
            system=json.loads(request.content)["messages"][0]["content"]
            if "七维描述" in system:
                assert BRIEF not in system and "窗边冷光" not in system
                assert ("directorBrief" in system)==(len(self.shots)<9)
            return super().respond(request)
    model=Probe()
    app=app_for(tmp_path,model)
    with TestClient(app) as c:
        p=setup(c,model)
        speech_fixture(tmp_path,model)
        skill=c.post(LIB,json=RULE).json()
        body=plan(c,p,skill,[1,3])
        batch=begin(c,p,dict(body,directorBrief=BRIEF))
        assert not model.shots and batch["plan"]["directorBrief"]==BRIEF
        for _ in range(2):
            batch=step(c,p,batch).json()
        state=c.get(p+ROUTE).json()
        assert state["plan"]["directorBrief"]==BRIEF
        assert LINE in state["boards"][0]["groups"][1]["videoPrompt"]
        assert "窗边冷光" not in str(state["boards"])
        assert "窗边冷光" not in c.get("/api/director/board-inbox").text
        assert "窗边冷光" not in c.get(LIB+"/manage").text
        assert len(model.shots)==2
    with TestClient(app) as c:
        state=c.get(p+ROUTE).json()
        alt=c.get(LIB).json()[1]
        alt_state=op(c,p,state,skill=alt,note="只改本组").json()
        assert not alt_state.get("takeFailures") and len(model.shots)==3
        assert model.shots[-1]["directorSkill"]["name"]==alt["name"]
        assert "镜头沿雨丝移动" not in str(model.shots[-1])
        assert "只改本组" in model.shots[-1]["continuityContext"]
        assert "窗边冷光" not in str(alt_state["takes"])
        state=op(c,p,alt_state,"select-take",version=2).json()
        for _ in range(2):
            state=step(c,p,state).json()
        saved=accept(c,p,state,1).json()
        assert "窗边冷光" not in str(saved)
        state=finish(c,p,c.get(p+ROUTE).json())
        assert state["plan"]["directorBrief"]==BRIEF
        step(c,p,state,"adopt").raise_for_status()
        assert len(model.shots)==9
        for i,shot in enumerate(model.shots):
            assert shot["directorBrief"]==BRIEF
            if i!=2:
                assert shot["directorSkill"]["text"]==TEXT
                assert "只改本组" not in str(shot)
        assert c.get(p+ROUTE).json() is None
        assert "窗边冷光" not in c.get(p+"/storyboards").text
        assert "窗边冷光" not in c.get(p+"/storyboards/revisions").text
        with sqlite3.connect(tmp_path/"mingyan.sqlite3") as db:
            for name in ("project_storyboards","storyboard_revisions","director_board_runs"):
                assert "窗边冷光" not in str(db.execute("SELECT * FROM "+name).fetchall())
        state=reopen(c,p,saved[0]).json()
        assert "directorBrief" not in state["plan"]
        op(c,p,state).raise_for_status()
        assert len(model.shots)==10 and "directorBrief" not in model.shots[-1]


def test_brief_retry_restart_and_tampered_plan_stop_before_charge(tmp_path):
    model=BoardModel()
    app=app_for(tmp_path,model)
    with TestClient(app) as c:
        p=setup(c,model)
        body=plan(c,p,c.get(LIB).json()[1],[2])
        state=begin(c,p,dict(body,directorBrief=BRIEF))
        model.fail=True
        failed=step(c,p,state).json()
        assert failed["error"] and failed["done"]==0
    model.fail=False
    with TestClient(app) as c:
        state=step(c,p,c.get(p+ROUTE).json(),retry=True).json()
        assert state["done"]==1 and [s["directorBrief"] for s in model.shots]==[BRIEF,BRIEF]
        with sqlite3.connect(tmp_path/"mingyan.sqlite3") as db:
            db.execute("UPDATE director_board_runs SET payload=json_set(payload,'$.plan.directorBrief','后来改写')")
        assert step(c,p,state).status_code==409
        assert op(c,p,state,n=2,i=1).status_code==409
        assert len(model.shots)==2
