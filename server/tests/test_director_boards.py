from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
import sqlite3
import threading
import time

import httpx
from fastapi.testclient import TestClient

from server.tests.test_longform import app_for, revision
from server.tests.test_quick_draft import DirectModel, start_direct
from server.tests.test_storyboard_revisions import version

LIB = "/api/director-skills"
ROUTE = "/director-boards"


class BoardModel(DirectModel):
    delay = 0
    blocked = None
    bad = False

    def __init__(self):
        super().__init__()
        self.shots = []
        self.boards = {}

    def respond(self, req):
        data = json.loads(req.content)
        if "七维描述" not in data["messages"][0]["content"]:
            return super().respond(req)
        assert str(req.url) == "https://text.example.invalid/v1/chat/completions"
        assert "synthetic-test-only" not in str(data) and "tools" not in data
        assert "真人短剧V5" not in str(data)
        body = json.loads(data["messages"][1]["content"].split("\n", 1)[1])
        self.shots.append(body)
        if self.blocked:
            self.blocked[0].set()
            self.blocked[1].wait(5)
        if self.fail:
            return httpx.Response(503)
        time.sleep(self.delay)
        ep = body["episode"]["episodeNumber"]
        bp, = body["authoritativeGroupBlueprints"]
        group = dict(self.boards[ep]["groups"][bp["index"]-1], purpose="候选新镜头")
        if self.bad:
            group["endSeconds"] += 1
        content = dict(self.boards[ep], groups=[group], styleBible="模拟模型的光影规则")
        return httpx.Response(200, json={"choices":[{"message":{"content":json.dumps(content)}}]})


def setup(c, model, *, empty=False):
    prefix, state = start_direct(c, 3)
    state = c.post(prefix+"/longform/advance", json={**revision(state), "batch":True}).json()
    c.post(prefix+"/longform/publish", json={**revision(state), "asDraft":True}).raise_for_status()
    script = c.get(prefix+"/screenplay").json()
    c.post(prefix+"/screenplay/approve", json={"acceptCurrentDraft":True, "expectedUpdatedAt":script["updatedAt"]}).raise_for_status()
    script = c.get(prefix+"/screenplay").json()
    if empty:
        # Only the fake model needs fixtures. There are no published boards.
        boards = c.get(prefix+"/storyboards/semantic-preview").json()["boards"]
        assert c.get(prefix+"/storyboards").json()==[]
    else:
        boards = c.post(prefix+"/storyboards/quick-build/all", json=dict(screenplayUpdatedAt=script["updatedAt"],
                        targetModel="demo-video", aspectRatio="9:16")).json()
    model.boards = {b["episodeNumber"]:b for b in boards}
    assert not model.shots
    return prefix


def start(c, p, skill, nums):
    versions = {b["episodeNumber"]: b["updatedAt"] for b in c.get(p+"/storyboards").json()}
    body = dict(episodes=nums, skillId=skill["id"], skillVersion=skill["version"], targetModel="demo-video",
                aspectRatio="9:16", screenplayUpdatedAt=c.get(p+"/screenplay").json()["updatedAt"],
                versions={n:versions.get(n, "") for n in nums})
    r = c.post(p+ROUTE+"/estimate", json=body)
    assert r.is_success, r.text
    body["quote"] = r.json()["quote"]
    r = c.post(p+ROUTE+"/start", json=body)
    assert r.is_success, r.text
    assert c.post(p+ROUTE+"/start", json=body).status_code == 409
    return r.json()


def step(c, p, state, action="advance", retry=False):
    return c.post(p+ROUTE+"/"+action, json=dict(id=state["id"], revision=state["revision"], retry=retry))


def finish(c, p, state):
    for _ in range(state["total"]-state["done"]):
        r = step(c, p, state)
        assert r.is_success, r.text
        state = r.json()
        assert not state["error"], state
    return state


def test_import_validation_persistence_and_removal(tmp_path):
    with TestClient(app_for(tmp_path, BoardModel())) as c:
        for path, text in [("../a.md","a"), ("a.js","b"), ("b.txt","\0"), ("x.txt","a"*50000),
                           ("a.md","api_key=secret123"), ("/a.md","bad"), (".hidden/a.md","bad")]:
            assert c.post(LIB,json=dict(name="自用",files={path:text})).status_code == 422
        assert c.delete(LIB+"/v8").status_code == 409
        assert c.get(LIB+"/a8").status_code == 404
        data = dict(name="自用",files={"SKILL.md":"镜头甲","references/guide.txt":"镜头乙"})
        item = c.post(LIB,json=data).json()
        assert c.post(LIB,json=data).status_code == 409
    with TestClient(app_for(tmp_path, BoardModel())) as c:
        assert item in c.get(LIB).json()
        assert c.get(LIB+"/"+item["id"]).json()["text"] == "镜头甲\n\n镜头乙"
        assert c.delete(LIB+"/"+item["id"]).is_success
        assert item not in c.get(LIB).json()


