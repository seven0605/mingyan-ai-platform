"""Durable orchestration of the existing project operations. No loopback HTTP."""
import base64
import hashlib
from types import SimpleNamespace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal
from fastapi import BackgroundTasks, HTTPException
from pydantic import BaseModel, Field
from server import production
from server.video_submission import current_batch_scope
from server.asset_automation import StartAssets
from server.longform import Setup, AdvanceStep, Publication, published_scope_issue


class StartFilm(BaseModel):
    sourceUpdatedAt: str
    kind: Literal["novel", "script"] = "novel"
    episodes: int = Field(default=1, ge=1, le=100)
    seconds: Literal[60,90,120,180] = 60
    ratio: Literal["9:16","16:9"] = "9:16"
    textFen: int = Field(default=0, ge=0, le=1000000)
    imageFen: int = Field(default=0, ge=0, le=1000000)
    acceptCharges: Literal[True]
    scriptOnly: bool = False
    boardToken: str | None = Field(default=None, max_length=64)


def board_status(db, pid):
    """A read-only handoff. Do not compile, publish, or disclose private candidate text."""
    script = db.execute("""SELECT s.*, p.updated_at AS current_plan, src.updated_at AS current_source
        FROM project_screenplays s LEFT JOIN project_script_plans p USING(project_id)
        LEFT JOIN project_sources src USING(project_id) WHERE s.project_id=?""", (pid,)).fetchone()
    if not db.execute("SELECT 1 FROM projects WHERE id=? AND NOT EXISTS (SELECT 1 FROM project_trash WHERE project_id=?)",
                      (pid,pid)).fetchone():
        raise HTTPException(404, "项目不存在或已在回收站中")
    summary = dict(stage="script", reason="", total=0, ready=0, missing=[], local=[], edited=[], candidate=None,
                   token=None, boardVersion=None)
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='director_board_runs'").fetchone():
        row = db.execute("SELECT payload FROM director_board_runs WHERE project_id=?", (pid,)).fetchone()
        if row:
            run = json.loads(row[0])
            summary["candidate"] = dict(done=run["done"], total=run["total"])
    if not script:
        summary["reason"] = "请先编写剧本。"
        return summary
    if (script["status"] != "approved" or script["current_source"] != script["source_updated_at"]
            or script["current_plan"] != script["plan_updated_at"]
            or published_scope_issue(db,pid,script["plan_updated_at"])):
        summary["reason"] = "请先核对并确认当前剧本。"
        return summary
    episodes = [SimpleNamespace(episodeNumber=ep["episodeNumber"]) for ep in json.loads(script["payload"])["episodes"]]
    scope, issue = current_batch_scope(db, pid, episodes)
    rows = db.execute("SELECT * FROM project_storyboards WHERE project_id=? ORDER BY episode_number",(pid,)).fetchall()
    boards = {r["episode_number"]:r for r in rows}
    summary.update(stage="storyboard", total=len(scope), boardVersion=max((r["updated_at"] for r in rows),default=None))
    for episode in scope:
        n = episode.episodeNumber
        row = boards.get(n)
        if not row or row["screenplay_updated_at"] != script["updated_at"]:
            summary["missing"].append(n)
            continue
        board = json.loads(row["payload"])
        if not board.get("groups") or any(not g.get("videoPrompt","").strip() for g in board["groups"]):
            summary["missing"].append(n)
            continue
        if board.get("manuallyEdited"):
            summary["edited"].append(n)
        elif row["model"].startswith("local-screenplay-compiler") and not board.get("directorSkill"):
            summary["local"].append(n)
            continue
        summary["ready"] += 1
    if summary["candidate"]:
        summary["reason"] = "还有导演候选版，请先续做或审片并采用。"
    elif issue or not scope:
        summary["reason"] = "剧集范围有变化，请先核对本批剧本。"
        summary["stage"] = "script"
    elif summary["ready"] != len(scope):
        summary["reason"] = "请在分镜工作台选择导演 Skill，生成并采用本批分镜头提示词。"
    elif any(r["screenplay_updated_at"] != script["updated_at"] for r in rows):
        summary["reason"] = "其他集还有旧剧本分镜，请先核对版本。"
    else:
        stamp = [script["updated_at"],[e.episodeNumber for e in scope],
                 [(r["episode_number"],r["updated_at"]) for r in rows]]
        summary.update(stage="ready", token=hashlib.sha256(json.dumps(stamp).encode()).hexdigest())
    return summary


