"""Project-local H8 prompt compiler and metered video API. No network in preview."""
import json
import re
from pathlib import Path
from typing import Literal
from fastapi import HTTPException
from pydantic import BaseModel, Field


class Profile(BaseModel):
    baseUrl: str
    model: str
    template: Literal["苏沐 H8"]
    minSeconds: int = Field(ge=2, le=45)
    maxSeconds: int = Field(ge=15, le=45)
    maxImages: int = Field(ge=1, le=50)
    perSecondFen: int = Field(ge=0)
    perClipFen: int = Field(ge=0)

    def price(self, seconds):
        return self.perClipFen + self.perSecondFen * seconds


class ReferencePolicy(BaseModel):
    delivery: Literal["library","temporary"] = "library"
    format: Literal["workbench","images"] = "workbench"


class Catalog(BaseModel):
    referencePolicies: dict[str,ReferencePolicy] = Field(default_factory=dict)
    limitFen: int = Field(default=0, ge=0)
    models: list[Profile] = Field(default_factory=list)


def catalog(root):
    path = Path(root) / "video-catalog.json"
    if not path.is_file():
        return Catalog()
    try:
        return Catalog.model_validate_json(path.read_bytes())
    except ValueError as exc:
        raise HTTPException(409, "视频价目配置有误，请先核对本机目录") from exc


def selected(root, url, model):
    for item in catalog(root).models:
        if item.model == model and item.baseUrl.rstrip('/') == url.rstrip('/'):
            return item
    return None


def initialize(db):
    db.execute("""CREATE TABLE IF NOT EXISTS api_video_requests(
        job_id TEXT PRIMARY KEY, profile TEXT NOT NULL, estimate_fen INTEGER NOT NULL,
        attempts INTEGER NOT NULL DEFAULT 1, pending INTEGER NOT NULL DEFAULT 0)""")
    db.execute("CREATE TABLE IF NOT EXISTS film_allowances(project_id TEXT, kind TEXT, amount INTEGER)")
    db.execute("""CREATE TABLE IF NOT EXISTS film_runs(
        project_id TEXT PRIMARY KEY, payload TEXT NOT NULL)""")


def spent(db):
    return db.execute("""SELECT COALESCE((SELECT SUM(estimate_fen*attempts) FROM api_video_requests),0)
                       + COALESCE((SELECT SUM(amount) FROM film_allowances),0)
                       + COALESCE((SELECT SUM(estimate_fen) FROM canvas_model_jobs),0)""").fetchone()[0]


def group_map(rows):
    return {(r["episode_number"], g["index"]): g for r in rows
            for g in json.loads(r["payload"])["groups"]}


