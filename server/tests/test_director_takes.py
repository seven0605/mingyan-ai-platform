import json
import threading
from concurrent.futures import ThreadPoolExecutor

from fastapi.testclient import TestClient
from server.tests.test_director_boards import BoardModel, setup, start, step, ROUTE, LIB, finish
from server.tests.test_longform import app_for
from server.tests.test_storyboard_dialogue import speech_fixture, LINE


def op(c,p,state,action="retake",n=1,i=2,**values):
    if action=="retake":
        values.setdefault("note","停在眼神，减慢前推")
        values.setdefault("confirmOneRequest",True)
    return c.post(p+ROUTE+"/"+action,json=dict(id=state["id"],revision=state["revision"],
                  episodeNumber=n,groupIndex=i,**values))


def seed(c,tmp_path,model):
    p=setup(c,model)
    speech_fixture(tmp_path,model)
    state=start(c,p,c.get(LIB).json()[1],[1,3])
    for _ in range(3):
        state=step(c,p,state).json()
        assert not state["error"]
    return p,c.get(p+ROUTE).json()


def test_retake_is_separate_persistent_and_reversible(tmp_path):
    model=BoardModel()
    app=app_for(tmp_path,model)
    with TestClient(app) as c:
        p,state=seed(c,tmp_path,model)
        before=c.get(p+"/storyboards").json()
        orig=state["boards"][0]["groups"][1]
        model.boards[1]["groups"][1]["videoPrompt"]="新角度，手持向前，水声渐近。"
        r=op(c,p,state)
        assert r.is_success,r.text
        result=r.json()
        assert result["done"]==3 and result["boards"]==state["boards"]
        context=json.loads(model.shots[-1]["continuityContext"])
        assert context["下一组首帧"] and context["上一组落幅"] and "减慢前推" in context["本组修改方向"]
        assert model.shots[-1]["authoritativeGroupBlueprints"][0]["index"]==2
        slot=result["takes"]["1/2"]
        assert slot["active"]==1 and slot["versions"][0]["group"]==orig
        alt=slot["versions"][1]["group"]
        assert alt["videoPrompt"].startswith("新角度") and alt["videoPrompt"].count(LINE)==1
        assert alt["keyDialogue"]==orig["keyDialogue"]
        assert op(c,p,state).status_code==409 and len(model.shots)==4
    with TestClient(app) as c:
        state=c.get(p+ROUTE).json()
        assert state==result
        for v in [2,1,2]:
            state=op(c,p,state,"select-take",version=v).json()
            assert state["boards"][0]["groups"][1]==(orig if v==1 else alt)
            assert state["done"]==3 and state["takes"]["1/2"]["active"]==v
        assert c.get(p+"/storyboards").json()==before and len(model.shots)==4
        state=step(c,p,state).json()
        adopted=c.post(p+ROUTE+"/adopt-episode",json=dict(id=state["id"],revision=state["revision"],episodeNumber=1))
        assert adopted.json()[0]["groups"][1]==alt
        state=c.get(p+ROUTE).json()
        assert not state.get("takes") and op(c,p,state).status_code==409
        assert len(model.shots)==5
        done=finish(c,p,state)
        assert step(c,p,done,"adopt").json()[0]["groups"][1]==alt


def test_no_unconfirmed_or_unsaved_retake_and_batch_attempts_not_mixed(tmp_path):
    model=BoardModel()
    with TestClient(app_for(tmp_path,model)) as c:
        p,state=seed(c,tmp_path,model)
        for kwargs in (dict(confirmOneRequest=False), dict(note="api_key=secret123"),dict(n=3),dict(i=4),
                       dict(i=0),dict(n=2),dict(correction="{}"),dict(confirmOneRequest=1)):
            assert op(c,p,state,**kwargs).status_code in (409,422)
        assert op(c,p,state,"repair-take",correction="{}").status_code==409
        assert op(c,p,state,"select-take",version=2).status_code==409 and len(model.shots)==3
        model.blocked=(threading.Event(),threading.Event())
        with ThreadPoolExecutor(1) as pool:
            req=pool.submit(op,c,p,state)
            assert model.blocked[0].wait(3)
            running=c.get(p+ROUTE).json()
            assert running["running"] and running["taking"]=="1/2"
            for action in ["advance","discard","adopt"]:
                assert step(c,p,running,action).status_code==409
            assert op(c,p,running).status_code==409
            model.blocked[1].set()
            assert req.result().is_success
        assert len(model.shots)==4


def test_preserves_pending_failure_and_separate_retake_correction(tmp_path):
    model=BoardModel()
    with TestClient(app_for(tmp_path,model)) as c:
        p,state=seed(c,tmp_path,model)
        model.bad=True
        step(c,p,state).raise_for_status()
        paused=c.get(p+ROUTE).json()
        assert paused["error"] and paused["repairText"] and paused["done"]==3
        result=op(c,p,paused).json()
        assert result["error"]==paused["error"] and result["repairText"]==paused["repairText"]
        assert result["boards"]==paused["boards"] and len(model.shots)==5
        bad=result["takeFailures"]["1/2"]
        assert bad["text"] and bad["error"]
        raw=json.loads(bad["text"])
        raw["groups"][0]["endSeconds"]-=1
        assert op(c,p,result,"repair-take",correction="{}").status_code==422
        fixed=op(c,p,result,"repair-take",correction=json.dumps(raw)).json()
        assert len(model.shots)==5 and not fixed.get("takeFailures") and fixed["error"]==paused["error"]
        assert fixed["repairText"]==paused["repairText"] and fixed["done"]==3
        assert len(fixed["takes"]["1/2"]["versions"])==2
        model.bad=False
        state=step(c,p,fixed,retry=True).json()
        assert state["done"]==4 and not state["error"] and len(model.shots)==6


def test_failed_retake_survives_transport_error_and_restart_without_replay(tmp_path):
    import sqlite3
    model=BoardModel()
    app=app_for(tmp_path,model)
    with TestClient(app) as c:
        p,state=seed(c,tmp_path,model)
        model.bad=True
        first=op(c,p,state).json()
        held=first["takeFailures"]["1/2"]
        model.fail=True
        second=op(c,p,first,note="另一种机位").json()
        assert len(model.shots)==5 and second["takeFailures"]["1/2"]["text"]==held["text"]
        with sqlite3.connect(tmp_path/"mingyan.sqlite3") as db:
            db.execute("UPDATE director_board_runs SET payload=json_set(payload,'$.running','unexpected-old-instance','$.taking','1/2')")
    with TestClient(app) as c:
        state=c.get(p+ROUTE).json()
        assert not state.get("taking") and not state["error"]
        assert "服务曾中断" in state["takeFailures"]["1/2"]["error"]
        assert state["takeFailures"]["1/2"]["note"]==held["note"]
        assert not state["running"] and state["done"]==3 and len(model.shots)==5
        raw=json.loads(held["text"])
        raw["groups"][0]["endSeconds"]-=1
        fixed=op(c,p,state,"repair-take",correction=json.dumps(raw)).json()
        assert not fixed.get("takeFailures") and len(model.shots)==5
