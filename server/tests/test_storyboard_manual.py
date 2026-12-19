"""Edit checkpoints, paused scopes and asset bindings. Isolated fixture database."""
import json
import sqlite3

from fastapi.testclient import TestClient
from server.tests.test_longform import app_for
from server.tests.test_director_boards import BoardModel, setup, start, step, ROUTE, LIB
from server.tests.test_director_episode import accept
from server.tests.test_one_click_video import VideoModel, seed_video
from server.tests.test_storyboard_revisions import version


def edit(c,p,n,word):
    b = c.get(p+"/storyboards").json()[n-1]
    b["groups"][1]["videoPrompt"] = word
    return c.put(p+f"/storyboards/{n}",json=dict(b,expectedContentVersion=b["contentVersion"],expectedUpdatedAt=b["updatedAt"]))


def restore(c,p,rev):
    boards = c.get(p+"/storyboards").json()
    return c.post(p+"/storyboards/revisions/"+rev["id"]+"/restore",json={
        **version(c,p),"expectedBoardVersions":{b["episodeNumber"]:b["contentVersion"] for b in boards}})


def test_scoped_edit_checkpoint_restore_and_redo_leave_other_episodes_and_progress_alone(tmp_path):
    model = BoardModel()
    with TestClient(app_for(tmp_path,model)) as c:
        p = setup(c,model)
        run = start(c,p,c.get(LIB).json()[1],[1,3])
        for _ in range(5):
            run = step(c,p,run).json()
        adopted = accept(c,p,run,1).json()[0]
        paused = c.get(p+ROUTE).json()
        result = edit(c,p,1,"手改的长焦画面")
        assert result.is_success, result.text
        after = result.json()
        assert after["manuallyEdited"] and after["editedPromptIndices"]==[2]
        assert after["directorSkill"]==adopted["directorSkill"]
        assert after["contentVersion"]!=adopted["contentVersion"]
        rev = c.get(p+"/storyboards/revisions").json()[0]
        assert rev["episodes"]==[1] and rev["label"]=="手改第 2 组前"
        assert edit(c,p,3,"保留暂停进度").status_code==409
        other = edit(c,p,2,"另一集的对白").json()
        undone = restore(c,p,rev).json()
        assert undone["boards"][0]["groups"]==adopted["groups"]
        assert not undone["boards"][0]["manuallyEdited"] and undone["boards"][1]==other
        redone = restore(c,p,{"id":undone["backupRevisionId"]}).json()["boards"]
        assert redone[0]["groups"]==after["groups"] and redone[0]["editedPromptIndices"]==[2]
        assert redone[1]==other and c.get(p+ROUTE).json()==paused
        assert len(model.shots)==5
        assert step(c,p,paused).json()["done"]==6


def test_stale_edit_or_history_cannot_overwrite_same_stamp_or_active_candidate(tmp_path):
    model = BoardModel()
    with TestClient(app_for(tmp_path,model)) as c:
        p = setup(c,model)
        old = c.get(p+"/storyboards").json()[0]
        noop = c.put(p+"/storyboards/1",json=old)
        assert noop.json()==old and c.get(p+"/storyboards/revisions").json()==[]
        first = edit(c,p,1,"上次保存").json()
        rev, = c.get(p+"/storyboards/revisions").json()
        run = start(c,p,c.get(LIB).json()[1],[1,2])
        assert restore(c,p,rev).status_code==409
        assert c.get(p+ROUTE).json()["revision"]==run["revision"]
        step(c,p,run,"discard").raise_for_status()
        with sqlite3.connect(tmp_path/"mingyan.sqlite3") as db:
            payload = json.loads(db.execute("SELECT payload FROM project_storyboards WHERE episode_number=1").fetchone()[0])
            payload["groups"][1]["videoPrompt"]="另一窗口的内容"
            db.execute("UPDATE project_storyboards SET payload=? WHERE episode_number=1",(json.dumps(payload),))
        request = dict(first,expectedUpdatedAt=first["updatedAt"],expectedContentVersion=first["contentVersion"])
        assert c.put(p+"/storyboards/1",json=request).status_code==409
        failed = c.post(p+"/storyboards/revisions/"+rev["id"]+"/restore",json={
            **version(c,p),"expectedBoardVersions":{1:first["contentVersion"]}})
        assert failed.status_code==409
        assert c.get(p+"/storyboards").json()[0]["groups"][1]["videoPrompt"]=="另一窗口的内容"
        assert c.get(p+"/storyboards/revisions").json()==[rev] and not model.shots


def test_manual_prompt_keeps_current_assets_but_never_revives_stale_library(tmp_path):
    model = VideoModel(tmp_path)
    with TestClient(app_for(tmp_path,model)) as c:
        p,*_ = seed_video(c,tmp_path,2)
        calls = list(model.network)
        def library():
            with sqlite3.connect(tmp_path/"mingyan.sqlite3") as db:
                return db.execute("SELECT payload,updated_at,storyboard_updated_at FROM project_assets").fetchone()
        before = library()
        saved = edit(c,p,1,"前景虚化，转焦至远处列车").json()
        assert library()==(*before[:2],saved["updatedAt"])
        with sqlite3.connect(tmp_path/"mingyan.sqlite3") as db:
            db.execute("UPDATE project_assets SET storyboard_updated_at='stale'")
        edit(c,p,1,"倒影在雨中晃动").raise_for_status()
        assert library()==(*before[:2],"stale")
        assert model.network==calls
