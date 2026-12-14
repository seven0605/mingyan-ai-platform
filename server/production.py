"""Persistent, project-scoped progress. No credentials and no paid retries."""
from collections import Counter
from datetime import datetime, timezone
from time import sleep, time

import httpx
from fastapi import HTTPException
from pydantic import BaseModel, Field


class Resume(BaseModel):
    expectedFen: int = Field(ge=0, strict=True)
    expectedCount: int = Field(ge=1, strict=True)


def initialize(db):
    db.execute("""CREATE TABLE IF NOT EXISTS image_submission_guard(
        job_id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        asset_id TEXT NOT NULL, UNIQUE(project_id,asset_id))""")
    db.execute("""CREATE TABLE IF NOT EXISTS production_batches(
        batch_id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        started TEXT NOT NULL, message TEXT NOT NULL DEFAULT '', retry_at INTEGER NOT NULL DEFAULT 0,
        recoveries INTEGER NOT NULL DEFAULT 0, boards TEXT, assets TEXT)""")


def register(db, pid, bid, stamp, boards=None, assets=None):
    db.execute("INSERT INTO production_batches(project_id,batch_id,started,boards,assets) VALUES(?,?,?,?,?)",
               (pid, bid, stamp, boards, assets))


def require_current(db, pid, bid):
    versions = db.execute("SELECT boards,assets FROM production_batches WHERE project_id=? AND batch_id=?",
                          (pid, bid)).fetchone()
    if not versions or not versions[0]:
        return
    current = db.execute("""SELECT (SELECT MAX(updated_at) FROM project_storyboards WHERE project_id=?),
                                   (SELECT updated_at FROM project_assets WHERE project_id=?)""", (pid,pid)).fetchone()
    if tuple(current) != tuple(versions):
        raise HTTPException(409, "分镜或资产已变化，未提交剩余镜头，请核对当前版本")


def guard_image(db, job):
    if not db.execute("""INSERT OR IGNORE INTO image_submission_guard(job_id,project_id,asset_id)
        VALUES(?,?,?)""", (job["id"],job["project_id"],job["asset_id"])).rowcount:
        raise HTTPException(409, "图片提交结果未知，请先核对服务商任务记录")


def clear_image(db, job_id):
    db.execute("DELETE FROM image_submission_guard WHERE job_id=?", (job_id,))


def receipt(value):
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        return ""
    identifier = str(value).strip()
    return "" if identifier.lower() in {"null", "none", "undefined"} else identifier


def assert_known(db, pid, item_ids):
    for row in db.execute("""SELECT j.plan_item_id FROM video_generation_jobs j
            JOIN api_video_requests r ON r.job_id=j.id WHERE j.project_id=? AND r.pending=1
            AND COALESCE(j.provider_task_id,'')='' AND j.status!='completed'""", (pid,)):
        if item_ids.intersection(row[0].split('+')):
            raise HTTPException(409, "相同镜头提交结果未知，请先核对服务商订单，已阻止重复扣费")


def prepare_gateway(gateway, pid, files, report, *, publish=False, probe=False):
    # Only this pre-submission operation may rotate links. Never retry a POST.
    for attempt in range(5):
        try:
            urls = gateway.publish(pid, files) if publish and not attempt else gateway.start(pid, files)
            gateway.verify_urls(urls, **({"timeout_seconds": 30} if probe else {}))
            report("", 0)
            return urls
        except (RuntimeError, TimeoutError, ConnectionError) as exc:
            gateway.stop()
            limited = "429" in str(exc)
            transient = isinstance(exc, OSError) or any(word in str(exc) for word in
                ("通道未就绪", "无法访问", "通道已断开", "取得临时公网地址"))
            if attempt == 4 or not (limited or transient):
                raise
            delay = ((80, 155, 310, 550) if limited else (5, 15, 45, 90))[attempt]
            reason = "限流（429）" if limited else "连接中断"
            report(f"参考图通道{reason}，{delay} 秒后自动重连（{attempt+1}/4）", delay)
            sleep(delay)


