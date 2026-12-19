"""An alternate director applies to exactly one user-confirmed variation."""
from concurrent.futures import ThreadPoolExecutor
import json
import sqlite3
import threading

from fastapi.testclient import TestClient
import httpx
from server.tests.test_director_boards import BoardModel, setup, start, step, ROUTE, LIB
from server.tests.test_director_takes import op, seed
from server.tests.test_director_episode import accept
from server.tests.test_director_skill_library import RULE, TEXT, inventory
from server.tests.test_longform import app_for
from server.tests.test_storyboard_history import params

def stamp(c,body=RULE):
    r=c.post(LIB,json=body)
    r.raise_for_status()
    return r.json()

def test_single_group_skill_survives_reopen_rebind_and_history(tmp_path):
    model=BoardModel()
    app=app_for(tmp_path,model)
    with TestClient(app) as c:
        p,original=seed(c,tmp_path,model)
        alt=stamp(c)
        path=LIB+"/"+alt["id"]
        current=op(c,p,original,skill=alt).json()
        assert current["boards"]==original["boards"] and current["plan"]==original["plan"]
        assert current["done"]==3 and len(model.shots)==4
        assert model.shots[-1]["directorSkill"]=={"name":alt["name"],"text":TEXT}
        assert "takeSkills" not in current and "takingSkill" not in current
        assert "镜头沿雨丝移动" not in str(current)
        take=current["takes"]["1/2"]
        assert take["active"]==1 and take["versions"][1]["group"]["takeSkill"]==alt
        assert "takeSkill" not in take["versions"][0]["group"]
        assert c.delete(path).status_code==409
        item,=inventory(c)["items"]
        assert len(item["projects"])==1 and item["projects"][0]["done"]==3
    with TestClient(app) as c:
        assert c.get(p+ROUTE).json()==current
        for n in (2,1,2):
            current=op(c,p,current,"select-take",version=n).json()
            assert current["boards"][0]["groups"][1].get("takeSkill")== (alt if n==2 else None)
            assert current["done"]==3 and len(model.shots)==4
        current=step(c,p,current).json()
        assert current["done"]==4 and len(model.shots)==5
        assert "HappyWan" in model.shots[-1]["directorSkill"]["name"]
        assert "镜头沿雨丝移动" not in str(model.shots[-1])
        assert c.delete(path).status_code==409
        result=accept(c,p,current,1)
        result.raise_for_status()
        board=result.json()[0]
        assert board["directorSkill"]["id"]=="h8"
        assert [g.get("takeSkill") for g in board["groups"]]==[None,alt,None,None]
        assert not inventory(c)["items"][0]["projects"]
        c.delete(path).raise_for_status()
        blocked=c.get(p+ROUTE).json()
        assert blocked["adopted"]==[1] and not blocked.get("takes")
        board["groups"][1]["takeSkill"]=board["directorSkill"]
        board["groups"][0]["takeSkill"]=alt
        board["groups"][1]["videoPrompt"]="编辑后仍保留分组导演来源。"
        edited=c.put(p+"/storyboards/1",json=dict(board,expectedContentVersion=board["contentVersion"]))
        edited.raise_for_status()
        assert edited.json()["groups"][1]["takeSkill"]==alt and "takeSkill" not in edited.json()["groups"][0]
        rev=c.get(p+"/storyboards/revisions").json()[0]
        base=p+"/storyboards/revisions/"+rev["id"]
        prior=c.get(base+"/episodes/1").json()["board"]
        assert prior["groups"][1]["takeSkill"]==alt
        restored=c.post(base+"/restore",json=params(c,p,rev,1)).json()["boards"][0]
        assert restored["groups"]==prior["groups"] and restored["directorSkill"]["id"]=="h8"
        assert c.get(p+ROUTE).json()==blocked
        with sqlite3.connect(tmp_path/"mingyan.sqlite3") as db:
            for table in ("project_storyboards","storyboard_revisions","director_board_runs"):
                assert "镜头沿雨丝移动" not in str(db.execute("select * from "+table).fetchall())

def test_private_rules_not_combined_and_invalid_selection_never_spends(tmp_path):
    model=BoardModel()
    with TestClient(app_for(tmp_path,model)) as c:
        p=setup(c,model)
        first=stamp(c)
        second=stamp(c,dict(name="另一导演",files={"a.md":"只在另一版出现的导演规则"}))
        state=step(c,p,start(c,p,first,[1])).json()
        for invalid in (None,{},dict(second,version="b"*64),dict(second,id="user-"+"c"*32),
                        dict(second,name=first["name"]),dict(second,builtin=True),dict(second,text="非法正文")):
            assert op(c,p,state,i=1,skill=invalid).status_code in (409,422)
        assert op(c,p,state,i=1,skill=second,confirmOneRequest=False).status_code==422
        assert len(model.shots)==1 and c.get(p+ROUTE).json()["revision"]==state["revision"]
        result=op(c,p,state,i=1,skill=second).json()
        assert len(model.shots)==2
        assert model.shots[-1]["directorSkill"]["text"]=="只在另一版出现的导演规则"
        assert "镜头沿雨丝移动" not in str(model.shots[-1])
        assert "只在另一版出现" not in str(result)
        assert all(len(s["projects"])==1 for s in inventory(c)["items"])
        for selected in (c.get(LIB).json()[2],second,first):
            result=op(c,p,result,i=1,skill=selected).json()
            assert model.shots[-1]["directorSkill"]["name"]==selected["name"]
            meta=result["takes"]["1/1"]["versions"][-1]["group"].get("takeSkill")
            assert meta==(None if selected==first else selected)
        assert all(len(s["projects"])==1 for s in inventory(c)["items"])
        assert c.delete(LIB+"/"+second["id"]).status_code==409
        step(c,p,result,"discard").raise_for_status()
        assert all(not s["projects"] for s in inventory(c)["items"])

