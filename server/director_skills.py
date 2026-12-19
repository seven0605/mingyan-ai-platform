"""Director text only. Imported paths are labels, never filesystem inputs."""
import hashlib
import json
from pathlib import Path
import re
import sqlite3
from uuid import uuid4

from fastapi import HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field

NAMES = {"v8": "苏沐 V8 至臻版", "h8": "苏沐 H8 HappyWan 真人版", "a8": "苏沐 A8 真人电影特别版"}
ROOT = Path(__file__).parent / "prompts" / "sumu"
LIMIT = 48 * 1024
SECRET = re.compile(r"(?i)-----BEGIN [\w ]*PRIVATE KEY|\bsk-[\w-]{12,}|\bBearer\s+[\w.\-]{8,}|(?:api[_-]?key|access[_-]?token|password|密钥|密码)\s*[\"']?\s*[:=]\s*[\"']?\S{4,}")


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def public_rules(key):
    """Original baseline for source installs without local director packs."""
    modes = {
        "v8": ("明琰 · 叙事分镜", "先确定这组镜头中观众要看懂的变化，再用动作和反应体现。"),
        "h8": ("明琰 · HappyWan 真人分镜", "以真人可完成的连续动作为中心，说明景别、视线、运镜和最终站位。"),
        "a8": ("明琰 · 动作分镜", "拆清动作的原因、过程、受力结果与结束姿势，避免同时发生过多事件。"),
    }
    title, focus = modes[key]
    files = {
        "SKILL": f"storyboard-{key} 明琰公开基础规则。{focus}严格依照已确认剧本，不改对白和人物关系。",
        "camera": "机位、角度和移动方向要能解释人物与环境的位置关系。镜头结束时写明构图。",
        "audio": "保留台词说话人和原句，区分画内声和画外声，为对白预留自然时长。",
        "acting": "用可见的视线、停顿、姿态和手部动作体现情绪变化，避免抽象心理描述。",
        "space": "说明人物相对位置、朝向和移动路线，保持轴线与道具位置一致。",
        "timing": "按规定时长安排节奏，动作、说话和反应留出时间，不压缩或重复原声。",
        "action-vfx": "区分动作起势、接触和回落。特效必须跟随动作并对环境产生合理影响。",
        "style": "沿用项目的时代、光线、材质、服装和色调，尊重实际参考图。",
        "happywan": "仅按提供的素材编号绑定角色、场景及物件，不编造编号或混淆参考对象。",
        "output": "按时间先后说明人物、镜头、动作和声音，交代与下一段衔接的末帧。",
        "full-output": "按平台字段输出。明确每镜时长、景别、动作起止与声音来源，维持跨镜连续性。",
    }
    return dict(id=key, name=title, version=digest(files), builtin=True), files


def builtin(key):
    folder = ROOT / key
    if not (folder / "SKILL.md").is_file():
        return public_rules(key)
    files = {f.stem: f.read_text(encoding="utf8") for f in [folder / "SKILL.md", *sorted((folder / "references").glob("*.md"))]}
    return dict(id=key, name=NAMES[key], version=digest(files), builtin=True), files


def directions(skill, blueprint):
    meta, files = skill
    if not meta["builtin"]:
        return dict(name=meta["name"], text=files)
    key = meta["id"]
    beats = blueprint.get("sourceBeats", [])
    speech = any(b["kind"] in ("dialogue", "voiceover") for b in beats)
    action = any(b["kind"] == "action" for b in beats)
    refs = ["happywan", "output"] if key == "h8" else ["full-output"]
    if key == "a8":
        refs.append("style")
    if speech:
        refs += ["audio", "acting"]
    if action:
        refs += ["space", "action-vfx" if key != "v8" else "timing"]
    refs += ["camera"]
    # Keep the complete core and output contract, then bounded scene references.
    excerpts = {}
    for ref in refs:
        text = files[ref]
        if ref not in ("output", "happywan", "full-output") and len(text) > 1450:
            text = text[:1450].rsplit("\n", 1)[0]
        excerpts[ref] = text
    format_hint = ("HappyWan 真人实拍。videoPrompt 按需写参考素材绑定、整体设定、分镜设计，明确切点、焦点、落幅。"
                   if key == "h8" else "videoPrompt 写参考职责、全局光影画风、场景布局、道具状态、角色声音与逐镜时空动作。")
    if key == "a8":
        format_hint += "保护关键画面，用真人表演、实景及物理反馈衔接特效。"
    return dict(name=meta["name"], adaptation=format_hint, text=files["SKILL"], references=excerpts)


