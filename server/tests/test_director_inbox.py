from concurrent.futures import ThreadPoolExecutor
import json
import sqlite3
import threading

from fastapi.testclient import TestClient

from server.tests.test_director_boards import BoardModel, LIB, ROUTE, app_for, finish, setup, start, step

INBOX = "/api/director/board-inbox"


def test_inbox_across_projects_partial_adoption_and_trash(tmp_path):
    model = BoardModel()
    with TestClient(app_for(tmp_path, model)) as c:
        assert c.get(INBOX).json() == {}
        p = setup(c, model)
        pid = p.split("/")[-1]
        skill = c.post(LIB, json=dict(name="雨巷", files={"规则.md":"跟随雨滴"})).json()
        state = start(c, p, skill, [1,3])
        for _ in range(state["counts"]["1"]):
            state = step(c, p, state).json()
        c.post(p+ROUTE+"/adopt-episode", json=dict(id=state["id"], revision=state["revision"], episodeNumber=1)).raise_for_status()
        state = c.get(p+ROUTE).json()
        for _ in range(14):
            c.post("/api/projects", json=dict(name="雨巷")).raise_for_status()
        before = len(model.shots)
        result = c.get(INBOX)
        assert result.headers["cache-control"] == "private, no-store"
        assert result.json() == {pid:dict(state="paused",done=4,total=8,episode=3,group=1,adopted=1,skill="custom")}
        assert c.get(p+ROUTE).json() == state and len(model.shots) == before
        c.delete(p).raise_for_status()
        assert c.get(INBOX).json() == {}
        c.post("/api/project-trash/"+pid+"/restore").raise_for_status()
        assert c.get(INBOX).json() == result.json()
        final = finish(c, p, state)
        assert c.get(INBOX).json()[pid] == dict(state="ready", done=8, total=8, episode=None, group=None, adopted=1, skill="custom")
        c.post(p+ROUTE+"/adopt", json=dict(id=final["id"], revision=final["revision"])).raise_for_status()
        assert c.get(INBOX).json() == {}


def test_inbox_liveness_interruption_and_corruption_are_read_only(tmp_path):
    model = BoardModel()
    with TestClient(app_for(tmp_path, model)) as c:
        p = setup(c, model, empty=True)
        pid = p.split("/")[-1]
        state = start(c, p, c.get(LIB).json()[1], [2])
        model.blocked = threading.Event(), threading.Event()
        with ThreadPoolExecutor() as pool:
            job = pool.submit(step, c, p, state)
            assert model.blocked[0].wait(4)
            try:
                assert c.get(INBOX).json()[pid] == dict(state="running", done=0, total=4, episode=2, group=1, adopted=0, skill="h8")
            finally:
                model.blocked[1].set()
            job.result().raise_for_status()
        other = c.post("/api/projects", json=dict(name="同名")).json()["id"]
        with sqlite3.connect(tmp_path/"mingyan.sqlite3") as db:
            db.execute("INSERT INTO director_board_runs VALUES (?,?)", (other, "{"))
            row = json.loads(db.execute("SELECT payload FROM director_board_runs WHERE project_id=?", (pid,)).fetchone()[0])
            def change(expected, **fields):
                data = json.dumps({**row, **fields})
                db.execute("UPDATE director_board_runs SET payload=? WHERE project_id=?", (data, pid))
                db.commit()
                assert c.get(INBOX).json() == {
                    other:dict(state="unavailable"),
                    pid:dict(state=expected,done=1,total=4,episode=2,group=2,adopted=0,skill="h8")}
                assert db.execute("SELECT payload FROM director_board_runs WHERE project_id=?", (pid,)).fetchone()[0] == data
            change("interrupted", running="dead-instance")
            change("check", error="未知回复")
            change("review", repairText="暂存私有回复", error="请检查")
            change("review", held={"board":"暂存"}, error="请检查")
            change("take", takeFailures={"2/1":{"error":"重拍中断"}})
            change("changed", plan={**row["plan"], "versions":{"2":"new"}})
            db.execute("UPDATE project_screenplays SET status='draft' WHERE project_id=?", (pid,))
            change("locked")
        assert len(model.shots) == 1
