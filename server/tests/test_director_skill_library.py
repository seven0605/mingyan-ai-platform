from concurrent.futures import ThreadPoolExecutor
import sqlite3
from threading import Barrier

from fastapi.testclient import TestClient
from server.tests.test_director_boards import BoardModel, app_for, setup, start, step, LIB, ROUTE

RULE = dict(name="雨景", files={"second.txt":"长焦隔窗","SKILL.md":"镜头沿雨丝移动"})
TEXT = "镜头沿雨丝移动\n\n长焦隔窗"


def inventory(c):
    r = c.get(LIB+"/manage")
    assert r.headers["cache-control"] == "private, no-store"
    for text in ("镜头沿雨丝移动", "长焦隔窗", "模拟模型", "candidate", "repairText"):
        assert text not in r.text
    return r.json()


def test_private_rule_has_exact_recovery_without_replaying_or_rewriting(tmp_path):
    model = BoardModel()
    with TestClient(app_for(tmp_path,model)) as c:
        assert inventory(c)==dict(items=[],incomplete=False)
        assert not (tmp_path/"director-skills.sqlite3").exists()
        p=setup(c,model)
        skill=c.post(LIB,json=RULE).json()
        path=LIB+"/"+skill["id"]
        state=step(c,p,start(c,p,skill,[1,3])).json()
        assert model.shots[0]["directorSkill"]==dict(name=RULE["name"],text=TEXT)
        assert c.get(path).headers["cache-control"]=="private, no-store"
        assert len(inventory(c)["items"])==1
        before=c.get(p+ROUTE).json()
        assert c.delete(path).status_code==409
        c.delete(p).raise_for_status()
        entry,=inventory(c)["items"]
        link,=entry["projects"]
        assert link["trash"] and link["done"]==1 and link["total"]==8
        assert c.delete(path).status_code==409
        c.post("/api/project-trash/"+p.split("/")[-1]+"/restore").raise_for_status()
        with sqlite3.connect(tmp_path/"director-skills.sqlite3") as private:
            private.execute("delete from skills")
        assert inventory(c)["items"][0]["missing"]
        assert c.get(p+ROUTE).json()["missingSkill"]
        assert step(c,p,state).status_code==409
        assert c.post(LIB,json=RULE).status_code==409
        assert c.post(path+"/restore",json=dict(RULE,files={"a.md":"近似版本"})).status_code==409
        assert c.post(path+"/restore",json=dict(RULE,name="其他名字")).status_code==409
        assert c.post(LIB+"/v8/restore",json=RULE).status_code==409
        assert c.post(path+"/restore",json=RULE).json()==skill
        assert c.post(path+"/restore",json=RULE).status_code==409
        assert not inventory(c)["items"][0]["missing"]
        assert c.get(p+ROUTE).json()==before and len(model.shots)==1
        assert c.get(path).json()["text"]==TEXT
        with sqlite3.connect(tmp_path/"mingyan.sqlite3") as db:
            saved=db.execute("SELECT payload FROM director_board_runs").fetchone()[0]
            assert "镜头沿雨丝移动" not in saved and "长焦隔窗" not in saved
        next_state=step(c,p,state).json()
        assert next_state["done"]==2 and model.shots[-1]["directorSkill"]==model.shots[0]["directorSkill"]
        assert step(c,p,next_state,"discard").is_success
        c.delete(path).raise_for_status()
        assert inventory(c)==dict(items=[],incomplete=False)


def test_skill_racing_a_new_batch_never_leaves_it_without_rules(tmp_path):
    model=BoardModel()
    with TestClient(app_for(tmp_path,model)) as c:
        p=setup(c,model,empty=True)
        for _ in range(4):
            skill=c.post(LIB,json=RULE).json()
            path=LIB+"/"+skill["id"]
            plan=dict(episodes=[1],skillId=skill["id"],skillVersion=skill["version"],targetModel="mock",
                      aspectRatio="16:9",screenplayUpdatedAt=c.get(p+"/screenplay").json()["updatedAt"],versions={"1":""})
            plan["quote"]=c.post(p+ROUTE+"/estimate",json=plan).json()["quote"]
            barrier=Barrier(2)
            def action(fn):
                barrier.wait(4)
                return fn()
            with ThreadPoolExecutor(2) as pool:
                new=pool.submit(action,lambda:c.post(p+ROUTE+"/start",json=plan))
                remove=pool.submit(action,lambda:c.delete(path))
            assert sorted([new.result().status_code,remove.result().status_code])==[200,409]
            if new.result().is_success:
                assert c.get(path).json()["text"]==TEXT
                assert step(c,p,new.result().json(),"discard").is_success
                c.delete(path).raise_for_status()
            assert c.get(p+ROUTE).json() is None
            assert not model.shots


def test_unknown_legacy_reference_conservatively_preserves_private_library(tmp_path):
    model=BoardModel()
    with TestClient(app_for(tmp_path,model)) as c:
        p=setup(c,model)
        skill=c.post(LIB,json=RULE).json()
        start(c,p,c.get(LIB).json()[0],[1])
        with sqlite3.connect(tmp_path/"mingyan.sqlite3") as db:
            db.execute("update director_board_runs set payload='{'")
        assert inventory(c)["incomplete"]
        assert c.delete(LIB+"/"+skill["id"]).status_code==409
        assert c.get(LIB+"/"+skill["id"]).json()["text"]==TEXT