def compile_prompt(items, groups, refs, profile):
    if len(refs) > profile.maxImages:
        raise HTTPException(409, f"此段需要 {len(refs)} 张图，超过当前接口的 {profile.maxImages} 张限制，请减少同段镜头。")
    if any(getattr(i, "authored", False) for i in items):
        if len(items) != 1:
            raise HTTPException(409, "已编排的导演段不能合并")
        item = items[0]
        group = groups[item.episodeNumber, item.groupIndex]
        text = group["videoPrompt"]
        slots = {int(n) for n in re.findall(r"@图片([0-9]+)", text)}
        if (not text.strip() or len(text) > 25000 or item.durationSeconds < profile.minSeconds
                or not refs or slots != set(range(1, len(refs)+1))
                or [r["assetId"] for r in refs] != group.get("authoredAssetIds")):
            raise HTTPException(409, "导演稿与时长或图片编号不匹配，请核对分段与参考图顺序")
        return text
    labels = {"character": "人物造型与服装，同一人仅出现一次", "scene": "空间布局及光线",
              "prop": "道具外形、尺度与材质"}
    steps = ["【参考素材绑定】"]
    for i, ref in enumerate(refs, 1):
        role = "只锁定身份、骨相及年龄" if ref["role"] == "identity" else labels[ref["assetKind"]]
        slots = "、".join(str(n) for n, item in enumerate(items, 1) if item.id in ref["itemIds"])
        steps.append(f"@图片{i} {ref['name']}，{role}，用于第{slots}组。")
    # Adopted director prompts already contain their own style, camera and dialogue.
    # Bind actual project images without rewriting the script or repricing the batch.
    def append_body(n, item, cursor):
        text = groups[item.episodeNumber, item.groupIndex]["videoPrompt"]
        if not text.strip() or re.search(r"@(?:图片|音频|视频)\s*\d", text):
            raise HTTPException(409, f"第{item.episodeNumber}集第{item.groupIndex}组提示词为空或含手写素材编号，请改用素材名称，由平台绑定编号。")
        end = cursor + item.durationSeconds
        steps.extend([f"第{n}组 · 全片 {cursor:g}–{end:g} 秒（组内时间从 0 秒起算）", text])
        return end

    if any(getattr(item, "skillDirected", False) for item in items) or all(
            getattr(item, "manualPrompt", False) for item in items):
        cursor = 0
        for n, item in enumerate(items, 1):
            cursor = append_body(n, item, cursor)
        if cursor < profile.minSeconds:
            steps.append(f"{cursor:g}–{profile.minSeconds}秒  维持落幅，环境声自然延续，不加事件和对白。")
        prompt = "\n".join(steps)
        if len(prompt) > 25000:
            raise HTTPException(409, "本段提示词超过 25000 字，请减少同段镜头")
        return prompt
    steps.extend(["【整体设定】", "真人电影自然写实。角色延续定妆，参考卡的图框、标注、背景和多视角重复人物不入画。"
                  "虹膜保持本色，瞳孔与眼白不自发光，只留场内光源的自然反光。同场反打保持关系轴和主光方向。"
                  "听到足够信息后才反应。持物交接先接触承重再松手，切镜延续动作、位置和视线。"
                  "无字幕、无配乐，保留环境声与拟音。每处原话按所标说话人说一次，画外声不驱动口型。", "【分镜设计】"])
    cursor = 0
    for n, item in enumerate(items, 1):
        if getattr(item, "manualPrompt", False):
            cursor = append_body(n, item, cursor)
            continue
        g = groups[item.episodeNumber, item.groupIndex]
        steps.append(f"第{n}组 · {g['sceneDescription']}。{g['firstFrameLock']} {g['spatialRelations']}")
        for segment in g["segments"]:
            start, end = cursor + segment["startSeconds"], cursor + segment["endSeconds"]
            steps.append(f"{start:g}–{end:g}秒  {segment['camera']} {segment['action']} "
                         f"{segment['motionVisual']} {segment['expression']} {segment['sound']}")
        cursor += item.durationSeconds
    if cursor < profile.minSeconds:
        steps.append(f"{cursor}–{profile.minSeconds}秒  维持落幅，环境声自然延续，不加事件和对白。")
    prompt = "\n".join(steps)
    if len(prompt) > 25000:
        raise HTTPException(409, "本段提示词超过 25000 字，请减少同段镜头")
    return prompt


def pack(items, profile):
    """Keep same-scene beats together. Avoid an undersized tail when possible."""
    batches = []
    for item in sorted(items, key=lambda x: (x.episodeNumber, x.groupIndex)):
        if item.durationSeconds <= 0 or item.durationSeconds > profile.maxSeconds:
            raise HTTPException(409, "镜头时长超出当前视频接口范围")
        prev = batches[-1][-1] if batches else None
        if (prev and not getattr(prev, "authored", False) and not getattr(item, "authored", False)
                and (prev.episodeNumber, prev.sceneIndex, prev.aspectRatio, prev.groupIndex + 1)
                == (item.episodeNumber, item.sceneIndex, item.aspectRatio, item.groupIndex)
                and sum(i.durationSeconds for i in batches[-1]) + item.durationSeconds <= profile.maxSeconds):
            batches[-1].append(item)
        else:
            batches.append([item])
    for left, right in zip(batches, batches[1:]):
        a, b = left[-1], right[0]
        if getattr(a, "authored", False) or getattr(b, "authored", False):
            continue
        if ((a.episodeNumber, a.sceneIndex, a.aspectRatio, a.groupIndex + 1)
                == (b.episodeNumber, b.sceneIndex, b.aspectRatio, b.groupIndex)
                and sum(i.durationSeconds for i in right) < profile.minSeconds and len(left) > 1
                and sum(i.durationSeconds for i in left[:-1]) >= profile.minSeconds
                and sum(i.durationSeconds for i in right) + a.durationSeconds <= profile.maxSeconds):
            right.insert(0, left.pop())
    return batches


def meter(connect, path, pid, kind):
    with connect(path) as db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute('SELECT payload FROM film_runs WHERE project_id=?', (pid,)).fetchone()
        if not row:
            return
        state = json.loads(row[0])
        if state['status'] != 'running':
            return
        amount = state['options'][kind + 'Fen']
        if not amount:return
        db.execute('INSERT INTO film_allowances VALUES(?,?,?)', (pid,kind,amount))
