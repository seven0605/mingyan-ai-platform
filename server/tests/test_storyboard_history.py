"""History reads and scoped restores never need a real project or provider."""
import json
import sqlite3
from fastapi.testclient import TestClient

from server.tests.test_longform import app_for
from server.tests.test_director_boards import BoardModel, setup, LIB, start, step, finish, ROUTE
from server.tests.test_one_click_video import VideoModel, seed_video
from server.tests.test_storyboard_manual import edit
from server.tests.test_storyboard_revisions import version


def params(c, p, rev, n):
    boards = c.get(p+"/storyboards").json()
    return dict(**version(c,p), episodeNumber=n, expectedRevisionVersion=rev["revisionVersion"],
                expectedBoardVersions={b["episodeNumber"]:b["contentVersion"] for b in boards})


def adopt(c,p,numbers):
    state=finish(c,p,start(c,p,c.get(LIB).json()[1],numbers))
    step(c,p,state,"adopt").raise_for_status()
    return c.get(p+"/storyboards/revisions").json()[0]


def test_restore_one_while_sibling_paused_and_undo_preserve_every_other_edit(tmp_path):
    model=BoardModel()
    with TestClient(app_for(tmp_path,model)) as c:
        p=setup(c,model)
        first=edit(c,p,1,"旧版第一集的第二组").json()
        rev=adopt(c,p,[1,3])
        second=edit(c,p,2,"不在本次范围").json()
        third=edit(c,p,3,"第三集的手改不能动").json()
        paused=step(c,p,start(c,p,c.get(LIB).json()[0],[3])).json()
        url=p+"/storyboards/revisions/"+rev["id"]
        before=c.get(p+"/storyboards").json()
        saved=c.get(p+"/storyboards/revisions").json()
        assert rev["episodes"]==[1,3] and rev["emptyEpisodes"]==[]
        assert "旧版第一集" not in str(saved)
        read=c.get(url+"/episodes/1")
        assert read.is_success and read.json()["board"]==first
        assert read.json()["revisionVersion"]==rev["revisionVersion"]
        assert "第三集的手改" not in read.text
        assert c.get(url+"/episodes/2").status_code==404
        other=c.post("/api/projects",json={"name":"同名隔离"}).json()["id"]
        assert c.get("/api/projects/"+other+"/storyboards/revisions/"+rev["id"]+"/episodes/1").status_code==404
        assert c.post(url+"/restore",json=version(c,p)).status_code==409
        assert c.post(url+"/restore",json=params(c,p,rev,3)).status_code==409
        assert c.get(p+"/storyboards/revisions").json()==saved
        result=c.post(url+"/restore",json=params(c,p,rev,1)).json()
        assert result["boards"][0]["groups"]==first["groups"] and result["boards"][0]["manuallyEdited"]
        assert result["boards"][1:]==[second,third]
        undo=c.get(p+"/storyboards/revisions").json()[0]
        assert undo["episodes"]==[1] and undo["id"]==result["backupRevisionId"]
        back=c.post(p+"/storyboards/revisions/"+undo["id"]+"/restore",json=params(c,p,undo,1)).json()
        assert back["boards"][0]["groups"]==before[0]["groups"] and back["boards"][1:]==[second,third]
        assert c.get(p+ROUTE).json()["revision"]==paused["revision"]
        assert len(model.shots)==9


