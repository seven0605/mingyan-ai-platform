"""Durable orchestration of the existing project operations. No loopback HTTP."""
import base64
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal
from fastapi import BackgroundTasks, HTTPException
from pydantic import BaseModel, Field
from server import happywan, production
from server.asset_automation import StartAssets
from server.longform import Setup, AdvanceStep, Publication


class StartFilm(BaseModel):
    sourceUpdatedAt: str
    kind: Literal["novel", "script"] = "novel"
    episodes: int = Field(default=1, ge=1, le=100)
    seconds: Literal[60,90,120,180] = 60
    ratio: Literal["9:16","16:9"] = "9:16"
    textFen: int = Field(default=0, ge=0, le=1000000)
    imageFen: int = Field(default=0, ge=0, le=1000000)
    acceptCharges: Literal[True]


def register(app, path, connect, now, *, source, screenplay, approve, boards, library, extract,
             assets, longform, config, plan, queue, tunnel, verify, gateway_factory):
    def load(db, pid):
        row = db.execute('SELECT payload FROM film_runs WHERE project_id=?', (pid,)).fetchone()
        return json.loads(row[0]) if row else None

    def save(pid, state, stage, message, status="running"):
        state.update(stage=stage, message=message, status=status, updatedAt=now())
        with connect(path) as db:
            db.execute("UPDATE film_runs SET payload=? WHERE project_id=?", (json.dumps(state, ensure_ascii=False), pid))

    def check(pid, req, settings):
        src = source(pid)
        if not src or src.updatedAt != req.sourceUpdatedAt:
            raise HTTPException(409, "原文已更新，请刷新后重新开始")
        current = config()
        if current != settings:
            raise HTTPException(409, "视频配置发生变化，已暂停")
        return src

    def execute(pid, req, state, settings):
        gateway = None
        try:
            check(pid, req, settings)
            script = screenplay(pid)
            if not script and (not req.textFen or not req.imageFen):
                raise HTTPException(409, "首次制作请填写文本和图片单次费用预留，尚未调用模型")
            save(pid, state, 1, "正在验证视频模型权限和参考图通道，尚未开始计费制作")
            verify()
            gateway = gateway_factory()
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
                publish(pid, Publication(**revision(), asDraft=True))
                script = screenplay(pid)
            if not script or script.sourceUpdatedAt != req.sourceUpdatedAt or script.sourceScopeIssue:
                raise HTTPException(409, "已保存剧本与当前原文不一致，请在原文与剧本核对版本")
            if script.status != 'approved':
                script = approve(pid, script.updatedAt)
            check(pid, req, settings)
            save(pid, state, 2, "正在核对整批人物、场景和道具")
            shots = boards(pid, script.updatedAt, settings.model, req.ratio)
            lib = library(pid)
            if not lib or lib.screenplayUpdatedAt != script.updatedAt or lib.storyboardUpdatedAt != max(s.updatedAt for s in shots):
                lib = extract(pid)
            if any(not a.referenceImages for a in lib.items):
                check(pid, req, settings)
                save(pid, state, 2, "正在补齐资产资料并生成缺图，已有图片保留")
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
            save(pid, state, 3, "正在按苏沐 H8 编排镜头并核对参考图")
            preview = plan(pid)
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
        settings = config()
        check(pid, request, settings)
        if not tunnel.cloudflared_path():
            raise HTTPException(409, "临时素材通道未安装，尚未调用模型")
        with connect(path) as db:
            db.execute("BEGIN IMMEDIATE")
            current = load(db, pid)
            if current and current["status"] == "running":
                return current
            if current and current["status"] == "completed" and current["options"] == request.model_dump():
                lib = library(pid)
                if (lib and current.get("scriptVersion") == getattr(screenplay(pid), "updatedAt", None)
                        and current.get("boardVersion") == lib.storyboardUpdatedAt
                        and current.get("assetVersion") == lib.updatedAt):
                    return current
            state = dict(status="running", stage=1, updatedAt=now(), message="准备本批制作", options=request.model_dump())
            db.execute("INSERT OR REPLACE INTO film_runs VALUES(?,?)", (pid,json.dumps(state,ensure_ascii=False)))
        background.add_task(execute, pid, request, state.copy(), settings)
        return state
