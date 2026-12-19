
"""Project-local director checkpoints. No service calls during review or dubbing."""
import base64
import hashlib
import json
from pathlib import Path
from functools import lru_cache
import re
import subprocess
import sys
import tempfile
from typing import Literal
from uuid import UUID

import imageio_ffmpeg
from server import project_media
from fastapi import HTTPException, Query, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field


def local_voice_available():
    return sys.platform == "darwin" and Path("/usr/bin/say").is_file()


def initialize(db):
    db.execute("""CREATE TABLE IF NOT EXISTS director_reviews (
        project_id TEXT PRIMARY KEY REFERENCES projects(id) ON DELETE CASCADE,
        revision INTEGER NOT NULL, payload TEXT NOT NULL)""")


def digest(*values):
    return hashlib.sha256(json.dumps(values, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def audio_path(root, pid, key):
    if not re.fullmatch(r"[a-f0-9]{64}", key) or not re.fullmatch(r"[a-zA-Z0-9_-]+", pid):
        raise HTTPException(404, "找不到配音")
    return root / "generated" / pid / "director" / (key + ".mp3")


def available_audio(root, pid, key, *, cached=False):
    if not isinstance(key, str) or not re.fullmatch(r"[a-f0-9]{64}", key):
        return False
    path = audio_path(root, pid, key)
    return (1000 < project_media.size(path, root / "generated" / pid) <= 1081500
            and project_media.matches(path, cached=cached))


def checked_audio(root, pid, key):
    if not available_audio(root, pid, key):
        raise HTTPException(409, "已确认的配音文件缺失或已变化，请重新核对。")
    return audio_path(root, pid, key)


def lines_for(pid, episodes):
    for episode in episodes:
        number = episode["episodeNumber"]
        for scene in episode["scenes"]:
            for index, beat in enumerate(scene["beats"]):
                if beat["kind"] not in ("dialogue", "voiceover") or not beat["text"].strip():
                    continue
                speaker = beat.get("speaker") or "旁白"
                key = digest(pid, number, scene["index"], index, speaker, beat["text"])
                yield dict(id=key, episode=number, scene=scene["index"], speaker=speaker,
                           text=beat["text"], original=beat["text"], voice="Tingting", rate=180, mode="pending")


def read(db, root, pid, *, fresh=False, approved_images=None, history=False):
    if not db.execute("""SELECT 1 FROM projects WHERE id=? AND NOT EXISTS
        (SELECT 1 FROM project_trash WHERE project_id=?)""", (pid, pid)).fetchone():
        raise HTTPException(404, "项目不存在或已在回收站中")

    def row(table, fields="*"):
        found = db.execute(f"SELECT {fields} FROM {table} WHERE project_id=?", (pid,)).fetchone()
        return dict(found) if found else {}

    review = row("director_reviews")
    data = json.loads(review.get("payload", "{}"))
    src = row("project_sources", "updated_at,chapter_count")
    analysis = row("project_analyses", "updated_at,source_updated_at")
    plan = row("project_script_plans", "updated_at")
    script = row("project_screenplays")
    episodes = json.loads(script.get("payload", "{}")).get("episodes", [])
    boards = {r["episode_number"]: r["updated_at"] for r in db.execute(
        "SELECT episode_number,updated_at FROM project_storyboards WHERE project_id=? AND screenplay_updated_at=?",
        (pid, script.get("updated_at")))}
    current = {e["episodeNumber"]: boards.get(e["episodeNumber"]) for e in episodes}
    assets = row("project_assets")
    items = json.loads(assets.get("payload", "{}")).get("items", [])
    stamps, missing, missing_masters, changed = [], [], [], []

    image_checks = []

    def record(item, image_id, master=False):
        path = project_media.image_file(root, pid, item["id"], image_id, master=master)
        if not path:
            return "missing"
        try:
            checksum = project_media.checksum(path, cached=not fresh)
            stamps.append((item["id"], path.name, checksum))
            key = ("master-" if master else "image-") + image_id
            different = data.get("approvedImages", {}).get(key, checksum) != checksum
            if different:
                changed.append(item["name"])
            if approved_images is not None:
                approved_images[key] = checksum
            return "changed" if different else "ok"
        except (OSError, ValueError):
            return "missing"

    for item in items:
        # Use the same fallback order and per-image identity as the video plan.
        versions = {v["id"]: v for v in item.get("referenceImages", [])}
        image = item.get("primaryReferenceImageId") or next(iter(versions), None)
        # Diagnostics use the existing approval pass. Never reassign an unavailable
        # image, expose a file path, or change the checkpoint digest for this view.
        check = dict(assetId=item["id"], primary="missing" if image else "none", master="none")
        image_checks.append(check)
        if history:
            # Only the asset editor displays historical thumbnails. These checks
            # never invalidate a primary image or add digests to the approval.
            check["missingHistory"] = [key for key in versions if key != image
                and not project_media.image_file(root, pid, item["id"], key)]
            active = item.get("identityMasterId")
            if active:
                check["activeMasterMissing"] = not project_media.image_file(root, pid, item["id"], active, master=True)
        if image in versions:
            check["primary"] = record(item, image)
        if check["primary"] in ("none", "missing"):
            missing.append(item["name"])
            continue
        masters = [m["id"] for m in item.get("identityMasters", [])]
        master = versions[image].get("identityReferenceImageId")
        if master not in masters:
            master = item.get("identityMasterId") or next(iter(masters), None)
        if master:
            check["masterId"] = master
            check["master"] = record(item, master, True) if master in masters else "missing"
        if check["master"] == "missing":
            missing_masters.append(item["name"])

    images = len(items) - len(missing) - len(missing_masters)
    issues = []
    for labels, kind in ((missing, "主参考图"), (missing_masters, "身份母版")):
        if labels:
            names = "、".join(labels[:4]) + ("等" if len(labels) > 4 else "")
            issues.append(f"请为{names}补齐或重选{kind}。")
    image_issue = ("".join(issues) + f"已就绪 {images}/{len(items)} 项。"
                   if issues else "请按当前剧本和分镜重新整理资产清单。")

    @lru_cache(maxsize=512)
    def recorded(key):
        return available_audio(root, pid, key, cached=not fresh)

    tracks = []
    for line in lines_for(pid, episodes):
        line.update(data.get("takes", {}).get(line["id"], {}))
        if line.get("key") and not recorded(line["key"]):
            line.pop("key")
            line["mode"] = "pending"
        prior = data.get("previousTakes", {}).get(line["id"])
        if prior and recorded(prior["key"]):
            line["canRestore"] = True
        tracks.append(line)
    pending = sum(t["mode"] == "pending" for t in tracks)
    original = data.get("originalFor") == script.get("updated_at", "-")
    source_ok = src and analysis.get("source_updated_at") == src["updated_at"]
    script_ok = (episodes and script.get("status") == "approved" and script["source_updated_at"] == src.get("updated_at")
                 and script["plan_updated_at"] == plan.get("updated_at"))
    boards_ok = current and all(current.values())
    assets_ok = (items and images == len(items) and assets.get("screenplay_updated_at") == script.get("updated_at")
                 and assets.get("storyboard_updated_at") == max(boards.values(), default=None))
    checks = [
        (source_ok, (src, analysis), "请先保存原文并解析小说。"),
        (script_ok, (script.get("updated_at"), plan, script.get("status")), "请保存并确认当前版本的分集剧本。"),
        (boards_ok, current, f"当前剧本还有 {sum(not v for v in current.values())} 集待制作分镜。"),
        (assets_ok, assets.get("updated_at"), image_issue),
        (original or not pending, (original, [{k:v for k,v in t.items() if k != "canRestore"} for t in tracks]), f"还有 {pending} 句待处理。可逐句配音，或选择全部使用视频原声。"),
    ]
    viewed = [analysis.get("updated_at"), script.get("updated_at"),
              ",".join(f"{k}:{v}" for k, v in sorted(current.items()) if v), assets.get("updated_at"), None]
    steps, version, unlocked = [], pid, True
    for i, (ready, value, reason) in enumerate(checks):
        version = digest(version, value)
        saved = data.get("checks", {}).get(str(i))
        # Existing approvals used the database revision only. Preserve that chain
        # until the next explicit confirmation, which pins the actual image bytes.
        visible = digest(version, stamps) if i == 3 else version
        if i == 3 and saved != version:
            version = visible
        done = bool(unlocked and ready and saved == version)
        steps.append(dict(version=visible, viewed=viewed[i] or "", done=done, ready=bool(ready), reason="" if ready else reason,
                          note=data.get("notes", {}).get(str(i), "")))
        if i == 3:
            steps[-1]["imageChecks"] = image_checks
        if i == 3 and (issues or changed):
            if issues:
                steps[-1]["imageWarning"] = image_issue
            else:
                labels = "、".join(dict.fromkeys(changed[:4]))
                steps[-1]["imageWarning"] = f"{labels} 的图片与上次确认时不同，请查看后再确认。"
        unlocked = done
    return dict(revision=review.get("revision", 0), steps=steps, current=sum(s["done"] for s in steps),
                tracks=tracks, original=original, localVoice=local_voice_available()), data


class Edit(BaseModel):
    revision: int = Field(ge=0)
    step: int = Field(ge=0, le=4)
    version: str
    action: Literal["confirm", "note", "render", "upload", "skip", "original", "custom", "draft", "restore"]
    note: str | None = Field(None, max_length=3000)
    line: str = ""
    text: str = Field("", max_length=1200)
    voice: Literal["Tingting", "Meijia"] = "Tingting"
    rate: int = Field(180, ge=90, le=300)
    audio: str = Field("", max_length=12000000)


def render(edit, folder):
    source = folder / "voice.aiff"
    if edit.action == "upload":
        try:
            raw = base64.b64decode(edit.audio, validate=True)
        except ValueError:
            raise HTTPException(422, "音频编码无效")
        if len(raw) > 8 * 1024 * 1024:
            raise HTTPException(422, "单句录音不能超过 8 MB")
        if raw.startswith(b"RIFF") and raw[8:12] == b"WAVE":
            fmt = "wav"
        elif raw.startswith(b"ID3") or (len(raw) > 1 and raw[0] == 255 and raw[1] & 224 == 224):
            fmt = "mp3"
        else:
            raise HTTPException(422, "请选择有效的 MP3 或 WAV 文件")
        source.write_bytes(raw)
    else:
        fmt = "aiff"
        if not local_voice_available():
            raise HTTPException(409, "本机没有可用的系统语音，请导入配音")
        text = folder / "line.txt"
        text.write_text(re.sub(r"[\[\]]", "", edit.text), encoding="utf8")
        subprocess.run(["/usr/bin/say", "-v", edit.voice, "-r", str(edit.rate), "-o", str(source), "-f", str(text)],
                       check=True, timeout=45, capture_output=True)
    # MP3 headers and encoder padding distort durations inferred from file size.
    # Decode once to bounded mono PCM, count samples, then encode that exact audio.
    pcm = folder / "line.pcm"
    ffmpeg = [imageio_ffmpeg.get_ffmpeg_exe(), "-nostdin", "-v", "error", "-protocol_whitelist", "file,pipe"]
    subprocess.run([*ffmpeg, "-f", fmt, "-i", str(source), "-t", "91", "-vn", "-ar", "24000",
                    "-ac", "1", "-f", "s16le", str(pcm)], timeout=30, check=True, capture_output=True)
    if not 4800 <= pcm.stat().st_size <= 48000 * 90:
        raise HTTPException(422, "请使用时长在 0.1 至 90 秒之间的音频")
    out = folder / "take.mp3"
    subprocess.run([*ffmpeg, "-f", "s16le", "-ar", "24000", "-ac", "1", "-i", str(pcm),
                    "-b:a", "96k", str(out)], timeout=30, check=True, capture_output=True)
    if not 1000 < out.stat().st_size <= 1081500:
        raise HTTPException(422, "录音转换失败，请更换文件后重试。")
    return out


def register(app, connect, database, root):
    base = "/api/projects/{pid}/director"

    @app.get("/api/director/progress")
    def progress(response: Response, ids: list[UUID] = Query(min_length=1, max_length=12)):
        """One visible page. Never send the text, prompts, notes or voice tracks."""
        response.headers["Cache-Control"] = "private, no-store"
        projects = list(dict.fromkeys(map(str, ids)))
        result = {}
        with connect(database) as db:
            db.execute("BEGIN")
            rows = db.execute(f"""
                SELECT p.id,r.revision FROM projects p
                LEFT JOIN director_reviews r ON r.project_id=p.id
                LEFT JOIN project_trash t ON t.project_id=p.id
                WHERE t.project_id IS NULL AND p.id IN ({','.join('?' for _ in projects)})
            """, projects).fetchall()
            for pid, revision in rows:
                if revision is None:
                    result[pid] = dict(current=0, started=False, recheck=False)
                    continue
                try:
                    state, data = read(db, root, pid)
                    step = state["current"]
                    result[pid] = dict(current=step, started=True,
                                       recheck=str(step) in data.get("checks", {}))
                except (ValueError, TypeError, KeyError, IndexError, AttributeError, OSError, HTTPException):
                    # Isolate unreadable project data from all other cards.
                    result[pid] = None
        return result

    @app.get(base)
    def state(pid: str, inspectImages: bool = False):
        with connect(database) as db:
            db.execute("BEGIN")
            return read(db, root, pid, history=inspectImages)[0]

    @app.get(base + "/audio/{key}")
    def audio(pid: str, key: str):
        if (not any(t.get("key") == key for t in state(pid)["tracks"])
                or not available_audio(root, pid, key)):
            raise HTTPException(404, "配音已更新")
        return FileResponse(audio_path(root, pid, key), media_type="audio/mpeg")

    @app.post(base)
    def edit(pid: str, change: Edit):
        def check(status):
            step = status["steps"][change.step]
            if (change.revision != status["revision"] or change.version != step["version"]
                    or change.step > status["current"]):
                raise HTTPException(409, "项目内容或确认进度已变化，请刷新并核对最新版本。")
            if change.action == "confirm" and not step["ready"]:
                raise HTTPException(409, step["reason"])
            if change.action not in ("confirm", "note") and change.step != 4:
                raise HTTPException(422, "请进入音频步骤")
            if change.action == "restore" and not any(
                    t["id"] == change.line and t.get("canRestore") for t in status["tracks"]):
                raise HTTPException(409, "这句台词没有可恢复的上一版录音。")
            if change.action in ("render", "upload", "skip", "draft"):
                if not any(t["id"] == change.line for t in status["tracks"]) or not change.text.strip():
                    raise HTTPException(422, "请选择当前剧本的有效台词")

        with tempfile.TemporaryDirectory(dir=root) as tmp:
            take = None
            if change.action in ("render", "upload"):
                check(state(pid))
                try:
                    take = render(change, Path(tmp))
                except (subprocess.SubprocessError, OSError):
                    raise HTTPException(422, "音频处理失败，请检查本机语音或更换文件后重试。")
            with connect(database) as db:
                db.execute("BEGIN IMMEDIATE")
                approved = {} if change.action == "confirm" and change.step == 3 else None
                status, data = read(db, root, pid, fresh=change.action == "confirm" and change.step >= 3,
                                    approved_images=approved)
                check(status)
                idx = str(change.step)
                if change.note is not None:
                    data.setdefault("notes", {})[idx] = change.note
                if change.action == "confirm":
                    data.setdefault("checks", {})[idx] = change.version
                    if approved is not None:
                        data["approvedImages"] = approved
                elif change.action == "original":
                    data["originalFor"] = db.execute("SELECT updated_at FROM project_screenplays WHERE project_id=?", (pid,)).fetchone()[0]
                elif change.action != "note":
                    data.pop("originalFor", None)
                    if change.action != "custom":
                        takes = data.setdefault("takes", {})
                        previous = data.setdefault("previousTakes", {})
                        old = takes.get(change.line, {})
                        if change.action == "restore":
                            info = previous.pop(change.line)
                            checked_audio(root, pid, info["key"])
                        else:
                            info = dict(text=change.text, mode="pending" if change.action == "draft" else change.action,
                                        voice=change.voice, rate=change.rate)
                        if old.get("key") and available_audio(root, pid, old["key"]):
                            previous[change.line] = old
                        if take:
                            info["key"] = hashlib.sha256(take.read_bytes()).hexdigest()
                            dest = audio_path(root, pid, info["key"])
                            if not project_media.safe_folder(dest.parent, creating=True):
                                raise HTTPException(409, "录音目录异常，请检查项目文件。")
                            dest.parent.mkdir(parents=True, exist_ok=True)
                            take.replace(dest)
                        takes[change.line] = info
                db.execute("INSERT OR REPLACE INTO director_reviews VALUES(?,?,?)",
                           (pid, change.revision + 1, json.dumps(data, ensure_ascii=False)))
                return read(db, root, pid)[0]


def reviewed_tracks(db, root, pid, revision, use_audio):
    if revision is None:
        if use_audio:
            raise HTTPException(409, "请先确认导演模式的音频版本")
        return []
    status, _ = read(db, root, pid, fresh=True)
    if status["current"] != 5 or revision != status["revision"]:
        raise HTTPException(409, "导演模式的制作资料已变化，请重新确认后再提交。")
    if not use_audio:
        return []
    tracks = [t for t in status["tracks"] if t.get("key")]
    if status["original"] or not tracks:
        raise HTTPException(409, "没有可用的已确认配音")
    return tracks


def bind_audio(items, refs, prompt, tracks):
    """One voice sample per speaker for matching scenes, in screenplay order."""
    matched = {}
    for track in tracks:
        ids = [i.id for i in items if (i.episodeNumber, i.sceneIndex) == (track["episode"], track["scene"])]
        if not ids:
            continue
        sample, scope = matched.setdefault(track["speaker"], (track, []))
        scope.extend(i for i in ids if i not in scope)
    if not matched:
        return prompt
    if len(matched) > 3 or re.search(r"@音频\s*\d", prompt):
        raise HTTPException(409, "该段涉及超过三位配音或已手写音频编号，请拆分镜头或取消附带配音。")
    labels = []
    for index, (speaker, (sample, scope)) in enumerate(matched.items(), 1):
        key = sample["key"]
        refs.append(dict(logicalId="voice:" + key, kind="audio", role="director", name=speaker,
                         assetId=sample["id"], imageId=key, itemIds=scope))
        labels.append(f"@音频{index} 仅对应{speaker}")
    return prompt + "\n【参考音频绑定】" + "；".join(labels) + "。仅参考音色，按分镜台词和时序发声，不复述样音。"