def register(app, path, connect, now, *, source, screenplay, approve, library, extract,
             assets, longform, config, plan, queue, tunnel, verify, gateway_factory, use_library=lambda: False):
    def load(db, pid):
        row = db.execute('SELECT payload FROM film_runs WHERE project_id=?', (pid,)).fetchone()
        return json.loads(row[0]) if row else None

    def save(pid, state, stage, message, status="running"):
        state.update(stage=stage, message=message, status=status, updatedAt=now())
        with connect(path) as db:
            db.execute("UPDATE film_runs SET payload=? WHERE project_id=?", (json.dumps(state, ensure_ascii=False), pid))

    @app.get("/api/projects/{pid}/film/boards")
    def inspect_boards(pid: str):
        with connect(path) as db:
            db.execute("BEGIN")
            return board_status(db,pid)

    def require_boards(summary, token):
        if summary["stage"] != "ready":
            raise HTTPException(409, summary["reason"])
        if token is not None and token != summary["token"]:
            raise HTTPException(409, "本批分镜已有修改，请刷新后核对。")

    def check(pid, req, settings):
        src = source(pid)
        if not src or src.updatedAt != req.sourceUpdatedAt:
            raise HTTPException(409, "原文已更新，请刷新后重新开始")
        if req.scriptOnly:
            return src
        if settings != config():
            raise HTTPException(409, "视频配置发生变化，已暂停")
        return src

    def execute(pid, req, state, settings):
        gateway = None
        try:
            check(pid, req, settings)
            script = screenplay(pid)
            token = state.get("boardToken")
            if script:
                if req.scriptOnly or not token:
                    raise HTTPException(409, "项目已有剧本，请核对后再继续。")
                require_boards(inspect_boards(pid),token)
            elif token:
                raise HTTPException(409, "剧本已变化，请先核对。")
            if not req.scriptOnly:
                save(pid, state, 1, "正在验证视频模型权限和参考素材设置，尚未开始计费制作")
                verify()
                gateway = None if use_library() else gateway_factory()
                if gateway is not None:
                    try:
                        with TemporaryDirectory() as tmp:
                            pixel = Path(tmp) / "probe.png"
                            pixel.write_bytes(base64.b64decode(
                                "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="))
                            def notify(message, delay):
                                check(pid, req, settings)
                                if delay:
                                    save(pid, state, 1, message + "，尚未生成")
                            production.prepare_gateway(gateway, pid, {"probe": pixel}, notify, probe=True)
                    except (OSError, RuntimeError, ValueError) as exc:
                        reason = "被限流（429）" if "429" in str(exc) else "暂时不可用"
                        raise HTTPException(409, f"参考图通道{reason}，尚未调用生成模型，请稍后继续") from exc
            check(pid, req, settings)
            if not script:
                setup, advance, publish = longform
                run = setup(pid, Setup(generationMode="direct", workflow="chapter-batches",
                    episodeCount=req.episodes, chaptersPerBatch=10, targetSeconds=req.seconds,
                    sourceKind=req.kind))
                def revision():
                    return dict(runId=run["runId"], revision=run["revision"])
                while len(run["episodes"]) < req.episodes:
                    check(pid, req, settings)
                    before = len(run["episodes"])
                    save(pid, state, 1, f"正在整理剧本，已完成 {before}/{req.episodes} 集")
                    run = advance(pid, AdvanceStep(**revision(), batch=True))
                    if len(run["episodes"]) <= before:
                        raise HTTPException(409, "剧本未推进，请在原文与剧本查看已保存的回复")
                check(pid, req, settings)
                if screenplay(pid):
                    raise HTTPException(409, "另一窗口已有剧本，未覆盖。请先核对。")
                publish(pid, Publication(**revision(), asDraft=True))
                script = screenplay(pid)
                if script and script.status != "approved":
                    script = approve(pid, script.updatedAt)
                if not script or script.status != "approved":
                    raise HTTPException(409, "剧本已保存，请核对当前版本。")
                state.update(scriptVersion=script.updatedAt)
                save(pid, state, 2, "剧本已采用。请选导演 Skill 制作分镜，采用后再继续成片。", "paused")
                return
            if script.sourceUpdatedAt != req.sourceUpdatedAt or script.sourceScopeIssue:
                raise HTTPException(409, "已保存剧本与当前原文不一致，请在原文与剧本核对版本")
            check(pid, req, settings)
            summary = inspect_boards(pid)
            require_boards(summary, token)
            save(pid, state, 3, "正在核对整批人物、场景和道具")
            lib = library(pid)
            if not lib or lib.screenplayUpdatedAt != script.updatedAt or lib.storyboardUpdatedAt != summary["boardVersion"]:
                lib = extract(pid)
            if any(not a.referenceImages for a in lib.items):
                check(pid, req, settings)
                require_boards(inspect_boards(pid),token)
                save(pid, state, 3, "正在补齐资产资料并生成缺图，已有图片保留")
                bg = BackgroundTasks()
                assets[0](pid, StartAssets(expectedUpdatedAt=lib.updatedAt), bg)
                for task in bg.tasks:
                    task.func(*task.args, **task.kwargs)
                result = assets[1](pid)
                if not result or result["status"] != "completed":
                    raise HTTPException(409, (result or {}).get('error') or '资产尚未完成，请查看资产工作台')
            check(pid, req, settings)
            if screenplay(pid).updatedAt != script.updatedAt:
                raise HTTPException(409, '采用的剧本已变化，请检查分镜')
            save(pid, state, 3, "正在核对已采用分镜和参考图")
            preview = plan(pid)
            require_boards(inspect_boards(pid),token)
            bg = BackgroundTasks()
            jobs = queue(pid, bg, preview)
            state.update(scriptVersion=script.updatedAt, boardVersion=preview.storyboardUpdatedAt,
                         assetVersion=preview.assetLibraryUpdatedAt)
            state["batchId"] = jobs[0].batchId
            save(pid, state, 4, "视频制作中，完成后将自动粗剪")
            for task in bg.tasks:
                task.func(*task.args, gateway=gateway, **task.kwargs)
            with connect(path) as db:
                row = db.execute("SELECT status FROM local_video_exports WHERE project_id=? AND batch_id=? ORDER BY rowid DESC LIMIT 1", (pid,state['batchId'])).fetchone()
                error = db.execute("SELECT error FROM video_generation_jobs WHERE project_id=? AND batch_id=? AND status!='completed' ORDER BY rowid LIMIT 1", (pid,state['batchId'])).fetchone()
            if not row or row[0] != "completed":
                raise HTTPException(409, (error and error[0]) or "请到任务中心核对本批，已完成视频可在成片导出中粗剪")
            save(pid, state, 5, "粗剪已完成，可预览或下载 MP4", "completed")
        except HTTPException as exc:
            save(pid, state, state['stage'], str(exc.detail), "paused")
        except Exception as exc:
            save(pid, state, state['stage'], f"本步未完成（{type(exc).__name__}），已保留进度", "paused")

        finally:
            if gateway is not None:
                gateway.stop()

    @app.get("/api/projects/{pid}/film/production")
    def production_status(pid: str):
        with connect(path) as db:
            return production.progress(db, pid)

    @app.get("/api/projects/{pid}/film")
    def progress(pid: str):
        with connect(path) as db:
            state = load(db, pid)
            if state and state.get('batchId'):
                args = (pid, state['batchId'])
                total, done = db.execute("SELECT COUNT(*),SUM(status='completed') FROM video_generation_jobs WHERE project_id=? AND batch_id=?",args).fetchone()
                state.update(total=total, done=done or 0)
                exp = db.execute('SELECT status,payload FROM local_video_exports WHERE project_id=? AND batch_id=? ORDER BY rowid DESC LIMIT 1',args).fetchone()
                if exp and exp[0]=='completed':
                    state.update(stage=5,status='completed',message='粗剪已完成，可预览或下载 MP4')
                elif exp and exp[0] in ('queued','running'):
                    detail = json.loads(exp[1])
                    state.update(stage=5, status="running", message=detail["stage"])
                elif exp and exp[0] in ('failed','interrupted'):
                    state.update(stage=5, status="paused", message=json.loads(exp[1]).get("error") or "可免费重试本地粗剪")
            return state

    @app.post("/api/projects/{pid}/film")
    def start(pid: str, request: StartFilm, background: BackgroundTasks):
        settings = None if request.scriptOnly else config()
        check(pid, request, settings)
        if not request.scriptOnly and not use_library() and not tunnel.cloudflared_path():
            raise HTTPException(409, "临时素材通道未安装，尚未调用模型")
        with connect(path) as db:
            db.execute("BEGIN IMMEDIATE")
            current = load(db, pid)
            if current and current["status"] == "running":
                return current
            summary = board_status(db,pid)
            existing = db.execute("SELECT 1 FROM project_screenplays WHERE project_id=?", (pid,)).fetchone()
            if existing:
                if request.scriptOnly:
                    raise HTTPException(409, "已有剧本，请核对后再继续。")
                require_boards(summary, request.boardToken)
            elif request.boardToken or summary["candidate"]:
                raise HTTPException(409, "剧本或候选进度有变化，请核对后再继续。")
            if (current and current["status"] == "completed" and
                    all(current.get("options",{}).get(key)==value for key,value in
                        request.model_dump(exclude={"boardToken","scriptOnly"}).items())):
                lib = library(pid)
                if (lib and current.get("scriptVersion") == getattr(screenplay(pid), "updatedAt", None)
                        and current.get("boardVersion") == lib.storyboardUpdatedAt == summary["boardVersion"]
                        and current.get("assetVersion") == lib.updatedAt):
                    return current
            state = dict(status="running", stage=1, updatedAt=now(), message="准备本批制作", options=request.model_dump(), boardToken=summary["token"])
            db.execute("INSERT OR REPLACE INTO film_runs VALUES(?,?)", (pid,json.dumps(state,ensure_ascii=False)))
        background.add_task(execute, pid, request, state.copy(), settings)
        return state
