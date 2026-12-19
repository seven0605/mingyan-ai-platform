"""Paid one-group changes to an adopted board require a separate explicit choice."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
import sqlite3

from fastapi.testclient import TestClient
import pytest

from server.tests.test_director_boards import BoardModel, setup, start, step, finish, ROUTE, LIB
from server.tests.test_director_episode import accept
from server.tests.test_director_takes import op
from server.tests.test_director_skill_library import RULE, inventory
from server.tests.test_longform import app_for
from server.tests.test_storyboard_history import params


def seed_adopted(c, model, custom=False):
    p = setup(c, model)
    director = c.post(LIB,json=RULE).json() if custom else c.get(LIB).json()[1]
    state = finish(c,p,start(c,p,director,[1]))
    saved = step(c,p,state,"adopt").json()
    board = saved[0]
    for i in (1,2):
        board["groups"][i-1]["videoPrompt"] = f"人为保留的第{i}组文字"
    saved[0] = c.put(p+"/storyboards/1",json=dict(board,expectedContentVersion=board["contentVersion"])).json()
    assert saved[0]["editedPromptIndices"] == [1,2]
    assert len(model.shots) == 4
    return p,saved


def selection(b,i=2):
    return dict(episodeNumber=b["episodeNumber"],groupIndex=i,expectedContentVersion=b["contentVersion"],
                screenplayUpdatedAt=b["screenplayUpdatedAt"])


def reopen(c,p,b,**changes):
    return c.post(p+ROUTE+"/reopen",json={**selection(b),**changes})


def apply(c,p,b,state,**changes):
    return c.post(p+ROUTE+"/apply-retake",json={**selection(b),"id":state["id"],
                  "revision":state["revision"],"version":2,**changes})


def test_reopen_keeps_edits_and_history_with_one_request(tmp_path):
    model=BoardModel()
    app=app_for(tmp_path,model)
    with TestClient(app) as c:
        p,saved=seed_adopted(c,model)
        board=saved[0]
        response=reopen(c,p,board)
        assert response.is_success,response.text
        state=response.json()
        assert state["done"]==state["total"]==4 and state["retakeGroup"]==2
        assert state["boards"][0]["groups"]==board["groups"]
        assert "originalEdited" not in state and not state.get("takes")
        assert state==c.get(p+ROUTE).json()
        info=c.get("/api/director/board-inbox").json()[p.split("/")[-1]]
        assert (info["state"],info["episode"],info["group"])==("compare",1,2)
        assert step(c,p,state).status_code==409
        assert step(c,p,state,"adopt").status_code==409
        assert accept(c,p,state,1).status_code==409
        assert apply(c,p,board,state).status_code==409
        assert op(c,p,state,i=3).status_code==409
        assert op(c,p,state,n=2).status_code==409
        assert c.put(p+"/storyboards/1",json=board).status_code==409
        assert len(model.shots)==4
        alt=c.get(LIB).json()[2]
        state=op(c,p,state,skill=alt).json()
        assert len(model.shots)==5 and model.shots[-1]["authoritativeGroupBlueprints"][0]["index"]==2
        assert "人为保留的第2组文字" in model.shots[-1]["continuityContext"]
        assert "下一组首帧" in model.shots[-1]["continuityContext"]
        assert apply(c,p,board,state).status_code==409
        assert c.get(p+"/storyboards").json()==saved
        for v in [2,1,2]:
            state=op(c,p,state,"select-take",version=v).json()
            view=state["boards"][0]
            assert view["editedPromptIndices"]==([1,2] if v==1 else [1])
            if v==1:
                assert view["groups"]==board["groups"] and apply(c,p,board,state).status_code==409
        assert c.get(p+"/storyboards").json()==saved
    with TestClient(app) as c:
        assert c.get(p+ROUTE).json()==state
        for change in [dict(version=3),dict(groupIndex=1),dict(revision=1),dict(expectedContentVersion="0"*64),
                       dict(episodeNumber=3),dict(screenplayUpdatedAt="changed")]:
            assert apply(c,p,board,state,**change).status_code==409
        assert step(c,p,state,"adopt").status_code==409
        assert accept(c,p,state,1).status_code==409
        assert c.get(p+"/storyboards").json()==saved
        result=apply(c,p,board,state)
        assert result.is_success,result.text
        updated=result.json()
        assert updated[1:]==saved[1:] and updated[0]["editedPromptIndices"]==[1]
        assert updated[0]["groups"][1]["takeSkill"]==alt
        expected=deepcopy(board)
        expected["groups"][1]=view["groups"][1]
        expected.update(editedPromptIndices=[1],updatedAt=updated[0]["updatedAt"],contentVersion=updated[0]["contentVersion"])
        assert updated[0]==expected
        assert c.get(p+ROUTE).json() is None
        assert apply(c,p,board,state).status_code==409
        assert reopen(c,p,board).status_code==409
        history=c.get(p+"/storyboards/revisions").json()
        assert history[0]["episodes"]==[1] and "第 2 组重拍前" in history[0]["label"]
        restore=p+"/storyboards/revisions/"+history[0]["id"]+"/restore"
        restored=c.post(restore,json=params(c,p,history[0],1)).json()["boards"]
        assert restored[0]["groups"]==board["groups"] and restored[0]["editedPromptIndices"]==[1,2]
        assert restored[1:]==saved[1:] and len(model.shots)==5


def test_reopen_same_project_conflict_and_discard_are_reversible(tmp_path):
    model=BoardModel()
    with TestClient(app_for(tmp_path,model)) as c:
        p,saved=seed_adopted(c,model,custom=True)
        b=saved[0]
        assert reopen(c,p,saved[1]).status_code==409
        assert reopen(c,p,b,groupIndex=5).status_code==409
        assert reopen(c,p,b,groupIndex=True).status_code==422
        assert reopen(c,p,b,skill=b["directorSkill"]).status_code==422
        assert reopen(c,p,b,screenplayUpdatedAt="obsolete").status_code==409
        assert reopen(c,p,b,expectedContentVersion="0"*64).status_code==409
        assert c.get(p+ROUTE).json() is None
        paused=step(c,p,start(c,p,c.get(LIB).json()[0],[3])).json()
        original=c.get(p+ROUTE).json()
        assert reopen(c,p,b).status_code==409 and c.get(p+ROUTE).json()==original
        step(c,p,paused,"discard").raise_for_status()
        with ThreadPoolExecutor(2) as pool:
            replies=list(pool.map(lambda _:reopen(c,p,b),range(2)))
        assert sorted(r.status_code for r in replies)==[200,409]
        state=c.get(p+ROUTE).json()
        assert state["skillName"]==b["directorSkill"]["name"]
        assert inventory(c)["items"][0]["projects"]
        path=LIB+"/"+b["directorSkill"]["id"]
        assert c.delete(path).status_code==409
        step(c,p,state,"discard").raise_for_status()
        assert c.get(p+"/storyboards").json()==saved and len(model.shots)==5
        c.delete(path).raise_for_status()
        assert reopen(c,p,b).status_code==409 and c.get(p+ROUTE).json() is None


@pytest.mark.parametrize("fault",["same_stamp","changed_candidate","changed_script","invalid_binding","stale_base"])
def test_reopen_rejects_stale_input_and_cross_group_mutation(tmp_path,fault):
    model=BoardModel()
    with TestClient(app_for(tmp_path,model)) as c:
        p,saved=seed_adopted(c,model)
        b=saved[0]
        early=fault in ("invalid_binding","stale_base")
        if not early:
            state=reopen(c,p,b).json()
            state=op(c,p,state).json()
            state=op(c,p,state,"select-take",version=2).json()
        with sqlite3.connect(tmp_path/"mingyan.sqlite3") as db:
            if fault=="changed_candidate":
                db.execute("""UPDATE director_board_runs SET payload=json_set(payload,'$.boards."1".groups[0].purpose','other')""")
            elif fault=="changed_script":
                db.execute("""UPDATE project_screenplays SET payload=payload||' ' """)
            elif fault=="invalid_binding":
                db.execute("""UPDATE project_storyboards SET payload=json_set(payload,'$.groups[1].authoredAssetIds',json('["actor"]')) WHERE episode_number=1""")
            else:
                db.execute("""UPDATE project_storyboards SET payload=payload||' ' WHERE episode_number=1""")
        before=c.get(p+"/storyboards").json()
        if early:
            result=reopen(c,p,b if fault=="stale_base" else before[0])
        else:
            result=apply(c,p,b,state)
            assert c.get(p+ROUTE).json()
        assert result.status_code==409
        assert len(c.get(p+"/storyboards/revisions").json())==2
        assert c.get(p+"/storyboards").json()==before
        assert len(model.shots)==(4 if early else 5)


def test_identical_take_cannot_republish_or_erase_original(tmp_path):
    model=BoardModel()
    with TestClient(app_for(tmp_path,model)) as c:
        p=setup(c,model)
        pending=finish(c,p,start(c,p,c.get(LIB).json()[1],[1]))
        assert apply(c,p,c.get(p+"/storyboards").json()[0],pending).status_code==409
        board=step(c,p,pending,"adopt").json()[0]
        state=reopen(c,p,board).json()
        state=op(c,p,state).json()
        state=op(c,p,state,"select-take",version=2).json()
        assert state["boards"][0]["groups"]==board["groups"]
        assert apply(c,p,board,state).status_code==409
        assert c.get(p+"/storyboards").json()[0]==board and len(model.shots)==5
        step(c,p,state,"discard").raise_for_status()


def test_reopen_after_previous_skill_override_can_revert_and_return_to_base(tmp_path):
    model=BoardModel()
    with TestClient(app_for(tmp_path,model)) as c:
        p,saved=seed_adopted(c,model)
        alt=c.post(LIB,json=RULE).json()
        state=reopen(c,p,saved[0]).json()
        state=op(c,p,state,skill=alt).json()
        state=op(c,p,state,"select-take",version=2).json()
        board=apply(c,p,saved[0],state).json()[0]
        assert board["groups"][1]["takeSkill"]==alt
        state=reopen(c,p,board).json()
        model.boards[1]["groups"][1]["videoPrompt"]="车站空镜，新拍法"
        state=op(c,p,state).json()
        for v in (2,1,2):
            state=op(c,p,state,"select-take",version=v).json()
            assert state["boards"][0]["groups"][1].get("takeSkill")== (alt if v==1 else None)
        result=apply(c,p,board,state).json()[0]
        assert "takeSkill" not in result["groups"][1] and result["directorSkill"]["id"]=="h8"
        assert result["editedPromptIndices"]==[1] and len(model.shots)==6
        assert not inventory(c)["items"][0]["projects"]
