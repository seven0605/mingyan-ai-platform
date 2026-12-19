"""Normalize one director reply without synthesizing shots, dialogue or a video prompt."""
import re

from pydantic import ValidationError
from server.director_skills import SECRET
from server.model_reply import text_content

MAX_REPLY = 96000
TIME_KEYS = ("index", "sceneIndex", "startSeconds", "endSeconds", "durationSeconds")
LABELS = {"videoPrompt":"视频提示词", "segments":"分镜段落", "sound":"声音", "expression":"表演",
          "action":"动作", "motionVisual":"运动描述", "camera":"运镜", "environment":"环境",
          "effects":"特效", "startSeconds":"起始时间", "endSeconds":"结束时间", "subjects":"出镜主体",
          "styleBible":"视觉风格", "spatialRelations":"空间关系", "firstFrameLock":"首帧描述"}

def recoverable_text(reply):
    """Only the assistant's public text can be offered for local correction."""
    if reply.get("refusal") or "content" not in reply:
        return ""
    text = text_content(reply["content"]).strip()
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S|re.I).strip()
    if (len(text)>MAX_REPLY or SECRET.search(text) or re.search(
            r'(?i)</?(?:think|reasoning)\b|"(?:reasoning\w*|authorization|password|cookie|api[_-]?key|token)"\s*:', text)
            or re.search(r"[\ud800-\udfff]",text)):
        return ""
    return text

def as_text(value):
    if isinstance(value,list) and all(isinstance(v,str) for v in value):
        return "\n".join(value)
    return value

def required(value, label):
    value=as_text(value)
    if not isinstance(value,str) or not value.strip():
        raise ValueError(f"{label}缺失或格式不符")
    return value.strip()

def normalize_keys(fields, names):
    """Only accept a documented spelling variant when its value is unambiguous."""
    out=dict(fields)
    for name in names:
        alias=re.sub("[A-Z]",lambda m:"_"+m[0].lower(),name)
        if alias==name or alias not in out:
            continue
        value=out.pop(alias)
        if name in out and out[name]!=value:
            raise ValueError(f"{LABELS.get(name,name)}出现两种不同的值，需核对")
        out[name]=value
    return out


_SECONDS=re.compile(r"([0-9]+(?:\.[0-9]+)?)\s*(?:s|秒|seconds?)", re.I)
_INTERVAL=re.compile(r"\s*(\d+(?:\.\d+)?)\s*(?:秒|s)?\s*(?:-|–|—|~|至)\s*(\d+(?:\.\d+)?)\s*(?:秒|s)?\s*", re.I)


def time_value(value):
    if isinstance(value,bool):
        raise ValueError("时间码不可使用是或否")
    match=_SECONDS.fullmatch(value.strip()) if isinstance(value,str) else None
    return float(match[1]) if match else value


def normalize_shot(shot, i):
    shot=normalize_keys(shot,("motionVisual","startSeconds","endSeconds","timeRange"))
    if "timeRange" in shot:
        interval=shot["timeRange"]
        match=_INTERVAL.fullmatch(interval) if isinstance(interval,str) else None
        if not match:
            raise ValueError(f"第 {i} 镜的时间范围无法识别")
        for k,bound in zip(("startSeconds","endSeconds"),match.groups(),strict=True):
            if k in shot:
                try:
                    same=float(time_value(shot[k]))==float(bound)
                except (TypeError,ValueError):
                    same=False
                if not same:
                    raise ValueError(f"第 {i} 镜存在两组冲突的时间码")
            shot[k]=float(bound)
    for k in ("startSeconds","endSeconds"):
        if k in shot:
            shot[k]=time_value(shot[k])
    return shot