def test_rules_reach_model_and_only_selected_episodes_change(tmp_path):
    model=BoardModel()
    with TestClient(app_for(tmp_path,model)) as c:
        p=setup(c,model)
        skills=c.get(LIB).json()
        assert [s["id"] for s in skills]==["v8","h8","a8"]
        for skill in skills:
            state=start(c,p,skill,[1])
            state=step(c,p,state).json()
            assert not state["error"], state
            req=model.shots[-1]
            ref=req["directorSkill"]
            assert ref["name"]==skill["name"] and "storyboard-"+skill["id"] in ref["text"]
            assert ("happywan" if skill["id"]=="h8" else "full-output") in ref["references"]
            assert req["fps"]==24 and req["aspectRatio"]=="9:16"
            assert step(c,p,state,"discard").is_success
        custom=c.post(LIB,json=dict(name="雨巷",files={"rules.md":"手持摄影 https://invalid.invalid"})).json()
        state=start(c,p,custom,[1,3])
        assert state["total"]==8
        state=finish(c,p,state)
        assert all(r["directorSkill"]==dict(name="雨巷",text="手持摄影 https://invalid.invalid") for r in model.shots[-8:])
        assert model.shots[-1]["continuityContext"] and not model.shots[-4]["continuityContext"]
        assert c.get(p+"/storyboards").json()==list(model.boards.values())
        assert len(c.get(p+ROUTE).json()["boards"])==2
        result=step(c,p,state,"adopt").json()
        assert result[0]["directorSkill"]==result[2]["directorSkill"]==custom
        assert result[1]==model.boards[2]
        edited=result[1];edited["groups"][0]["purpose"]="不可覆盖"
        c.put(p+"/storyboards/2",json=edited).raise_for_status()
        manual,history=c.get(p+"/storyboards/revisions").json()
        assert manual["episodes"]==[2] and "手改" in manual["label"]
        assert history["episodes"]==[1,3]
        restored=c.post(p+"/storyboards/revisions/"+history["id"]+"/restore",json=version(c,p)).json()["boards"]
        assert restored[1]["groups"][0]["purpose"]=="不可覆盖"
        assert restored[0]["directorSkill"] is None and restored[2]["directorSkill"] is None


def test_double_click_failure_retry_restart_and_stale_edit(tmp_path):
    model=BoardModel()
    app=app_for(tmp_path,model)
    with TestClient(app) as c:
        p=setup(c,model)
        state=start(c,p,c.get(LIB).json()[1],[2])
        other="/api/projects/"+c.post("/api/projects",json={"name":"隔离"}).json()["id"]
        assert step(c,other,state).status_code==409
        model.blocked=(threading.Event(),threading.Event())
        with ThreadPoolExecutor(1) as pool:
            work=pool.submit(step,c,p,state)
            assert model.blocked[0].wait(3)
            assert step(c,p,state).status_code==409
            assert step(c,p,state,"discard").status_code==409
            model.blocked[1].set()
            first=work.result().json()
        assert first["done"]==1 and len(model.shots)==1
        model.fail=True
        failed=step(c,p,first).json()
        assert failed["done"]==1 and failed["error"]
        assert step(c,p,failed).status_code==409 and step(c,p,first).status_code==409
    model.fail=False
    with TestClient(app) as c:
        state=c.get(p+ROUTE).json()
        model.bad=True
        state=step(c,p,state,retry=True).json()
        assert state["done"]==1 and "校验失败" in state["error"]
        model.bad=False
        state=finish(c,p,step(c,p,state,retry=True).json())
        assert [b["authoritativeGroupBlueprints"][0]["index"] for b in model.shots]==[1,2,2,2,3,4]
        before=model.boards[2]
        edit=dict(deepcopy(before),expectedUpdatedAt=before["updatedAt"])
        # An unfinished candidate now protects its base. Simulate a concurrent
        # legacy writer directly to keep the stale adoption regression covered.
        edit["groups"][0]["purpose"]="不应破坏暂存进度"
        assert c.put(p+"/storyboards/2",json=edit).status_code==409
        assert c.get(p+"/storyboards").json()[1]==before
        assert c.get(p+ROUTE).json()["revision"]==state["revision"]
        with sqlite3.connect(tmp_path/"mingyan.sqlite3") as db:
            db.execute("UPDATE project_storyboards SET updated_at='newer' WHERE episode_number=2")
        assert c.put(p+"/storyboards/2",json=edit).status_code==409
        assert step(c,p,state,"adopt").status_code==409