class SkillStamp(BaseModel):
    """Public selection metadata only. The server resolves the actual rule."""
    model_config = ConfigDict(extra="forbid", strict=True)
    id: str = Field(pattern=r"^(v8|h8|a8|user-[a-f0-9]{32})$")
    version: str = Field(pattern=r"^[a-f0-9]{64}$")
    name: str = Field(min_length=1,max_length=60)
    builtin: bool


class ImportSkill(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=60)
    files: dict[str, str] = Field(min_length=1, max_length=32)


def parse_skill(payload):
    name = payload.name.strip()
    if not name or name in NAMES.values() or SECRET.search(name) or not name.isprintable():
        raise HTTPException(422, "请换一个不含敏感信息的自用名称")
    parts, seen = [], set()
    for path, content in sorted(payload.files.items(), key=lambda item: (item[0].lower() != "skill.md", item[0])):
        labels = path.split("/")
        if (len(path) > 180 or not path.isprintable() or "\\" in path or ":" in path
                or any(not x or x.startswith(".") for x in labels)
                or not path.lower().endswith((".md", ".txt")) or path.casefold() in seen):
            raise HTTPException(422, "只接受相对路径的 Markdown 或 TXT，不能包含隐藏文件或重名文件")
        seen.add(path.casefold())
        text = content.lstrip("\ufeff").strip()
        if not text or re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ufffd]", text) or SECRET.search(text) or SECRET.search(path):
            raise HTTPException(422, "文件为空、非 UTF-8 纯文本或疑似包含凭据，请清理后重试")
        parts.append(text)
    if sum(len(x.encode()) for x in parts) > LIMIT:
        raise HTTPException(422, "自用 Skill 总计最多 48 KiB")
    return name, "\n\n".join(parts)


def skill_references(db):
    """Only project labels, progress and exact rule identities. Include recoverable projects."""
    items = {}
    incomplete = False
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='director_board_runs'").fetchone():
        return items, incomplete
    for pid, title, trash, summary in db.execute("""
        SELECT p.id, p.name, t.project_id IS NOT NULL,
               CASE WHEN json_valid(r.payload) THEN json_extract(r.payload,
                    '$.plan.skillId', '$.plan.skillVersion', '$.skillName', '$.done', '$.total', '$.takeSkills') END
        FROM director_board_runs r JOIN projects p ON p.id=r.project_id
        LEFT JOIN project_trash t ON t.project_id=p.id
        ORDER BY t.project_id IS NOT NULL, p.updated_at DESC, p.id
    """):
        try:
            key, version, name, done, total, extra = json.loads(summary)
            if type(done) is not int or type(total) is not int or not 0 <= done <= total:
                raise ValueError
            if extra is not None and not isinstance(extra,list):
                raise ValueError
            identities = [dict(id=key, version=version, name=name, builtin=False)] if key not in NAMES else []
            identities.extend(extra or [])
            for identity in identities:
                ref = SkillStamp.model_validate(identity)
                if ref.builtin or ref.id in NAMES or not ref.name.isprintable() or SECRET.search(ref.name):
                    raise ValueError
                item = items.setdefault(ref.id, dict(id=ref.id, name=ref.name, version=ref.version, projects=[]))
                if item["name"] != ref.name or item["version"] != ref.version:
                    item["conflict"] = True
                if not any(link["id"]==pid for link in item["projects"]):
                    item["projects"].append(dict(id=pid, name=title, trash=bool(trash), done=done, total=total))
        except (ValueError, TypeError, RecursionError):
            incomplete = True
    return items, incomplete


