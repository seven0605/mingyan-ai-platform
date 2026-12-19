"""New episode selections are bound to exact content, including across restarts."""
import json
import sqlite3

from fastapi.testclient import TestClient
from server.director_skills import digest
from server.tests.test_director_boards import BoardModel, setup, start, step, finish, LIB, ROUTE, app_for
from server.tests.test_director_episode import accept


def replace_group(path, number):
    with sqlite3.connect(path) as db:
        raw=db.execute("SELECT payload FROM project_storyboards WHERE episode_number=?", (number,)).fetchone()[0]
        data=json.loads(raw)
        data["groups"][0]["purpose"]="另一窗口的手改，时间戳相同"
        db.execute("UPDATE project_storyboards SET payload=? WHERE episode_number=?", (json.dumps(data),number))


def test_same_time_changes_stop_requests_without_consuming_a_group(tmp_path):
    model=BoardModel()
    with TestClient(app_for(tmp_path,model)) as c:
        p=setup(c,model)
        skill=c.get(LIB).json()[0]
        b=model.boards[3]
        payload=dict(episodes=[3],skillId=skill["id"],skillVersion=skill["version"],targetModel="demo-video",
                     aspectRatio="9:16",screenplayUpdatedAt=c.get(p+"/screenplay").json()["updatedAt"],
                     versions={3:b["updatedAt"]},expectedBoardVersions={3:b["contentVersion"]})
        url=p+ROUTE+"/estimate"
        assert c.post(url,json={**payload,"expectedBoardVersions":{}}).status_code==409
        assert c.post(url,json={**payload,"episodes":[True]}).status_code==422
        estimate=c.post(url,json=payload).json()
        assert estimate["plan"]["expectedBoardVersions"]=={"3":b["contentVersion"]}
        replace_group(tmp_path/"mingyan.sqlite3",3)
        assert c.post(url,json=payload).status_code==409
        assert c.post(p+ROUTE+"/start",json={**estimate["plan"],"quote":estimate["quote"]}).status_code==409
        assert c.get(p+ROUTE).json() is None
        state=start(c,p,skill,[1])
        replace_group(tmp_path/"mingyan.sqlite3",1)
        assert step(c,p,state).status_code==409
        saved=c.get(p+ROUTE).json()
        assert saved["revision"]==state["revision"] and not model.shots and not saved["boards"]


def test_only_matching_complete_episodes_can_be_published(tmp_path):
    model=BoardModel()
    app=app_for(tmp_path,model)
    with TestClient(app) as c:
        p=setup(c,model)
        state=finish(c,p,start(c,p,c.get(LIB).json()[1],[1,3]))
        assert len(model.shots)==8
    with TestClient(app) as c:
        replace_group(tmp_path/"mingyan.sqlite3",3)
        before=c.get(p+"/storyboards").json()
        assert accept(c,p,state,True).status_code==422
        cursor={"id":state["id"],"revision":state["revision"]}
        assert c.post(p+ROUTE+"/adopt",json={**cursor,"episodeNumber":1}).status_code==422
        assert step(c,p,state,"adopt").status_code==409
        assert c.get(p+"/storyboards").json()==before
        assert c.get(p+"/storyboards/revisions").json()==[]
        result=accept(c,p,state,1).json()
        assert result[1:]==before[1:] and result[0]["directorSkill"]["id"]=="h8"
        paused=c.get(p+ROUTE).json()
        assert accept(c,p,paused,3).status_code==409
        assert c.get(p+ROUTE).json()==paused and len(model.shots)==8


def test_script_changed_with_same_stamp_blocks_adoption(tmp_path):
    model=BoardModel()
    with TestClient(app_for(tmp_path,model)) as c:
        p=setup(c,model)
        state=finish(c,p,start(c,p,c.get(LIB).json()[0],[2]))
        with sqlite3.connect(tmp_path/"mingyan.sqlite3") as db:
            db.execute("""UPDATE project_screenplays SET payload=json_set(payload,'$.episodes[1].title','已改名')""")
        assert accept(c,p,state,2).status_code==409
        view=c.get(p+ROUTE).json()
        assert view["screenplayChanged"] and view["done"]==4 and not c.get(p+"/storyboards/revisions").json()
        assert "guide" not in view and len(view["boards"][0]["groups"])==4


