"""One authorized text call per cursor. Only adoption changes published boards."""
import json
import re
from typing import Literal
from uuid import uuid4

import httpx
from fastapi import HTTPException, Response
from pydantic import BaseModel, Field, StrictInt, field_validator

from server.director_inbox import board_inbox
from server.director_reopen import ApplyGroup, ReopenGroup, reopen_context, selected_group
from server.director_skills import SECRET, digest, register_skills
from server.director_takes import (NewTake, PickTake, RepairTake, clean_note, keep_take_failure, pick,
                                   record_take, retake_messages, saved_board, update_take_references)
from server.director_reply import MAX_REPLY, assemble, decode_group, recoverable_text
from server.model_reply import ModelReplyError, decode_chat_response, retain_chat_response
from server.storyboard_dialogue import SpeechConflict, bind_speech, speech_units, timeline
from server.storyboard_generation import build_storyboard_messages
from server.storyboard_revisions import COLUMNS, RevisionRequest, board_version


class Plan(BaseModel):
    screenplayUpdatedAt: str
    versions: dict[int, str]
    episodes: list[StrictInt] = Field(min_length=1, max_length=500)
    expectedBoardVersions: dict[int,str] | None = None
    skillId: str
    skillVersion: str
    targetModel: str = Field(max_length=160)
    aspectRatio: Literal["16:9", "9:16"]
    directorBrief: str | None = None

    @field_validator("directorBrief", mode="before")
    @classmethod
    def check_brief(cls, value):
        # Empty input must not change the signed plan of a pre-existing run.
        if value is None:
            return None
        if not isinstance(value,str) or len(value)>600:
            raise HTTPException(422,"本批导演要求请填写 600 字以内的纯文本。")
        if SECRET.search(value) or not all(c.isprintable() or c in "\r\n\t　" for c in value):
            raise HTTPException(422,"导演要求含疑似凭据或不可见字符，请移除后再预估。")
        return value.strip() or None


class Start(Plan):
    quote: str


class LocalReview(BaseModel):
    videoPrompt: str = Field(min_length=1, max_length=25000)
    sounds: list[str] = Field(min_length=1, max_length=120)


class Cursor(BaseModel):
    model_config = {"extra":"forbid"}
    id: str
    revision: int = Field(gt=0, strict=True)
    retry: bool = Field(False, strict=True)


class Position(BaseModel):
    model_config = {"extra":"forbid"}
    done: int = Field(ge=0, strict=True)
    episode: int = Field(gt=0, strict=True)
    group: int = Field(gt=0, strict=True)


class Advance(Cursor):
    model_config = {"extra":"forbid"}
    expectedPosition: Position | None = None
    review: LocalReview | None = None
    correction: str | None = Field(default=None,min_length=1,max_length=MAX_REPLY)


class EpisodeAdoption(Cursor):
    model_config = {"extra":"forbid"}
    episodeNumber: int = Field(gt=0, strict=True)


def quote_digest(pid, config, channel, counts, script_hash):
    return digest([pid, config, list(channel), counts, script_hash])


def legacy_quote_matches(db, pid, state, script_hash):
    # Earlier builds stored only the combined estimate. Reproduce it using
    # the original plan, never by resolving private rules or reading a key.
    channel = db.execute("SELECT model,base_url,updated_at,credential_bound FROM model_settings WHERE kind='text'").fetchone()
    if not channel:
        return False
    try:
        config = Plan.model_validate(state["plan"]).model_dump(exclude={"quote"}, exclude_none=True)
        return state["quote"] == quote_digest(pid, config, channel, state["counts"], script_hash)
    except (ValueError, TypeError, KeyError):
        return False


def group_guide(number, groups):
    """Only numerical source cues for the pending episode. Never persist a second plan."""
    return dict(episode=number, groups=[
        dict(index=g["index"], scene=g["sceneIndex"], start=g["startSeconds"],
             end=g["endSeconds"], voices=len(speech_units(g))) for g in groups
    ])