def download(client, url, headers, destination, *, metered):
    for attempt in range(4):
        try:
            with client.stream("GET", url, headers=headers) as response:
                if response.status_code in (408, 429, 500, 502, 503, 504) and metered and attempt < 3:
                    raise httpx.ReadError("视频下载服务暂不可用")
                if response.status_code not in {200, 206}:
                    raise HTTPException(502, f"视频生成成功，但下载成品失败（HTTP {response.status_code}）")
                if response.headers.get("content-type", "").split(";", 1)[0] != "video/mp4":
                    raise HTTPException(502, "视频服务返回的成品不是 MP4 文件")
                size = 0
                with destination.open("wb") as output:
                    for chunk in response.iter_bytes(512 * 1024):
                        size += len(chunk)
                        if size > 2 * 1024**3:
                            raise HTTPException(502, "视频成品超过 2GB 安全限制")
                        output.write(chunk)
                expected = response.headers.get("content-length")
                if expected and not response.headers.get("content-encoding") and str(size) != expected:
                    raise httpx.ReadError("下载长度不符")
                if response.status_code == 206 and response.headers.get("content-range") != f"bytes 0-{size-1}/{size}":
                    raise httpx.ReadError("下载只返回部分视频")
                if not size:
                    raise HTTPException(502, "视频服务返回了空成品")
                return
        except httpx.TransportError:
            if not metered or attempt == 3:
                raise
            sleep((5, 15, 45)[attempt])


def recover_receipts(db, now):
    """Called before legacy startup interruption. Requeue only existing receipts."""
    db.execute("""UPDATE video_generation_jobs SET status='failed',updated_at=?,
        error='提交结果未知，已阻止重复扣费，请核对服务商订单'
        WHERE status IN ('queued','running','interrupted') AND COALESCE(provider_task_id,'')=''
        AND id IN (SELECT job_id FROM api_video_requests WHERE pending=1)""", (now,))
    rows = db.execute("""SELECT j.id,j.batch_id FROM video_generation_jobs j
        JOIN production_batches b ON j.batch_id=b.batch_id AND j.project_id=b.project_id
        JOIN api_video_requests r ON r.job_id=j.id AND r.pending=0
        WHERE j.status IN ('queued','running') AND j.backend='api' AND j.provider_task_id!=''
        AND b.recoveries<3 AND NOT EXISTS(SELECT 1 FROM video_batch_holds h WHERE h.batch_id=b.batch_id)
        ORDER BY b.started,j.rowid""").fetchall()
    db.execute("UPDATE production_batches SET message='',retry_at=0 WHERE message!=''")
    return rows


def schedule_receipts(db, rows):
    batches = list(dict.fromkeys(row["batch_id"] for row in rows))
    db.executemany("""UPDATE video_generation_jobs SET status='queued',error=''
                    WHERE id=? AND status='interrupted' AND provider_task_id!=''""",
                   [(row["id"],) for row in rows])
    db.executemany("UPDATE production_batches SET recoveries=recoveries+1 WHERE batch_id=?",
                   [(bid,) for bid in batches])
    return batches


def progress(db, pid):
    batch = db.execute("SELECT * FROM production_batches WHERE project_id=? ORDER BY rowid DESC LIMIT 1",
                       (pid,)).fetchone()
    if not batch:
        return None
    rows = db.execute("""SELECT j.status,j.provider_task_id,j.updated_at,r.pending,r.estimate_fen,r.attempts
        FROM video_generation_jobs j JOIN api_video_requests r ON r.job_id=j.id
        WHERE j.project_id=? AND j.batch_id=?""", (pid, batch["batch_id"])).fetchall()
    counts = Counter(row["status"] for row in rows)
    unknown = sum(row["pending"] and not row["provider_task_id"] and row["status"]!="running" for row in rows)
    remaining = counts["queued"] + counts["running"]
    eta = None
    if counts["completed"] and remaining and not batch["message"]:
        elapsed = (datetime.now(timezone.utc) - datetime.fromisoformat(batch["started"]).astimezone(timezone.utc)).total_seconds()
        if elapsed > 1:
            eta = max(1, round(elapsed * remaining / counts["completed"]))
    unsent = [row for row in rows if row["status"]=="interrupted" and not row["provider_task_id"] and not row["pending"]]
    return dict(batchId=batch["batch_id"], unsent=len(unsent),
                unsentFen=sum(row["estimate_fen"] for row in unsent), total=len(rows), done=counts["completed"], active=remaining,
                running=counts["running"], queued=counts["queued"], failed=counts["failed"],
                interrupted=counts["interrupted"], unknown=unknown, etaSeconds=eta,
                estimateFen=sum(r["estimate_fen"]*r["attempts"] for r in rows),
                completedFen=sum(r["estimate_fen"] for r in rows if r["status"]=="completed"),
                retrySeconds=max(0, batch["retry_at"]-int(time())), message=batch["message"])
