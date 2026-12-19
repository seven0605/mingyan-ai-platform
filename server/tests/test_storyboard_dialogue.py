import json
import sqlite3

from fastapi.testclient import TestClient
from server.tests.test_director_boards import BoardModel, setup, start, step, ROUTE, LIB
from server.tests.test_longform import app_for
from server.storyboard_dialogue import bind_speech
from server.app import StoryboardGroup


LINE = "第一班车已经开走了，你还站在这里等谁？我看见信封上写着你的名字。"


def speech_fixture(root, model):
    with sqlite3.connect(root/"mingyan.sqlite3") as db:
        raw=db.execute("SELECT payload FROM project_screenplays").fetchone()[0]
        script=json.loads(raw)
        scene=script["episodes"][0]["scenes"][0]
        template=scene["beats"][0]
        scene["beats"]=[
            dict(template,estimatedSeconds=15),
            dict(template,kind="dialogue",speaker="值班员",text=LINE,estimatedSeconds=13),
            dict(template,kind="voiceover",speaker="值班员",text="“我听到了。”",estimatedSeconds=2),
            dict(template,estimatedSeconds=30),
        ]
        db.execute("UPDATE project_screenplays SET payload=?",(json.dumps(script),))
    group=model.boards[1]["groups"][1]
    seg=group["segments"][0]
    group.update(videoPrompt="横移到听者，远处传来车轮声。",keyDialogue="模型的错误摘要")
    group["segments"]=[dict(seg, startSeconds=a,endSeconds=b,sound="雨声") for a,b in [(0,4),(4,9),(9,15)]]


def test_long_dialogue_across_cuts_and_voiceover_are_bound_once(tmp_path):
    model=BoardModel()
    with TestClient(app_for(tmp_path,model)) as c:
        p=setup(c,model)
        speech_fixture(tmp_path,model)
        state=start(c,p,c.get(LIB).json()[1],[1])
        state=step(c,p,state).json()
        first=c.get(p+ROUTE).json()["boards"][0]["groups"][0]
        # Simulate a paused legacy task with no returned payload for the failed group.
        with sqlite3.connect(tmp_path/"mingyan.sqlite3") as db:
            db.execute("UPDATE director_board_runs SET payload=json_set(payload,'$.error','第 2 组未逐字保留原对白')")
        assert step(c,p,state).status_code==409
        state=step(c,p,state,retry=True).json()
        assert state["done"]==2 and not state["error"], state
        a,b=c.get(p+ROUTE).json()["boards"][0]["groups"]
        assert first==a and len(model.shots)==2
        assert b["keyDialogue"]=="值班员："+LINE+"\n值班员：“我听到了。”"
        assert b["videoPrompt"].count(LINE)==1 and "13–15秒 · 画外音，不驱动口型" in b["videoPrompt"]
        assert sum(s["sound"].count(LINE) for s in b["segments"])==1
        assert "延续第 1 条原声" in b["segments"][1]["sound"]
        assert "我听到了" in b["segments"][2]["sound"]
        assert "错误摘要" not in str(b)
        assert "原声时间轴" not in c.get(p+"/storyboards").json()[0]["groups"][1]["videoPrompt"]


def test_conflicting_dialogue_is_reviewable_without_a_new_charge(tmp_path):
    model=BoardModel()
    with TestClient(app_for(tmp_path,model)) as c:
        p=setup(c,model)
        speech_fixture(tmp_path,model)
        group=model.boards[1]["groups"][1]
        group["videoPrompt"]+="值班员说：“错词”"
        state=start(c,p,c.get(LIB).json()[1],[1])
        state=step(c,p,state).json()
        state=step(c,p,state).json()
        assert state["done"]==1 and state["error"]
        held=c.get(p+ROUTE).json()
        assert "错词" in held["review"]["videoPrompt"] and "held" not in held
        body=dict(id=state["id"], revision=state["revision"],
                  review=dict(videoPrompt="跟拍信纸滑落。",sounds=["雨滴","脚步","远处汽笛"]))
        repaired=c.post(p+ROUTE+"/advance",json=body).json()
        assert repaired["done"]==2 and not repaired["error"] and len(model.shots)==2
        assert c.post(p+ROUTE+"/advance",json=body).status_code==409
        body["revision"]=repaired["revision"]
        assert c.post(p+ROUTE+"/advance",json=body).status_code==409
        assert len(model.shots)==2
        board=c.get(p+ROUTE).json()["boards"][0]
        assert "错词" not in str(board) and LINE in board["groups"][1]["videoPrompt"]


def test_repeated_lines_with_different_speakers_keep_order(tmp_path):
    model=BoardModel()
    with TestClient(app_for(tmp_path,model)) as c:
        setup(c,model)
        group=StoryboardGroup.model_validate(model.boards[1]["groups"][1])
        units=[dict(text="走吧！",speaker=s,kind="dialogue",startSeconds=i*3,endSeconds=i*3+3)
               for i,s in enumerate(["甲","乙","甲"])]
        bind_speech(group,dict(sourceUnits=units,characters=["甲","乙"]))
        assert group.keyDialogue=="甲：走吧！\n乙：走吧！\n甲：走吧！"
        assert group.videoPrompt.count("走吧！")==3