def test_legacy_checkpoint_quote_can_still_resume(tmp_path):
    model=BoardModel()
    app=app_for(tmp_path,model)
    with TestClient(app) as c:
        p=setup(c,model)
        state=step(c,p,start(c,p,c.get(LIB).json()[1],[1])).json()
        with sqlite3.connect(tmp_path/"mingyan.sqlite3") as db:
            old=json.loads(db.execute("SELECT payload FROM director_board_runs").fetchone()[0])
            channel=db.execute("SELECT model,base_url,updated_at,credential_bound FROM model_settings WHERE kind='text'").fetchone()
            old["plan"].pop("expectedBoardVersions")
            old["quote"]=digest([p.split("/")[-1],old["plan"],list(channel),old["counts"],old.pop("scriptHash")])
            db.execute("UPDATE director_board_runs SET payload=?",(json.dumps(old),))
    with TestClient(app) as c:
        now=c.get(p+ROUTE).json()
        assert now["revision"]==state["revision"] and now["done"]==1
        assert "expectedBoardVersions" not in now["plan"] and "screenplayChanged" not in now
        assert now["guide"]["episode"]==1 and len(now["guide"]["groups"])==4
        assert "scriptHash" not in now and "quote" not in now and "screenplayUnverified" not in now
        accept(c,p,finish(c,p,now),1).raise_for_status()
        assert len(model.shots)==4 and c.get(p+ROUTE).json() is None


def test_adoption_never_revalidates_outdated_asset_bindings(tmp_path):
    model=BoardModel()
    with TestClient(app_for(tmp_path,model)) as c:
        p=setup(c,model)
        skill=c.get(LIB).json()[1]
        stamp=c.get(p+"/screenplay").json()["updatedAt"]
        latest=max(b["updatedAt"] for b in model.boards.values())
        path=tmp_path/"mingyan.sqlite3"
        with sqlite3.connect(path) as db:
            db.execute("INSERT INTO project_assets VALUES (?,?,?,?,?)",(p.split("/")[-1],"{}",stamp,latest,"marker"))
        result=accept(c,p,finish(c,p,start(c,p,skill,[1])),1).json()
        with sqlite3.connect(path) as db:
            assert db.execute("SELECT storyboard_updated_at FROM project_assets").fetchone()==(result[0]["updatedAt"],)
            db.execute("UPDATE project_assets SET storyboard_updated_at='stale'")
        accept(c,p,finish(c,p,start(c,p,skill,[3])),3).raise_for_status()
        with sqlite3.connect(path) as db:
            assert db.execute("SELECT payload,updated_at,storyboard_updated_at FROM project_assets").fetchone()==("{}","marker","stale")


def test_group_guide_uses_bound_source_without_charging_or_storing_it(tmp_path):
    from server.tests.test_storyboard_dialogue import speech_fixture, LINE
    model=BoardModel()
    with TestClient(app_for(tmp_path,model)) as c:
        p=setup(c,model,empty=True)
        speech_fixture(tmp_path,model)
        skill=c.get(LIB).json()[1]
        body=dict(episodes=[1,3],versions={1:"",3:""},skillId=skill["id"],skillVersion=skill["version"],
                  targetModel="demo-video",aspectRatio="16:9",screenplayUpdatedAt=c.get(p+"/screenplay").json()["updatedAt"])
        result=c.post(p+ROUTE+"/estimate",json=body)
        assert result.headers["cache-control"]=="private, no-store"
        quote=result.json()
        assert quote["guide"]=={"episode":1,"groups":[
            dict(index=i,scene=1,start=(i-1)*15,end=i*15,voices=2 if i==2 else 0) for i in range(1,5)]}
        assert LINE not in str(quote) and "sourceUnits" not in str(quote)
        assert c.get(p+ROUTE).json() is None and not model.shots
        state=c.post(p+ROUTE+"/start",json={**body,"quote":quote["quote"]}).json()
        assert "guide" not in state and not model.shots
        for i in range(4):
            assert c.get(p+ROUTE).json()["guide"]==quote["guide"] and len(model.shots)==i
            state=step(c,p,state).json()
            assert state["done"]==i+1 and "guide" not in state
        assert c.get(p+ROUTE).json()["guide"]["episode"]==3
        assert c.get(p+"/storyboards").json()==[]
    with TestClient(app_for(tmp_path,model)) as c:
        assert c.get(p+ROUTE).json()["guide"]["episode"]==3
        with sqlite3.connect(tmp_path/"mingyan.sqlite3") as db:
            saved=db.execute("SELECT payload FROM director_board_runs").fetchone()[0]
            assert "guide" not in json.loads(saved)
            db.execute("UPDATE project_screenplays SET payload=payload || ' '")
        view=c.get(p+ROUTE).json()
        assert view["screenplayChanged"] and view["done"]==4 and "guide" not in view and len(model.shots)==4
        assert step(c,p,state).status_code==409 and len(model.shots)==4
        with sqlite3.connect(tmp_path/"mingyan.sqlite3") as db:
            assert saved==db.execute("SELECT payload FROM director_board_runs").fetchone()[0]


def test_group_guide_follows_plan_order_and_omits_completed_work(tmp_path):
    model=BoardModel()
    with TestClient(app_for(tmp_path,model)) as c:
        p=setup(c,model,empty=True)
        state=start(c,p,c.get(LIB).json()[0],[3,1])
        assert c.get(p+ROUTE).json()["guide"]["episode"]==3
        for _ in range(4):
            state=step(c,p,state).json()
        assert c.get(p+ROUTE).json()["guide"]["episode"]==1
        finish(c,p,state)
        view=c.get(p+ROUTE).json()
        assert "guide" not in view and view["done"]==8 and len(model.shots)==8