def register_skills(app, database, connect):
    # Keep the private rule text outside the project database and SyncService.
    path = database.with_name("director-skills.sqlite3")
    route = "/api/director-skills"

    def lookup(key):
        if key in NAMES:
            return builtin(key)
        if path.is_file():
            with connect(path) as db:
                row = db.execute("SELECT * FROM skills WHERE id=?", (key,)).fetchone()
                if row:
                    return dict(id=key, name=row["name"], version=digest(row["content"]), builtin=False), row["content"]
        raise HTTPException(409, "自用 Skill 不可用，请到自用 Skill 库恢复原规则。进度已保留。")

    def missing(plan):
        if plan["skillId"] in NAMES:
            return False
        if not path.is_file():
            return True
        try:
            with connect(path) as db:
                return not db.execute("SELECT 1 FROM skills WHERE id=? AND version=?",
                                      (plan["skillId"], plan["skillVersion"])).fetchone()
        except sqlite3.Error:
            # An unavailable private library must not hide saved candidate boards.
            return True

    def local_items():
        if not path.is_file():
            return []
        with connect(path) as db:
            return [dict(r, builtin=False) for r in db.execute("SELECT id,name,version FROM skills ORDER BY rowid")]

    @app.get(route)
    def catalog(response: Response):
        response.headers["Cache-Control"] = "private, no-store"
        return [builtin(k)[0] for k in NAMES] + local_items()

    @app.get(route + "/manage")
    def manage(response: Response):
        response.headers["Cache-Control"] = "private, no-store"
        with connect(database) as db:
            db.execute("BEGIN")
            refs, incomplete = skill_references(db)
            saved = local_items()
        items = []
        for item in saved:
            ref = refs.pop(item["id"], None)
            conflict = ref and (ref.get("conflict") or ref["version"]!=item["version"] or ref["name"]!=item["name"])
            items.append(dict(**item, missing=False, conflict=bool(conflict), projects=ref["projects"] if ref else []))
        for ref in refs.values():
            items.append(dict(**ref, missing=True, builtin=False))
        return dict(items=items, incomplete=incomplete)

    @app.get(route + "/{key}")
    def preview(key: str, response: Response):
        response.headers["Cache-Control"] = "private, no-store"
        meta, content = lookup(key)
        if meta["builtin"]:
            raise HTTPException(404, "内置规则仅供生成使用")
        return dict(**meta, text=content)

    def insert(key, name, content):
        version = digest(content)
        path.touch(mode=0o600, exist_ok=True)
        with connect(path) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS skills (
                id TEXT PRIMARY KEY, name TEXT UNIQUE COLLATE NOCASE, version TEXT UNIQUE, content TEXT NOT NULL)""")
            try:
                db.execute("INSERT INTO skills VALUES(?,?,?,?)", (key, name, version, content))
            except sqlite3.IntegrityError:
                raise HTTPException(409, "同名或相同内容的 Skill 已保存。请在自用 Skill 库核对，不会覆盖已有规则。")
        return dict(id=key, name=name, version=version, builtin=False)

    @app.post(route)
    def save(payload: ImportSkill):
        name, content = parse_skill(payload)
        with connect(database) as projects:
            projects.execute("BEGIN IMMEDIATE")
            refs, _ = skill_references(projects)
            known = {item["id"] for item in local_items()}
            if any(key not in known and (item["version"]==digest(content) or item["name"].casefold()==name.casefold())
                   for key, item in refs.items()):
                raise HTTPException(409, "有候选版缺少这份规则。请到自用 Skill 库选择恢复原规则，或给不同内容换个名称。")
            return insert("user-" + uuid4().hex, name, content)

    @app.post(route + "/{key}/restore")
    def restore(key: str, payload: ImportSkill):
        name, content = parse_skill(payload)
        with connect(database) as projects:
            projects.execute("BEGIN IMMEDIATE")
            refs, _ = skill_references(projects)
            ref = refs.get(key)
            if not ref or ref.get("conflict") or ref["name"]!=name or ref["version"]!=digest(content):
                raise HTTPException(409, "与候选版记录的原规则不一致或引用已变化，未写入。请核对原文件及顺序。")
            # Restore only the missing local identity. No run, cursor or quote is rewritten.
            return insert(key, name, content)

    @app.delete(route + "/{key}")
    def delete(key: str):
        if key in NAMES or not path.is_file():
            raise HTTPException(409, "只能删除已保存的自用 Skill")
        # Same lock order as /start: never let a new run bind between check and delete.
        with connect(database) as projects:
            projects.execute("BEGIN IMMEDIATE")
            refs, incomplete = skill_references(projects)
            if key in refs:
                raise HTTPException(409, "仍有候选版使用此 Skill，已保留。可在自用 Skill 库查看关联项目。")
            if incomplete:
                raise HTTPException(409, "部分候选版的引用暂时无法核对，未删除规则。")
            with connect(path) as db:
                if not db.execute("DELETE FROM skills WHERE id=?", (key,)).rowcount:
                    raise HTTPException(404, "自用 Skill 不存在")
        return {"deleted": True}

    return lookup, missing
