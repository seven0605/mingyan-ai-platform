"""Reject inconsistent progress before any text provider call or cursor write."""
import json
import sqlite3

from fastapi.testclient import TestClient
from server.tests.test_director_boards import BoardModel, setup, start, step, LIB, ROUTE, app_for
from server.tests.test_director_episode import accept


def test_position_is_anchored_even_at_nonconsecutive_episode_boundary(tmp_path):
    model=BoardModel()
    with TestClient(app_for(tmp_path,model)) as c:
        p=setup(c,model)
        run=start(c,p,c.get(LIB).json()[1],[1,3])
        for _ in range(4):
            run=step(c,p,run).json()
        accept(c,p,run,1).raise_for_status()
        paused=c.get(p+ROUTE).json()
        cursor=dict(id=paused["id"],revision=paused["revision"])
        pos=dict(done=4,episode=3,group=1)
        def advance(position,**params):
            return c.post(p+ROUTE+"/advance",json={**cursor,"expectedPosition":position,**params})
        for key,value in [("done",3),("episode",2),("group",2)]:
            assert advance({**pos,key:value}).status_code==409
        assert advance({**pos,"group":True}).status_code==422
        assert advance(None).status_code==422
        assert advance(pos,retry=True).status_code==409
        assert advance(pos,review=None).status_code==422
        assert advance(pos,correction=None).status_code==422
        assert c.get(p+ROUTE).json()==paused and len(model.shots)==4
        assert advance(pos).json()["done"]==5
        assert advance(pos).status_code==409 and len(model.shots)==5


def test_inconsistent_saved_prefix_is_never_replayed(tmp_path):
    model=BoardModel()
    with TestClient(app_for(tmp_path,model)) as c:
        p=setup(c,model)
        run=step(c,p,start(c,p,c.get(LIB).json()[0],[1,3])).json()
        with sqlite3.connect(tmp_path/"mingyan.sqlite3") as db:
            original=db.execute("SELECT payload FROM director_board_runs").fetchone()[0]
            for key,value in [("done",2),("counts",{"1":5,"3":3}),("total",9),("boards",{})]:
                damaged=json.dumps({**json.loads(original),key:value})
                db.execute("UPDATE director_board_runs SET payload=?",(damaged,))
                db.commit()
                assert step(c,p,run).status_code==409
                assert db.execute("SELECT payload FROM director_board_runs").fetchone()[0]==damaged
        assert len(model.shots)==1


def test_interrupted_group_requires_explicit_boolean_retry(tmp_path):
    model=BoardModel()
    app=app_for(tmp_path,model)
    with TestClient(app) as c:
        p=setup(c,model)
        run=step(c,p,start(c,p,c.get(LIB).json()[0],[1])).json()
        with sqlite3.connect(tmp_path/"mingyan.sqlite3") as db:
            db.execute("UPDATE director_board_runs SET payload=json_set(payload,'$.running','previous-service')")
        state=c.get(p+ROUTE).json()
        assert state["revision"]==run["revision"] and "回执未知" in state["error"]
        assert step(c,p,state).status_code==409
        for retry in ("true","yes",1):
            assert step(c,p,state,retry=retry).status_code==422
        assert len(model.shots)==1 and c.get(p+ROUTE).json()==state
        assert step(c,p,state,retry=True).json()["done"]==2 and len(model.shots)==2