def assemble(data, Board, ep, bp, plan, prior):
    # Accept the flat contract and legacy wrappers. Reject ambiguous alternatives.
    if not isinstance(data,dict):
        raise ValueError("需提供一组分镜对象")
    data=normalize_keys(data,("episodeNumber","styleBible","continuityNotes"))
    if "groups" in data or "group" in data:
        if any(k in data for k in ("videoPrompt","video_prompt","segments","shots")):
            raise ValueError("分镜同时包含内外两份镜头数据，需核对")
        rows = data.get("groups",data.get("group"))
        if isinstance(rows,dict):
            rows=[rows]
        if ("groups" in data and "group" in data) or not isinstance(rows,list) or len(rows)!=1 or not isinstance(rows[0],dict):
            raise ValueError("本次应仅返回一个分镜组")
        group=dict(rows[0])
    else:
        group=dict(data)
    group=normalize_keys(group,(*TIME_KEYS,"episodeNumber","firstFrameLock","spatialRelations","videoPrompt","styleBible"))
    for source in (data,group):
        if "episodeNumber" in source and str(source["episodeNumber"])!=str(ep.episodeNumber):
            raise ValueError("分镜集数与已确认剧本不一致")
    for key in TIME_KEYS:
        if isinstance(group.get(key),bool):
            raise ValueError("分镜编号与时间字段须为数字")
        if key.endswith("Seconds") and key in group:
            group[key]=time_value(group[key])
        # Supplied values are still checked by the canonical timeline validator.
        if group.get(key) is None:
            group[key]=bp[key]
    group["videoPrompt"]=required(group.get("videoPrompt"),"视频提示词")
    if "shots" in group and "segments" in group and group["segments"]!=group["shots"]:
        raise ValueError("本组包含两份不一致的镜头列表")
    shots=group.get("segments",group.get("shots"))
    if isinstance(shots,dict):
        shots=[shots]
    if not isinstance(shots,list) or not shots or len(shots)>120:
        raise ValueError("缺少有效的分镜段落")
    normalized=[]
    for i,shot in enumerate(shots,1):
        if not isinstance(shot,dict):
            raise ValueError(f"第 {i} 镜不是有效的镜头对象")
        shot=normalize_shot(shot,i)
        for k in ("camera","action","motionVisual","expression","environment","effects","sound"):
            if k=="effects" and shot.get(k) in (None,"",[]):
                shot[k]="无"
            shot[k]=required(shot.get(k),f"第 {i} 镜的{LABELS[k]}")
        normalized.append(shot)
    group["segments"]=normalized
    first=normalized[0]
    # Derive ancillary summaries only from validated source fields and the submitted shots.
    style=(prior or {}).get("styleBible") or as_text(data.get("styleBible") or group.get("styleBible")) or as_text(group.get("visualStyle")) or first["environment"]
    style=required(style,"视觉风格")
    subjects=group.get("subjects")
    if isinstance(subjects,str):
        subjects=[subjects]
    if not isinstance(subjects,list) or not subjects or any(not isinstance(s,str) or not s.strip() for s in subjects):
        raise ValueError("出镜主体缺失或格式不符")
    group["subjects"]=subjects
    group.pop("takeSkill",None)
    group["authoredAssetIds"]=None
    group["keyDialogue"]=""
    lock=required(group.get("firstFrameLock") or group.get("spatialRelations"),"首帧描述")
    defaults=dict(purpose=first["action"], hookType="动作与表演", metadata=f"第{ep.episodeNumber}集 · {bp.get('sceneHeading','')} · 第{bp['index']}组",
        sceneDescription=first["environment"], firstFrameLock=lock, spatialRelations=lock,
        qualityBase="保持造型、光影和动作连续，口型与原声同步",visualStyle=style,
        actionTimeline="\n".join(f"{s.get('startSeconds')}–{s.get('endSeconds')}秒 {s['action']}" for s in normalized),
        cameraLanguage="\n".join(s["camera"] for s in normalized),
        emotionalTurn=" → ".join(s["expression"] for s in normalized),
        negativePrompt="无字幕、无水印、无配乐，不新增人物，避免人物及服装漂移、空间跳变、肢体畸形、口型错位、穿模与闪烁",
        generationParams=f"{plan.targetModel or '通用视频'}，{plan.aspectRatio}，24fps，{bp['durationSeconds']:g}秒")
    for k,default in defaults.items():
        value=as_text(group.get(k))
        group[k]=value if isinstance(value,str) and value.strip() else default
    notes=data.get("continuityNotes")
    if isinstance(notes,str):
        notes=[notes]
    if not isinstance(notes,list) or not notes or not all(isinstance(s,str) and s.strip() for s in notes):
        notes=[group["spatialRelations"]]
    try:
        return Board(episodeNumber=ep.episodeNumber,episodeTitle=ep.title,styleBible=style,
                     groups=[group],continuityNotes=notes)
    except ValidationError as exc:
        loc=exc.errors(include_input=False,include_url=False)[0]["loc"]
        prefix=f"第 {loc[-2]+1} 镜的" if "segments" in loc and isinstance(loc[-2],int) else ""
        raise ValueError(prefix+LABELS.get(loc[-1],str(loc[-1]))+"缺失或格式不符") from None


def decode_group(reply):
    """A comma before a closing delimiter is safe to remove only outside strings."""
    from server.model_reply import ModelReplyError, decode_chat_response, _json_punctuation
    try:
        return decode_chat_response(reply,multiline_strings=True,single_object=True)
    except ModelReplyError as exc:
        if exc.code!="json_format":
            raise
        text=text_content(reply.get("content"))
        if len(text)>MAX_REPLY:
            raise
        result=[]
        quoted=escaped=False
        # Normalize container punctuation before stripping a trailing comma.
        # The quoted prompt itself must survive the combined repairs unchanged.
        for ch in _json_punctuation(text):
            if quoted:
                if escaped:
                    escaped=False
                elif ch=="\\":
                    escaped=True
                elif ch=='"':
                    quoted=False
            elif ch=='"':
                quoted=True
            elif ch in "}]":
                i=len(result)-1
                while i>=0 and result[i].isspace():
                    i-=1
                if i>=0 and result[i]==",":
                    result[i]=" "
            result.append(ch)
        return decode_chat_response(dict(reply,content="".join(result)),multiline_strings=True,single_object=True)