def test_missing_board_restore_and_model_change(tmp_path):
    model=BoardModel()
    with TestClient(app_for(tmp_path,model)) as c:
        p=setup(c,model)
        with sqlite3.connect(tmp_path/"mingyan.sqlite3") as db:
            db.execute("DELETE FROM project_storyboards WHERE episode_number=2")
        skill=c.get(LIB).json()[2]
        state=finish(c,p,start(c,p,skill,[2]))
        assert step(c,p,state,"adopt").is_success
        h=c.get(p+"/storyboards/revisions").json()[0]
        assert h["episodes"]==[2]
        assert c.post(p+"/storyboards/revisions/"+h["id"]+"/restore",json=version(c,p)).is_success
        assert [b["episodeNumber"] for b in c.get(p+"/storyboards").json()]==[1,3]
        state=start(c,p,skill,[1])
        with sqlite3.connect(tmp_path/"mingyan.sqlite3") as db:
            db.execute("UPDATE model_settings SET model='changed' WHERE kind='text'")
        assert step(c,p,state).status_code==409 and len(model.shots)==4


def test_service_restart_no_implicit_replay_or_replaced_skill(tmp_path):
    from server.tests.legacy_boards import create_fixture_app
    from server.tests.test_longform import Store
    model, store = BoardModel(), Store()

    def open_app():
        return TestClient(create_fixture_app(data_dir=tmp_path, static_dir=tmp_path/"missing", credential_store=store,
                                     model_transport=httpx.MockTransport(model.respond)))

    with open_app() as c:
        p=setup(c,model)
        skill=c.post(LIB,json=dict(name="夜景",files={"夜景.md":"低调光"})).json()
        state=start(c,p,skill,[3])
        done=step(c,p,state).json()
        assert done["done"]==1 and model.shots[0]["directorSkill"]["text"]=="低调光"
        with sqlite3.connect(tmp_path/"mingyan.sqlite3") as db:
            db.execute("UPDATE director_board_runs SET payload=json_set(payload,'$.running','old-instance')")
    with open_app() as c:
        state=c.get(p+ROUTE).json()
        assert state["done"]==1 and state["error"] and not state["running"]
        assert step(c,p,state).status_code==409 and len(model.shots)==1
        state=step(c,p,state,retry=True).json()
        assert state["done"]==2 and len(model.shots)==2
        assert c.delete(LIB+"/"+skill["id"]).status_code==409
        # The library may still go missing outside the app, e.g. after a project-only restore.
        with sqlite3.connect(tmp_path/"director-skills.sqlite3") as private:
            private.execute("DELETE FROM skills WHERE id=?", (skill["id"],))
        assert c.get(p+ROUTE).json()["missingSkill"]
        assert step(c,p,state).status_code==409 and len(model.shots)==2
        assert step(c,p,state,"discard").is_success


def test_unescaped_newline_in_model_prompt_keeps_text_and_rejects_truncation(tmp_path):
    class Multiline(BoardModel):
        def respond(self, request):
            response = super().respond(request)
            if "七维描述" not in json.loads(request.content)["messages"][0]["content"]:
                return response
            result = response.json()
            choice = result["choices"][0]
            text = choice["message"]["content"]
            choice["message"]["content"] = text.replace('"videoPrompt": "', '"videoPrompt": "整体设定\n分镜设计\t', 1)
            if len(self.shots) == 2:
                choice["finish_reason"] = "length"
            return httpx.Response(200, json=result)

    model = Multiline()
    with TestClient(app_for(tmp_path, model)) as c:
        p = setup(c, model)
        state = start(c, p, c.get(LIB).json()[1], [1])
        state = step(c, p, state).json()
        assert state["done"] == 1 and not state["error"]
        assert c.get(p+ROUTE).json()["boards"][0]["groups"][0]["videoPrompt"].startswith("整体设定\n分镜设计\t")
        state = step(c, p, state).json()
        assert "长度上限" in state["error"] and state["done"] == 1
        assert len(model.shots) == 2 and c.get(p+"/storyboards").json() == list(model.boards.values())


def test_batch_directly_from_approved_script_without_draft(tmp_path):
    model = BoardModel()
    with TestClient(app_for(tmp_path,model)) as c:
        p = setup(c,model,empty=True)
        skill = c.get(LIB).json()[0]
        state = finish(c,p,start(c,p,skill,[1,3]))
        assert c.get(p+"/storyboards").json() == []
        assert len(model.shots) == 8 and all(b["directorSkill"]["name"]==skill["name"] for b in model.shots)
        boards = step(c,p,state,"adopt").json()
        assert [b["episodeNumber"] for b in boards]==[1,3]
        assert all(b["directorSkill"]==skill and all(g["videoPrompt"] for g in b["groups"]) for b in boards)