def verified_position(state, groups, expected):
    """Verify the saved prefix before marking a request running or reading credentials."""
    invalid = HTTPException(409, "已保存组数和批次进度不一致，未发送请求。请重新读取进度。")
    counts = {k:len(v) for k,v in groups.items()}
    done = state["done"]
    boards = state["boards"]
    if (type(done) is not int or not 0 <= done < sum(counts.values())
            or counts != state["counts"] or sum(counts.values()) != state["total"]
            or not isinstance(boards,dict) or not boards.keys() <= counts.keys()):
        raise invalid
    left = done
    position = None
    for number, count in counts.items():
        saved = min(left,count)
        board = boards.get(number,{})
        if not isinstance(board,dict):
            raise invalid
        items = board.get("groups",[])
        if (not isinstance(items,list) or len(items)!=saved
                or (saved and board.get("episodeNumber")!=int(number))
                or any(not isinstance(g,dict) or g.get("index")!=i for i,g in enumerate(items,1))
                or (int(number) in state.get("adopted",[]) and saved!=count)):
            raise invalid
        if saved<count and position is None:
            position = (number,saved)
        left -= saved
    if position is None:
        raise invalid
    number, index = position
    if expected and (expected.done,expected.episode,expected.group)!=(done,int(number),index+1):
        raise HTTPException(409,"当前剧集或分镜组已变化，未发送请求。请重新读取进度。")
    return number,index


def fetch_reply(transport, credentials, messages):
    settings, key = credentials
    base = settings.baseUrl.rstrip("/")
    url = base + ("" if base.endswith("/v1") else "/v1") + "/chat/completions"
    try:
        with httpx.Client(transport=transport, timeout=240, follow_redirects=False) as client:
            response = client.post(url, headers={"Authorization": f"Bearer {key}"},
                                   json={"model": settings.model, "messages": messages,
                                         "temperature": 0.25, "max_tokens": 6000})
    except httpx.RequestError:
        raise HTTPException(502, "未收到模型回执，请先核对用量")
    if not response.is_success:
        raise HTTPException(502, f"模型服务返回 HTTP {response.status_code}")
    return retain_chat_response(response.text, key)


def model_group(transport, credentials, messages, Board):
    # Legacy synchronous API keeps its original, full-board contract.
    try:
        data = decode_chat_response(fetch_reply(transport, credentials, messages), multiline_strings=True)
        result = Board.model_validate(data)
        for group in result.groups:
            group.takeSkill = None
        return result
    except ModelReplyError as exc:
        raise HTTPException(502, str(exc)) from exc
    except (KeyError, IndexError, TypeError, ValueError, AttributeError):
        raise HTTPException(502, "模型回复不是完整的分镜 JSON")