def test_legacy_source_not_assumed_on_same_time_or_changed_service(tmp_path):
    path=tmp_path/"mingyan.sqlite3"
    model=BoardModel()
    with TestClient(app_for(tmp_path,model)) as c:
        p=setup(c,model)
        state=step(c,p,start(c,p,c.get(LIB).json()[1],[1])).json()
        with sqlite3.connect(path) as db:
            db.execute("UPDATE director_board_runs SET payload=json_remove(payload,'$.scriptHash')")
            script=db.execute("SELECT payload FROM project_screenplays").fetchone()[0]
            stored=db.execute("SELECT payload FROM director_board_runs").fetchone()[0]
        verified=c.get(p+ROUTE).json()
        assert "guide" in verified and "quote" not in verified and "scriptHash" not in verified
        with sqlite3.connect(path) as db:
            db.execute("UPDATE project_screenplays SET payload=json_set(payload,'$.episodes[0].title','改名')")
        stale=c.get(p+ROUTE).json()
        assert stale["screenplayUnverified"] and "screenplayChanged" not in stale and "guide" not in stale
        assert stale["boards"]==verified["boards"] and stale["revision"]==state["revision"]
        assert step(c,p,state).status_code==409
        with sqlite3.connect(path) as db:
            db.execute("UPDATE project_screenplays SET payload=?",(script,))
            db.execute("UPDATE model_settings SET model='different-service' WHERE kind='text'")
        service=c.get(p+ROUTE).json()
        assert service==stale and "different-service" not in str(service)
        assert step(c,p,state).status_code==409 and len(model.shots)==1
        with sqlite3.connect(path) as db:
            assert db.execute("SELECT payload FROM director_board_runs").fetchone()[0]==stored


def test_legacy_adoption_rechecks_source_before_any_write(tmp_path):
    model = BoardModel()
    path = tmp_path / "mingyan.sqlite3"
    with TestClient(app_for(tmp_path, model)) as c:
        p = setup(c, model)
        state = finish(c, p, start(c, p, c.get(LIB).json()[1], [1, 3]))
        before = c.get(p + "/storyboards").json()
        with sqlite3.connect(path) as db:
            db.execute("UPDATE director_board_runs SET payload=json_remove(payload,'$.scriptHash')")
            script = db.execute("SELECT payload FROM project_screenplays").fetchone()[0]
            saved = db.execute("SELECT payload FROM director_board_runs").fetchone()[0]
        assert "screenplayUnverified" not in c.get(p + ROUTE).json()
        with sqlite3.connect(path) as db:
            db.execute("UPDATE project_screenplays SET payload=json_set(payload,'$.episodes[0].title','改名')")
        for response in (accept(c, p, state, 1), step(c, p, state, "adopt")):
            assert response.status_code == 409 and "无法核实旧任务" in response.text
        with sqlite3.connect(path) as db:
            assert db.execute("SELECT payload FROM director_board_runs").fetchone()[0] == saved
            db.execute("UPDATE project_screenplays SET payload=?", (script,))
        assert c.get(p + "/storyboards").json() == before
        assert c.get(p + "/storyboards/revisions").json() == []
        accept(c, p, state, 1).raise_for_status()
        with sqlite3.connect(path) as db:
            db.execute("UPDATE model_settings SET model='other' WHERE kind='text'")
        remaining = c.get(p + ROUTE).json()
        assert "screenplayUnverified" not in remaining and "scriptHash" not in remaining
        assert remaining["adopted"] == [1]
        accept(c, p, remaining, 3).raise_for_status()
        assert len(model.shots) == 8 and c.get(p + ROUTE).json() is None


def test_resumed_legacy_proof_survives_model_change_but_not_script_change(tmp_path):
    path = tmp_path / "mingyan.sqlite3"
    model = BoardModel()
    with TestClient(app_for(tmp_path, model)) as c:
        p = setup(c, model)
        state = step(c, p, start(c, p, c.get(LIB).json()[1], [1])).json()
        with sqlite3.connect(path) as db:
            db.execute("UPDATE director_board_runs SET payload=json_remove(payload,'$.scriptHash')")
        state = finish(c, p, state)
        with sqlite3.connect(path) as db:
            db.execute("UPDATE model_settings SET model='other' WHERE kind='text'")
            original = db.execute("SELECT payload FROM project_screenplays").fetchone()[0]
        assert "screenplayUnverified" not in c.get(p + ROUTE).json()
        with sqlite3.connect(path) as db:
            db.execute("UPDATE project_screenplays SET payload=json_set(payload,'$.episodes[0].title','已变化')")
        assert step(c, p, state, "adopt").status_code == 409
        assert c.get(p + ROUTE).json()["screenplayChanged"]
        with sqlite3.connect(path) as db:
            db.execute("UPDATE project_screenplays SET payload=?", (original,))
        step(c, p, state, "adopt").raise_for_status()
        assert len(model.shots) == 4
