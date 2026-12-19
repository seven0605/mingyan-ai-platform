from fastapi.testclient import TestClient

from server.tests.test_director_boards import BoardModel, setup, start, step, ROUTE, LIB, finish
from server.tests.test_longform import app_for


def accept(c,p,state,n):
    return c.post(p+ROUTE+"/adopt-episode",json=dict(id=state["id"],revision=state["revision"],episodeNumber=n))


def test_adopt_one_keeps_progress_and_preserves_later_manual_edits(tmp_path):
    model=BoardModel()
    app=app_for(tmp_path,model)
    with TestClient(app) as c:
        p=setup(c,model)
        state=start(c,p,c.get(LIB).json()[1],[1,3])
        before=c.get(p+"/storyboards").json()
        for _ in range(5):
            state=step(c,p,state).json()
        assert accept(c,p,state,2).status_code==409
        assert accept(c,p,state,3).status_code==409
        assert step(c,p,state,"adopt").status_code==409
        assert c.get(p+"/storyboards").json()==before
        saved=accept(c,p,state,1).json()
        assert saved[0]["directorSkill"]["id"]=="h8" and saved[1:]==before[1:]
        assert accept(c,p,state,1).status_code==409
        assert step(c,p,state).status_code==409
        state=c.get(p+ROUTE).json()
        assert state["adopted"]==[1] and state["done"]==5 and state["total"]==8
        assert len(state["boards"])==1 and len(state["boards"][0]["groups"])==1
        assert accept(c,p,state,1).status_code==409 and len(model.shots)==5
        edit=dict(saved[0],expectedUpdatedAt=saved[0]["updatedAt"])
        edit["groups"][0]["purpose"]="保留此手改"
        c.put(p+"/storyboards/1",json=edit).raise_for_status()
    with TestClient(app) as c:
        state=finish(c,p,c.get(p+ROUTE).json())
        result=step(c,p,state,"adopt").json()
        assert result[0]["groups"][0]["purpose"]=="保留此手改"
        assert result[1]==before[1] and result[2]["directorSkill"]["id"]=="h8"
        assert c.get(p+ROUTE).json() is None and len(model.shots)==8
        history=c.get(p+"/storyboards/revisions").json()
        assert [r["episodes"] for r in history[:2]]==[[3],[1]]


def test_accept_then_discard_only_cancels_unpublished_groups(tmp_path):
    model=BoardModel()
    app=app_for(tmp_path,model)
    with TestClient(app) as c:
        p=setup(c,model,empty=True)
        state=start(c,p,c.get(LIB).json()[0],[1,2])
        for _ in range(4):
            state=step(c,p,state).json()
        model.fail=True
        state=step(c,p,state).json()
        assert state["error"] and state["done"]==4
        result=accept(c,p,state,1).json()
        state=c.get(p+ROUTE).json()
        assert state["error"] and state["done"]==4 and state["adopted"]==[1]
        step(c,p,state,"discard").raise_for_status()
        assert c.get(p+"/storyboards").json()==result and len(result)==1 and len(model.shots)==5