def test_empty_episode_is_explicit_and_unknown_scope_never_turns_into_whole_batch(tmp_path):
    model=BoardModel()
    with TestClient(app_for(tmp_path,model)) as c:
        p=setup(c,model,empty=True)
        rev=adopt(c,p,[1,3])
        before=c.get(p+"/storyboards").json()
        url=p+"/storyboards/revisions/"+rev["id"]
        assert rev["emptyEpisodes"]==[1,3] and rev["groupCount"]==0
        assert c.get(url+"/episodes/3").json()["board"] is None
        body=params(c,p,rev,3)
        for change in ({"episodeNumber":None},{"episodeNumber":False},{"episodeNumber":"1"},{"episodeNumber":2},
                       {"expectedRevisionVersion":None},{"expectedBoardVersions":{}},{"expectedRevisionVersion":"old"}):
            assert c.post(url+"/restore",json={**body,**change}).status_code in (409,422)
        assert c.post(url+"/restore",json=dict(**version(c,p),episodeNumbers=[3])).status_code==422
        assert c.get(p+"/storyboards").json()==before
        assert c.get(p+"/storyboards/revisions").json()==[rev]
        assert c.post(url+"/restore",json=body).json()["boards"]==before[:1]
        undo=c.get(p+"/storyboards/revisions").json()[0]
        assert undo["episodes"]==[3] and not undo["emptyEpisodes"]
        again=c.post(p+"/storyboards/revisions/"+undo["id"]+"/restore",json=params(c,p,undo,3)).json()["boards"]
        assert again[1]["groups"]==before[1]["groups"] and again[0]==before[0]


def test_preview_redaction_and_stale_history_cannot_replace_current_script(tmp_path):
    model=BoardModel()
    with TestClient(app_for(tmp_path,model)) as c:
        p=setup(c,model)
        rev=adopt(c,p,[1,2])
        url=p+"/storyboards/revisions/"+rev["id"]
        orig=c.get(p+"/storyboards").json()
        with sqlite3.connect(tmp_path/"mingyan.sqlite3") as db:
            payload=json.loads(db.execute("SELECT payload FROM storyboard_revisions WHERE id=?",(rev["id"],)).fetchone()[0])
            row=payload["rows"][0]
            b=json.loads(row["payload"])
            b["directorSkill"]=dict(id="external",name="私有",version="1",builtin=False,rules="不可展示的规则")
            row.update(payload=json.dumps(b),screenplay_updated_at="another-script")
            db.execute("UPDATE storyboard_revisions SET payload=? WHERE id=?",(json.dumps(payload),rev["id"]))
        assert c.post(url+"/restore",json=params(c,p,rev,2)).status_code==409
        fresh=c.get(p+"/storyboards/revisions").json()[0]
        preview=c.get(url+"/episodes/1")
        assert preview.is_success and "不可展示的规则" not in preview.text
        assert fresh["incompatibleEpisodes"]==[1]
        assert c.post(url+"/restore",json=params(c,p,fresh,1)).status_code==409
        assert c.post(url+"/restore",json=version(c,p)).status_code==409
        with sqlite3.connect(tmp_path/"mingyan.sqlite3") as db:
            payload["rows"][1]["project_id"]="wrong"
            db.execute("UPDATE storyboard_revisions SET payload=? WHERE id=?",(json.dumps(payload),rev["id"]))
        assert c.get(p+"/storyboards/revisions").json()[0]["unreadable"]
        assert c.get(url+"/episodes/2").status_code==409
        assert c.post(url+"/restore",json=version(c,p)).status_code==409
        assert c.get(p+"/storyboards").json()==orig and len(model.shots)==8


def test_old_full_snapshot_can_restore_one_without_reviving_stale_assets(tmp_path):
    model=VideoModel(tmp_path)
    with TestClient(app_for(tmp_path,model)) as c:
        p,*_=seed_video(c,tmp_path,2)
        original=c.get(p+"/storyboards").json()
        c.post(p+"/storyboards/adopt-semantic",json=version(c,p)).raise_for_status()
        rev=c.get(p+"/storyboards/revisions").json()[0]
        edit(c,p,2,"第二集手改后对照旧版").raise_for_status()
        before=c.get(p+"/storyboards").json()
        with sqlite3.connect(tmp_path/"mingyan.sqlite3") as db:
            db.execute("UPDATE project_assets SET storyboard_updated_at='obsolete'")
            assets=db.execute("SELECT * FROM project_assets").fetchall()
        url=p+"/storyboards/revisions/"+rev["id"]
        result=c.post(url+"/restore",json=params(c,p,rev,2)).json()["boards"]
        assert result[0]==before[0] and result[1]["groups"]==original[1]["groups"]!=before[1]["groups"]
        with sqlite3.connect(tmp_path/"mingyan.sqlite3") as db:
            assert db.execute("SELECT * FROM project_assets").fetchall()==assets