def register_director_boards(app, database, connect, transport, credentials, scope, stamp,
                             Script, Board, blueprints, validate, revisions, list_boards):
    lookup, skill_missing = register_skills(app, database, connect)
    current, archive, rebind = revisions
    route = "/api/projects/{project_id}/director-boards"
    instance = uuid4().hex

    def load(db, pid):
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='director_board_runs'").fetchone():
            return None
        row = db.execute("SELECT payload FROM director_board_runs WHERE project_id=?", (pid,)).fetchone()
        if not row:
            return None
        state = json.loads(row[0])
        if state["running"] and state["running"] != instance:
            slot=state.pop("taking",None)
            if slot:
                state["running"]=""
                keep_take_failure(state,slot,"重拍服务曾中断，回执未知，请先核对用量",
                                  skill=state.pop("takingSkill",None))
            else:
                state.update(running="", error="服务曾中断，上一组回执未知，请先核对用量")
        return state

    def save(db, pid, state):
        update_take_references(state)
        state["revision"] += 1
        db.execute("INSERT OR REPLACE INTO director_board_runs VALUES(?,?)",
                   (pid, json.dumps(state, ensure_ascii=False, allow_nan=False)))

    def public(state, preview=False):
        if not state:
            return None
        view = {k: v for k, v in state.items() if k not in ("boards", "running", "scriptHash", "quote", "model", "held", "repairText", "takes", "takeFailures", "takeSkills", "originalEdited")}
        view["running"] = bool(state["running"])
        if preview:
            if skill_missing(state["plan"]):
                view["missingSkill"] = True
            # Accepted episodes are available in the published list. Avoid showing stale copies.
            view["boards"] = [b for n,b in state["boards"].items() if int(n) not in state.get("adopted",[])]
            for key in ("takes","takeFailures"):
                if state.get(key):
                    view[key]=state[key]
            if state.get("error"):
                if state.get("repairText"):
                    view["repairText"]=state["repairText"]
            if state.get("held"):
                group = state["held"]["board"]["groups"][0]
                view["review"] = dict(videoPrompt=group["videoPrompt"], sounds=[s["sound"] for s in group["segments"]],
                                      lines=state["held"]["lines"])
        return view

    def check(db, pid, cursor):
        state = load(db, pid)
        if not state or state["id"] != cursor.id or state["revision"] != cursor.revision or state["running"]:
            raise HTTPException(409, "任务正在处理或进度已变化，请重新读取")
        return state

    def verify_boards(plan, numbers, rows):
        by_number={r["episode_number"]:r for r in rows}
        if set(plan.versions)!=set(plan.episodes) or any(
                plan.versions[n]!=(by_number[n]["updated_at"] if n in by_number else "") for n in numbers):
            raise HTTPException(409, "所选分镜已被修改，请刷新核对，原版本未覆盖")
        hashes={n:board_version(by_number[n]) if n in by_number else "" for n in numbers}
        expected=plan.expectedBoardVersions
        if expected is not None and (set(expected)!=set(plan.episodes) or any(expected[n]!=hashes[n] for n in numbers)):
            raise HTTPException(409, "分镜内容已变化，请刷新核对。原版本与候选进度均未覆盖。")
        return hashes

    def prepare(db, pid, plan, adopted=(), *, new_quote=False, check_only=False):
        row = db.execute("SELECT * FROM project_screenplays WHERE project_id=?", (pid,)).fetchone()
        source = db.execute("SELECT updated_at FROM project_sources WHERE project_id=?", (pid,)).fetchone()
        script_plan = db.execute("SELECT updated_at FROM project_script_plans WHERE project_id=?", (pid,)).fetchone()
        if (not row or row["status"] != "approved" or row["updated_at"] != plan.screenplayUpdatedAt
                or not source or not script_plan or source[0] != row["source_updated_at"] or script_plan[0] != row["plan_updated_at"]):
            raise HTTPException(409, "原文、策划或已采用剧本已变化，请刷新核对")
        episodes = {ep.episodeNumber: ep for ep in Script.model_validate_json(row["payload"]).episodes}
        numbers = plan.episodes
        if len(set(numbers)) != len(numbers) or not set(numbers) <= episodes.keys():
            raise HTTPException(422, "请核对剧集范围与目标视频模型")
        # Never compare an adopted episode against its old base. It can now be edited independently.
        pending = [n for n in numbers if n not in adopted]
        rows = db.execute("SELECT * FROM project_storyboards WHERE project_id=? AND episode_number IN (" +
                          ",".join("?" for _ in pending) + ")", (pid, *pending))
        hashes = verify_boards(plan, pending, rows)
        # Never fetch a different private rule body just to revalidate the batch.
        skill = None
        if check_only and plan.skillId.startswith("user-"):
            if skill_missing(plan.model_dump()):
                raise HTTPException(409, "原批次自用 Skill 已变化，请先恢复原规则。")
        else:
            skill = lookup(plan.skillId)
            if plan.skillVersion != skill[0]["version"]:
                raise HTTPException(409, "导演 Skill 已变化，请重新选择")
        channel = db.execute("SELECT model,base_url,updated_at,credential_bound FROM model_settings WHERE kind='text'").fetchone()
        if not channel or not all(channel):
            raise HTTPException(409, "文本模型尚未配置，请联系管理员")
        try:
            groups = {str(n): blueprints(episodes[n], semantic=True) for n in numbers}
        except ValueError as exc:
            raise HTTPException(422, f"无法拆分时间轴：{exc}")
        counts = {k: len(v) for k, v in groups.items()}
        if not all(counts.values()):
            raise HTTPException(422, "所选剧集缺少有效分镜组")
        # A paused job from a previous build must still reproduce its original quote.
        config = plan.model_dump(exclude={"quote"}, exclude_none=True)
        if new_quote:
            config["expectedBoardVersions"] = hashes
        script_hash = digest(row["payload"])
        quote = quote_digest(pid, config, channel, counts, script_hash)
        summary = dict(plan=config, skillName=skill[0]["name"] if skill else None, model=channel["model"], counts=counts,
                       total=sum(counts.values()), quote=quote, scriptHash=script_hash)
        return summary, episodes, groups, skill

    @app.get("/api/director/board-inbox")
    def inbox(response: Response):
        response.headers["Cache-Control"] = "private, no-store"
        with connect(database) as db:
            return board_inbox(db, instance)

    def pending_guide(row, state):
        if state["running"] or state["done"] >= state["total"]:
            return None
        remaining = state["done"]
        for number in state["plan"]["episodes"]:
            count = state["counts"][str(number)]
            if remaining < count:
                episodes = Script.model_validate_json(row["payload"]).episodes
                episode = next((ep for ep in episodes if ep.episodeNumber == number), None)
                if episode is not None:
                    groups = blueprints(episode, semantic=True)
                    if len(groups) == count:
                        return group_guide(number, groups)
                break
            remaining -= count
        return None

    def preview(db, pid, state):
        view = public(state, True)
        if view:
            # A complete candidate still needs this comparison. A timestamp
            # alone cannot detect a different payload at the same revision.
            row = db.execute("SELECT payload,updated_at,status FROM project_screenplays WHERE project_id=?", (pid,)).fetchone()
            if not row or row["status"] != "approved" or row["updated_at"] != state["plan"]["screenplayUpdatedAt"]:
                view["screenplayChanged"] = True
                return view
            script_hash = digest(row["payload"])
            if state.get("scriptHash"):
                if script_hash != state["scriptHash"]:
                    view["screenplayChanged"] = True
                    return view
            elif not legacy_quote_matches(db, pid, state, script_hash):
                # The text service may have changed. Do not claim the script
                # itself is stale, and do not expose the combined digest.
                view["screenplayUnverified"] = True
                return view
            try:
                guide = pending_guide(row, state)
            except (ValueError, KeyError, TypeError):
                guide = None
            if guide:
                view["guide"] = guide
        return view

    @app.get(route)
    def status(project_id: str, response: Response):
        response.headers["Cache-Control"] = "private, no-store"
        with connect(database) as db:
            return preview(db, project_id, load(db, project_id))

    @app.post(route + "/estimate")
    def estimate(project_id: str, plan: Plan, response: Response):
        response.headers["Cache-Control"] = "private, no-store"
        scope(project_id)
        with connect(database) as db:
            summary, _, groups, _ = prepare(db, project_id, plan, new_quote=True)
            first = plan.episodes[0]
            summary["guide"] = group_guide(first, groups[str(first)])
            del summary["model"], summary["scriptHash"]
            return summary

    @app.post(route + "/start")
    def start(project_id: str, plan: Start):
        scope(project_id)
        with connect(database) as db:
            db.execute("BEGIN IMMEDIATE")
            if load(db, project_id):
                raise HTTPException(409, "已有候选任务，请读取后续做或放弃")
            summary = prepare(db, project_id, plan, new_quote=True)[0]
            if plan.quote != summary["quote"]:
                raise HTTPException(409, "预估已过期，请重新核对")
            state = dict(**summary, id=uuid4().hex, revision=0, done=0, boards={}, running="", error="")
            db.execute("CREATE TABLE IF NOT EXISTS director_board_runs(project_id TEXT PRIMARY KEY,payload TEXT NOT NULL)")
            save(db, project_id, state)
        return public(state)

    @app.post(route + "/reopen")
    def reopen(project_id: str, request: ReopenGroup):
        scope(project_id)
        with connect(database) as db:
            db.execute("BEGIN IMMEDIATE")
            if load(db, project_id):
                raise HTTPException(409, "本项目已有候选任务，原进度已保留。")
            summary = reopen_context(db, project_id, request, Board, Plan, prepare, validate)
            state = dict(**summary, id=uuid4().hex, revision=0, running="", error="")
            db.execute("CREATE TABLE IF NOT EXISTS director_board_runs(project_id TEXT PRIMARY KEY,payload TEXT NOT NULL)")
            save(db, project_id, state)
            return preview(db, project_id, state)

    @app.post(route + "/advance")
    def advance(project_id: str, cursor: Advance):
        scope(project_id)
        with connect(database) as db:
            db.execute("BEGIN IMMEDIATE")
            state = check(db, project_id, cursor)
            # A malformed free correction must never fall through to a paid call.
            if any(getattr(cursor,key) is None for key in
                   cursor.model_fields_set.intersection({"correction","review","expectedPosition"})):
                raise HTTPException(422, "核对内容或组号缺失，未发送请求。")
            if cursor.retry and not state["error"]:
                raise HTTPException(409, "当前组无需重试，请重新核对进度。")
            local = sum(x is not None for x in (cursor.correction,cursor.review))
            if local>1 or (local and cursor.retry):
                raise HTTPException(409, "本地核对和付费重试不能同时执行")
            if cursor.correction and not state.get("repairText"):
                raise HTTPException(409, "当前组没有待核对的回复")
            if cursor.review and not state.get("held"):
                raise HTTPException(409, "没有暂存的分镜可供核对，未发送请求")
            if state["done"] >= state["total"] or (state["error"] and not cursor.retry and not local):
                raise HTTPException(409, "任务已完成，或需确认后重试")
            plan = Plan.model_validate(state["plan"])
            summary, episodes, groups, skill = prepare(db, project_id, plan, state.get("adopted",()))
            if summary["quote"] != state["quote"]:
                raise HTTPException(409, "模型设置或内容已变化，请重新预估")
            number,index = verified_position(state,groups,cursor.expectedPosition)
            # Matching the combined legacy quote also verified the script. Keep
            # this proof on the explicit update, never on a read-only preview.
            state["scriptHash"] = summary["scriptHash"]
            channel = db.execute("SELECT model,base_url,updated_at FROM model_settings WHERE kind='text'").fetchone()
            state.update(running=instance, error="")
            save(db, project_id, state)
        # Do not hold the database lock during keychain or provider I/O.
        try:
            candidates = state["boards"]
            ep = episodes[int(number)]
            prior = candidates.get(number)
            bp = groups[number][index]
            units = speech_units(bp)
            if cursor.review:
                partial = Board.model_validate(state["held"]["board"])
                group = partial.groups[0]
                if len(cursor.review.sounds) != len(group.segments):
                    raise ValueError("请逐镜核对声音字段")
                group.videoPrompt = cursor.review.videoPrompt.strip()
                for seg, sound in zip(group.segments, cursor.review.sounds, strict=True):
                    seg.sound = sound.strip()
            elif cursor.correction:
                if not recoverable_text({"content":cursor.correction}):
                    raise ValueError("无法使用此回复，请检查内容或敏感信息")
                data = decode_group({"content":cursor.correction})
                partial = assemble(data, Board, ep, bp, plan, prior)
            else:
                auth = credentials()
                settings = auth[0]
                if tuple(channel) != (settings.model, settings.baseUrl, settings.updatedAt):
                    raise HTTPException(409, "文本模型配置已变化")
                context = ""
                if prior:
                    last = prior["groups"][-1]
                    end = {k:v for k,v in last["segments"][-1].items() if k != "sound"}
                    context = json.dumps({"空间": last["spatialRelations"], "上一组末段": end}, ensure_ascii=False)
                messages = build_storyboard_messages(ep.model_dump(), [bp], plan.targetModel or "通用视频", plan.aspectRatio,
                                                     24, context, prior["styleBible"] if prior else "", skill,
                                                     bind_speech_locally=bool(units), director_group=True,
                                                     director_brief=plan.directorBrief)
                reply = fetch_reply(transport, auth, messages)
                text = recoverable_text(reply)
                if text:
                    state["repairText"] = text
                    state.pop("held",None)
                data = decode_group(reply)
                partial = assemble(data, Board, ep, bp, plan, prior)
            if len(partial.groups) != 1:
                raise ValueError("本次应仅返回一个分镜组")
            group = partial.groups[0]
            group.authoredAssetIds = None
            group.takeSkill = None
            if re.search(r"@(?:图片|音频|视频)\s*\d", group.videoPrompt):
                raise ValueError(f"第 {bp['index']} 组包含未经绑定的素材编号")
            try:
                bind_speech(group, bp)
            except SpeechConflict:
                # Save only the typed, scrubbed candidate, never headers or reasoning.
                state["held"] = dict(board=partial.model_dump(), lines=[timeline(u) for u in units])
                raise
            validate(partial, ep, [bp], partial=True)
            result = Board(segmentationVersion="semantic-v2", episodeNumber=ep.episodeNumber, episodeTitle=ep.title,
                           directorSkill=skill[0], styleBible=prior["styleBible"] if prior else partial.styleBible,
                           groups=[*(prior["groups"] if prior else []), group],
                           continuityNotes=list(dict.fromkeys([*(prior["continuityNotes"] if prior else []), *partial.continuityNotes])))
            if index + 1 == len(groups[number]):
                validate(result, ep, groups[number])
            candidates[number] = result.model_dump()
            state.pop("held", None)
            state.pop("repairText", None)
            state["done"] += 1
        except HTTPException as exc:
            state["error"] = exc.detail
        except ModelReplyError as exc:
            state["error"] = f"第 {number} 集第 {index+1} 组，{str(exc)[:140]}"
        except ValueError as exc:
            state["error"] = "分镜校验失败，未采用。" + str(exc)[:140]
        except Exception:
            state["error"] = "处理异常，回执可能不完整，请核对用量"
        with connect(database) as db:
            db.execute("BEGIN IMMEDIATE")
            active = load(db, project_id)
            if not active or (active["id"], active["revision"], active["running"]) != (state["id"], state["revision"], instance):
                raise HTTPException(409, "任务已变化，请核对请求记录")
            state["running"] = ""
            save(db, project_id, state)
        return public(state)

    @app.post(route + "/retake")
    def retake(project_id: str, cursor: NewTake):
        # Paid requests have their own explicit endpoint and may never be inferred
        # from a missing correction or selection parameter.
        if "skill" in cursor.model_fields_set and cursor.skill is None:
            raise HTTPException(422,"本次重拍的 Skill 不完整，未发送请求")
        if not cursor.confirmOneRequest:
            raise HTTPException(422,"重拍一组需要明确确认一次文本请求")
        note=clean_note(cursor.note)
        scope(project_id)
        with connect(database) as db:
            db.execute("BEGIN IMMEDIATE")
            state=check(db,project_id,cursor)
            prior=saved_board(state,cursor)
            plan=Plan.model_validate(state["plan"])
            override=cursor.skill is not None and cursor.skill.id!=plan.skillId
            summary,episodes,groups,skill=prepare(db,project_id,plan,state.get("adopted",()),check_only=override)
            if cursor.skill:
                if override:
                    skill=lookup(cursor.skill.id)
                if skill[0]!=cursor.skill.model_dump():
                    raise HTTPException(409,"重拍 Skill 已变化，未发送请求。请重新选择。")
            selected=skill[0] if override else None
            if summary["quote"]!=state["quote"]:
                raise HTTPException(409,"原任务内容或服务配置已变更，未发送请求")
            channel=db.execute("SELECT model,base_url,updated_at FROM model_settings WHERE kind='text'").fetchone()
            ep=episodes[cursor.episodeNumber]
            bp=groups[str(cursor.episodeNumber)][cursor.groupIndex-1]
            state.update(running=instance,taking=cursor.slot)
            if selected:
                state["takingSkill"]=selected
            save(db,project_id,state)
        text=""
        try:
            auth=credentials()
            settings=auth[0]
            if tuple(channel)!=(settings.model,settings.baseUrl,settings.updatedAt):
                raise HTTPException(409,"文本模型配置已变化，未发送请求")
            messages=retake_messages(ep,bp,plan,prior,skill,cursor)
            reply=fetch_reply(transport,auth,messages)
            text=recoverable_text(reply)
            record_take(state,cursor,reply,Board,ep,bp,plan,validate,note,selected)
        except (ValueError,HTTPException) as exc:
            detail=exc.detail if isinstance(exc,HTTPException) else str(exc)[:140]
            keep_take_failure(state,cursor.slot,detail,text,note,selected)
        except Exception:
            keep_take_failure(state,cursor.slot,"未确认重拍结果，请核对用量",text,note,selected)
        with connect(database) as db:
            db.execute("BEGIN IMMEDIATE")
            active=load(db,project_id)
            if not active or (active["id"],active["revision"],active["running"])!=(state["id"],state["revision"],instance):
                raise HTTPException(409,"任务已变化，请核对重拍记录")
            state["running"]=""
            state.pop("taking",None)
            state.pop("takingSkill",None)
            save(db,project_id,state)
            return preview(db, project_id, state)

    @app.post(route + "/repair-take")
    def repair_take(project_id: str, cursor: RepairTake):
        scope(project_id)
        with connect(database) as db:
            db.execute("BEGIN IMMEDIATE")
            state=check(db,project_id,cursor)
            saved_board(state,cursor)
            failed=state.get("takeFailures",{}).get(cursor.slot)
            if not failed or not failed.get("text"):
                raise HTTPException(409,"本组没有待核对的重拍回复")
            plan=Plan.model_validate(state["plan"])
            summary,episodes,groups,_=prepare(db,project_id,plan,state.get("adopted",()),check_only=True)
            if summary["quote"]!=state["quote"]:
                raise HTTPException(409,"原任务内容或服务配置已变更")
            reply={"content":cursor.correction}
            if not recoverable_text(reply):
                raise HTTPException(422,"请检查修正内容及敏感字段")
            try:
                record_take(state,cursor,reply,Board,episodes[cursor.episodeNumber],
                            groups[str(cursor.episodeNumber)][cursor.groupIndex-1],plan,validate,failed["note"],failed.get("skill"))
            except ValueError as exc:
                raise HTTPException(422,str(exc)[:140]) from None
            save(db,project_id,state)
            return preview(db, project_id, state)

    @app.post(route + "/select-take")
    def select_take(project_id: str, cursor: PickTake):
        scope(project_id)
        with connect(database) as db:
            db.execute("BEGIN IMMEDIATE")
            state=check(db,project_id,cursor)
            # This only chooses between previously validated, immutable groups.
            # Publish revalidates the whole episode and current project versions.
            pick(state,cursor)
            save(db,project_id,state)
            return preview(db, project_id, state)

    @app.post(route + "/discard")
    def discard(project_id: str, cursor: Cursor):
        with connect(database) as db:
            db.execute("BEGIN IMMEDIATE")
            check(db, project_id, cursor)
            db.execute("DELETE FROM director_board_runs WHERE project_id=?", (project_id,))
        return {"discarded": True}

    def publish(project_id: str, cursor: Cursor, episode_number=None):
        scope(project_id)
        with connect(database) as db:
            db.execute("BEGIN IMMEDIATE")
            state = check(db, project_id, cursor)
            plan = Plan.model_validate(state["plan"])
            single = isinstance(cursor, ApplyGroup)
            if single != ("retakeGroup" in state):
                raise HTTPException(409, "单组重拍须单独确认本组和所选版本。")
            accepted = state.get("adopted", [])
            pending = [n for n in plan.episodes if n not in accepted]
            if episode_number is not None and episode_number not in pending:
                raise HTTPException(409, "该集已采用或不在本次任务内")
            selected = [episode_number] if episode_number is not None else pending
            if not selected or any(
                len(state["boards"].get(str(n),{}).get("groups",[])) != state["counts"][str(n)]
                for n in selected
            ):
                raise HTTPException(409, "所选剧集尚未全部完成")
            latest = db.execute("SELECT MAX(updated_at) FROM project_storyboards WHERE project_id=?", (project_id,)).fetchone()[0]
            script, rows = current(db, project_id, RevisionRequest(screenplayUpdatedAt=plan.screenplayUpdatedAt,
                                                                 storyboardUpdatedAt=latest or ""))
            verify_boards(plan, selected, rows)
            script_hash = digest(script["payload"])
            if state.get("scriptHash"):
                if state["scriptHash"] != script_hash:
                    raise HTTPException(409, "剧本内容已变化，未覆盖，请先核对")
            elif not legacy_quote_matches(db, project_id, state, script_hash):
                raise HTTPException(409, "无法核实旧任务的剧本与文本模型设置，未覆盖原分镜。")
            else:
                # A partial adoption can leave other finished episodes pending.
                state["scriptHash"] = script_hash
            episodes = {ep.episodeNumber: ep for ep in Script.model_validate_json(script["payload"]).episodes}
            label = f"第 {cursor.episodeNumber} 集第 {cursor.groupIndex} 组重拍前" if single else f"采用 {state['skillName']} 前"
            archive(db, project_id, script, rows, label, selected)
            version = stamp()
            for n in selected:
                if single:
                    row = next((r for r in rows if r["episode_number"] == n), None)
                    board = selected_group(state, cursor, row, Board)
                else:
                    board = Board.model_validate(state["boards"][str(n)])
                ep = episodes[n]
                try:
                    validate(board, ep, blueprints(ep, semantic=True))
                except ValueError as exc:
                    raise HTTPException(409, f"剧本或时间轴已变化：{exc}")
                if single:
                    db.execute("UPDATE project_storyboards SET payload=?, updated_at=? WHERE project_id=? AND episode_number=?",
                               (board.model_dump_json(),version,project_id,n))
                    continue
                values = (project_id, n, state["model"], plan.targetModel, plan.aspectRatio, 24,
                          ep.estimatedSeconds, board.model_dump_json(), script["updated_at"], version)
                db.execute("INSERT OR REPLACE INTO project_storyboards (" + ",".join(COLUMNS) + ") VALUES(?,?,?,?,?,?,?,?,?,?)", values)
            rebind(db, project_id, script["updated_at"], version, before=rows)
            db.execute("UPDATE projects SET updated_at=? WHERE id=?", (version, project_id))
            if len(selected)==len(pending):
                db.execute("DELETE FROM director_board_runs WHERE project_id=?", (project_id,))
            else:
                state["adopted"] = [*accepted,*selected]
                for key in ("takes","takeFailures"):
                    if key in state:
                        state[key]={k:v for k,v in state[key].items() if int(k.split("/")[0]) not in selected}
                save(db,project_id,state)
        return list_boards(project_id)

    @app.post(route + "/apply-retake")
    def apply_retake(project_id: str, cursor: ApplyGroup):
        return publish(project_id, cursor, cursor.episodeNumber)

    @app.post(route + "/adopt")
    def adopt(project_id: str, cursor: Cursor):
        return publish(project_id,cursor)

    @app.post(route + "/adopt-episode")
    def adopt_episode(project_id: str, cursor: EpisodeAdoption):
        return publish(project_id,cursor,cursor.episodeNumber)
