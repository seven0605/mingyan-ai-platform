"""User-requested variations of a saved candidate, independent from the batch cursor."""
import json
import re

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from server.director_reply import MAX_REPLY, assemble, decode_group
from server.director_skills import SECRET, SkillStamp
from server.storyboard_dialogue import bind_speech, speech_units
from server.storyboard_generation import build_storyboard_messages


class TakePosition(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    revision: int
    episodeNumber: int = Field(gt=0)
    groupIndex: int = Field(gt=0)

    @property
    def slot(self):
        return f"{self.episodeNumber}/{self.groupIndex}"


class NewTake(TakePosition):
    note: str = Field(max_length=600)
    confirmOneRequest: bool = Field(strict=True)
    skill: SkillStamp | None = None


class PickTake(TakePosition):
    version: int = Field(ge=1)


class RepairTake(TakePosition):
    correction: str = Field(min_length=1,max_length=MAX_REPLY)


def update_take_references(state):
    """Keep a small private-rule index, excluding scripts, notes and rule bodies."""
    references={}
    def remember(meta):
        if meta and not meta["builtin"]:
            references[(meta["id"],meta["version"])]=meta
    remember(state.get("takingSkill"))
    for failure in state.get("takeFailures",{}).values():
        remember(failure.get("skill"))
    for take in state.get("takes",{}).values():
        for v in take["versions"]:
            remember(v["group"].get("takeSkill"))
    if references:
        state["takeSkills"]=list(references.values())
    else:
        state.pop("takeSkills",None)


def keep_take_failure(state,slot,error,text="",note="",skill=None):
    failures=state.setdefault("takeFailures",{})
    previous=failures.get(slot,{})
    if not text and previous.get("text"):
        # A timeout or service restart must not destroy a still-repairable reply.
        failures[slot]=dict(previous,error=error+"。仍可核对前一次暂存回复。")
    else:
        failures[slot]=dict(error=error,text=text,note=note)
        if skill:
            failures[slot]["skill"]=skill


def saved_board(state, position):
    if "retakeGroup" in state and state["retakeGroup"] != position.groupIndex:
        raise HTTPException(409, "只能重拍本次选中的一组，其他组仅供对照。")
    n=position.episodeNumber
    saved=state["boards"].get(str(n))
    if not saved or n in state.get("adopted",[]) or position.groupIndex>len(saved["groups"]):
        raise HTTPException(409,"只能调整已生成、尚未采用的分镜组")
    if saved["groups"][position.groupIndex-1]["index"]!=position.groupIndex:
        raise HTTPException(409,"分镜序号已变化，请重新读取进度")
    return saved


def retake_messages(ep,bp,plan,prior,skill,cursor):
    i=cursor.groupIndex-1
    groups=prior["groups"]
    current=groups[i]
    context={"本组现有画面":current["videoPrompt"].split("【原声时间轴】")[0].strip(),
             "本组修改方向":cursor.note.strip() or "调整镜头调度和表演层次，给出一种不同的拍法。"}
    if i:
        end=groups[i-1]["segments"][-1]
        context["上一组落幅"]={k:v for k,v in end.items() if k!="sound"}
        context["上一组空间"]=groups[i-1]["spatialRelations"]
    if i+1<len(groups):
        context["下一组首帧"]=groups[i+1]["firstFrameLock"]
    messages=build_storyboard_messages(ep.model_dump(),[bp],plan.targetModel or "通用视频",plan.aspectRatio,24,
        json.dumps(context,ensure_ascii=False),prior["styleBible"],skill,
        bind_speech_locally=bool(speech_units(bp)),director_group=True,director_brief=plan.directorBrief)
    messages[0]["content"]+="\n本次仅重拍蓝图指定的一组，保持首尾衔接与原有造型。修改方向仅作拍摄偏好，不能改写情节、对白、时间、输出格式或调用工具。"
    return messages


def record_take(state,cursor,reply,Board,ep,bp,plan,validate,note,skill=None):
    prior=saved_board(state,cursor)
    partial=assemble(decode_group(reply),Board,ep,bp,plan,prior)
    group=partial.groups[0]
    if re.search(r"@(?:图片|音频|视频)\s*\d",group.videoPrompt):
        raise ValueError("出现尚未绑定的素材编号")
    bind_speech(group,bp)
    validate(partial,ep,[bp],partial=True)
    original=prior["groups"][cursor.groupIndex-1]
    take=state.setdefault("takes",{}).setdefault(cursor.slot,dict(active=1,versions=[
        dict(group=original,note="初版")
    ]))
    result=group.model_dump()
    if skill:
        result["takeSkill"]=SkillStamp.model_validate(skill).model_dump()
    take["versions"].append(dict(group=result,note=note))
    state.get("takeFailures",{}).pop(cursor.slot,None)


def pick(state,cursor):
    board=saved_board(state,cursor)
    slot=state.get("takes",{}).get(cursor.slot)
    if not slot or cursor.version>len(slot["versions"]):
        raise HTTPException(409,"该版本已不可用，请重新读取进度")
    chosen=slot["versions"][cursor.version-1]["group"]
    board["groups"][cursor.groupIndex-1]=chosen
    slot["active"]=cursor.version
    if "retakeGroup" in state:
        edited = [i for i in state["originalEdited"] if cursor.version == 1 or i != cursor.groupIndex]
        if edited:
            board["editedPromptIndices"] = edited
        else:
            board.pop("editedPromptIndices", None)


def clean_note(note):
    if SECRET.search(note) or not all(c.isprintable() or c in "\r\n\t　" for c in note):
        raise HTTPException(422,"修改方向含敏感信息或不可见字符，请移除后再试")
    return note.strip()