def test_private_take_is_locked_while_inflight_and_repair_keeps_exact_rule(tmp_path):
    model=BoardModel()
    with TestClient(app_for(tmp_path,model)) as c:
        p,state=seed(c,tmp_path,model)
        alt=stamp(c)
        model.bad=True
        model.blocked=threading.Event(),threading.Event()
        with ThreadPoolExecutor(1) as pool:
            req=pool.submit(op,c,p,state,skill=alt)
            assert model.blocked[0].wait(3)
            assert c.get(p+ROUTE).json()["takingSkill"]==alt
            assert c.delete(LIB+"/"+alt["id"]).status_code==409
            model.blocked[1].set()
            broken=req.result().json()
        failure=broken["takeFailures"]["1/2"]
        assert failure["skill"]==alt and failure["text"]
        model.fail=True
        retry=op(c,p,broken,skill=c.get(LIB).json()[2]).json()
        assert retry["takeFailures"]["1/2"]["skill"]==alt
        path=LIB+"/"+alt["id"]
        assert c.delete(path).status_code==409
        with sqlite3.connect(tmp_path/"director-skills.sqlite3") as db:
            db.execute("DELETE FROM skills")
        item,=inventory(c)["items"]
        assert item["missing"] and not c.get(p+ROUTE).json().get("missingSkill")
        assert c.post(path+"/restore",json=RULE).json()==alt
        data=json.loads(failure["text"])
        data["groups"][0]["endSeconds"]-=1
        data["groups"][0]["takeSkill"]={"name":"假冒规则"}
        assert op(c,p,retry,"repair-take",skill=alt,correction=json.dumps(data)).status_code==422
        repaired=op(c,p,retry,"repair-take",correction=json.dumps(data)).json()
        assert len(model.shots)==5 and repaired["done"]==3
        assert repaired["takes"]["1/2"]["versions"][1]["group"]["takeSkill"]==alt
        assert c.delete(path).status_code==409

def test_model_cannot_invent_skill_stamps(tmp_path):
    class Spoof(BoardModel):
        def respond(self,request):
            old=len(self.shots)
            response=super().respond(request)
            if len(self.shots)==old:return response
            body=response.json()
            msg=body["choices"][0]["message"]
            data=json.loads(msg["content"])
            data["groups"][0]["takeSkill"]={"name":"伪造","text":"不可信"}
            msg["content"]=json.dumps(data)
            return httpx.Response(200,json=body)
    model=Spoof()
    with TestClient(app_for(tmp_path,model)) as c:
        p,state=seed(c,tmp_path,model)
        assert "takeSkill" not in str(state)
        alt=c.get(LIB).json()[0]
        result=op(c,p,state,skill=alt).json()
        assert result["takes"]["1/2"]["versions"][1]["group"]["takeSkill"]==alt
        assert "伪造" not in str(result)


def test_video_preview_identifies_only_the_switched_group(tmp_path):
    from server.tests.test_one_click_video import VideoModel, seed_video
    model=VideoModel(tmp_path)
    with TestClient(app_for(tmp_path,model)) as c:
        prefix,*_=seed_video(c,tmp_path,3)
        calls=list(model.network)
        alt=stamp(c)
        with sqlite3.connect(tmp_path/"mingyan.sqlite3") as db:
            db.execute("""UPDATE project_storyboards SET payload=json_set(payload,
                '$.directorSkill',json(?),'$.groups[1].takeSkill',json(?)) WHERE episode_number=1""",
                (json.dumps(dict(id="h8",name="原导演")),json.dumps(alt)))
        response=c.get(prefix+"/video-plan")
        response.raise_for_status()
        sources=response.json()["promptSources"]
        assert [sources[f"e1-g{i}"]["skill"] for i in range(1,5)]==["原导演",alt["name"],"原导演","原导演"]
        assert model.network==calls and "镜头沿雨丝移动" not in response.text


def test_interrupted_alternate_rule_metadata_survives_recovery(tmp_path):
    model=BoardModel()
    app=app_for(tmp_path,model)
    with TestClient(app) as c:
        p,state=seed(c,tmp_path,model)
        alt=stamp(c)
        with sqlite3.connect(tmp_path/"mingyan.sqlite3") as db:
            db.execute("""UPDATE director_board_runs SET payload=json_set(payload,
                '$.running','earlier-instance','$.taking','1/2','$.takingSkill',json(?),'$.takeSkills',json(?))""",
                (json.dumps(alt),json.dumps([alt])))
    with TestClient(app) as c:
        shown=c.get(p+ROUTE).json()
        assert "takingSkill" not in shown and "takeSkills" not in shown
        assert shown["takeFailures"]["1/2"]["skill"]==alt
        assert c.delete(LIB+"/"+alt["id"]).status_code==409
        assert shown["done"]==state["done"] and not shown["running"] and len(model.shots)==3
        step(c,p,shown,"discard").raise_for_status()
        c.delete(LIB+"/"+alt["id"]).raise_for_status()
