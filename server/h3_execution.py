"""Native speech contracts. Checks input structure, never claims audio/visual quality."""
import re
from server.h3_reply import SECTIONS

EXECUTION_RULES = """
AUTHORITATIVE NATIVE SPEECH AND ACTION RULES (override conflicting template examples):
Put literal dialogue ONLY in the corresponding Shot in detailed_description.
overall_soundscape contains ambience, physical foley and non-verbal sound only,
never dialogue or a pointer to words declared elsewhere. non_diegetic_music has no dialogue.
Write each actual vocal source as <Subject N> (Sx) immediately before its spoken
<d>[Chinese] original words</d>. Subject numbers identify visual assets; speaker
numbers identify actual vocal sources in THIS target clip, starting at S1 in order
of first vocal event (including non-verbal vocal events). Do not number silent cast.
Reuse each voice ID consistently, including off-screen speech. Character identity,
delivery and names remain outside <d>. Do not speak attribution names or directions.
All original words and punctuation must appear exactly once in order, with no extra
words. Split dialogue only at a natural semantic boundary. When one source utterance
crosses a picture cut, end the earlier <d> chunk with <scenetrans> and begin the next
chunk with <scenetrans>; explicitly continue the same speaker across that cut.
The joined chunks, excluding language/continuity tokens, equal the source verbatim.
If no source dialogue is supplied, add no intelligible speech, narration or muttering.
Decide cuts from information and physical action, never a fixed quota or a mandatory
four-second speech cut. A line or an object-contact chain may use one continuous shot.
For every action identify the actor, object, starting holder/support/location,
contact or movement, resulting holder/support/location and visible completion.
Showing an object is not handing it over: when only showing it, keep it in the same
actor's specified hand and keep the listener's hands away. A real transfer must show
giver, receiver and object contact and retain the resulting ownership afterwards.
Establish the specific support carrying a body/object before tipping it; a nearby
cabinet is not that support. Do not invent a missing support to satisfy an action.
Express an emotional change through source-supported gaze, breath and facial muscle
behaviour; do not turn a literary expression into a literal skin-colour effect.
The end state of a shot is the next shot's start state. A supplied prior terminal
image is an anchor, not proof that the expected action succeeded. The text compiler
cannot inspect pixels: do not claim a fall, collision or handoff is visible or already
completed just because the screenplay expected it. Preserve source facts and do not
invent a new action or handoff to reconcile an unknown or inconsistent prior state.
Keep rules concise; do not repeat blanket restrictions in every shot.
""".strip()


def normalized_words(text):
    return re.sub(r'[\s“”"\']+', '', text)


def speech_text(text):
    text=re.sub(r'^\s*\[Chinese\]\s*','',text,count=1,flags=re.I)
    return re.sub(r'<(?:scenetrans|cutoff)>','',text)


def exact_dialogue(content, lines):
    spoken=''.join(speech_text(x) for x in re.findall(r'<d>(.*?)</d>',content,re.S))
    return normalized_words(spoken)==normalized_words(''.join(lines))


def sections(content):
    headings=list(re.finditer(r'(?m)^('+ '|'.join(SECTIONS)+r'):\s*',content))
    return {m[1]:content[m.end():headings[i+1].start() if i+1<len(headings) else len(content)] for i,m in enumerate(headings)}


def subject_names(references):
    assets={};names={}
    for ref in references:
        if ref.get('role')=='continuity':continue
        key=ref.get('assetId') or ref.get('logicalId')
        index=assets.setdefault(key,len(assets)+1)
        if ref.get('assetKind')=='character':names[ref['name']]=index
    return names


def validate_speech_execution(content, entries, references=()):
    parts=sections(content);body=parts.get('detailed_description','')
    for key,text in parts.items():
        if key!='detailed_description' and re.search(r'</?d>',text):
            raise ValueError('对白必须写入对应镜头，不能放在声景或其他段落；原回复已保留，未提交视频')
    lines=[text for _,text in entries]
    if not exact_dialogue(content,lines):
        raise ValueError('对白存在漏字、加词、重复或顺序变化；原回复已保留，未提交视频')
    events=list(re.finditer(r'<d>(.*?)</d>',body,re.S))
    if not events:return
    first_shot=body.find('[Shot 1]')
    if first_shot<0 or any(m.start()<first_shot for m in events):
        raise ValueError('对白必须位于具体镜头内；原回复已保留，未提交视频')
    # All IDs in the timeline refer to actual vocal sources, including non-verbal ones.
    order=[]
    for match in re.finditer(r'\(S(\d+)\)',body):
        value=int(match[1])
        if value not in order:order.append(value)
    if order!=list(range(1,len(order)+1)):
        raise ValueError('说话人编号须按本段实际发声顺序从S1开始；原回复已保留，未提交视频')
    names=subject_names(references);voice_by_owner={};owner_by_voice={}
    source_offsets=[];total=0
    for speaker,text in entries:
        size=len(normalized_words(text));source_offsets.append((total,total+size,speaker));total+=size
    offset=0;previous=None
    for index,event in enumerate(events):
        shot_start=body.rfind('[Shot ',0,event.start())
        start=max(shot_start,events[index-1].end() if index else 0)
        prefix=body[start:event.start()]
        # Require local attribution; never infer it from cast definitions or a previous cut.
        attributions=list(re.finditer(r'<Subject (\d+)>\s*\(S(\d+)\)',prefix))
        named=list(re.finditer(r'([^\n:：<>]{1,80}?)\s*\(S(\d+)\)',prefix)) if not attributions else []
        if not attributions and not named:
            raise ValueError('镜头对白缺少明确的主体与说话人绑定；原回复已保留，未提交视频')
        if not re.match(r'^\s*\[Chinese\]',event[1],re.I):
            raise ValueError('中文对白缺少语言标记；原回复已保留，未提交视频')
        chunk=normalized_words(speech_text(event[1]));end=offset+len(chunk)
        owners={speaker for lo,hi,speaker in source_offsets if lo<end and hi>offset}
        if len(owners)!=1 or not chunk:
            raise ValueError('对白块混合不同人物或为空；原回复已保留，未提交视频')
        owner=next(iter(owners))
        if attributions:
            identity,voice=map(int,attributions[-1].groups())
            if owner not in names or names[owner]!=identity:
                raise ValueError('对白说话人与原文角色不一致；原回复已保留，未提交视频')
        else:
            match=named[-1];voice=int(match[2])
            if not re.search(re.escape(owner)+r'\s*$',match[1]):
                raise ValueError('画外音说话人与原文角色不一致；原回复已保留，未提交视频')
        if voice_by_owner.get(owner,voice)!=voice or owner_by_voice.get(voice,owner)!=owner:
            raise ValueError('同一声音编号对应了不同人物；原回复已保留，未提交视频')
        voice_by_owner[owner]=voice;owner_by_voice[voice]=owner
        # Crossing a cut within the same source utterance needs paired native markers.
        line_index=next(i for i,(lo,hi,_) in enumerate(source_offsets) if lo<=offset<hi)
        if previous and previous['line']==line_index and previous['shot']!=shot_start:
            if not previous['raw'].rstrip().endswith('<scenetrans>') or not re.sub(r'^\s*\[Chinese\]\s*','',event[1],count=1,flags=re.I).lstrip().startswith('<scenetrans>'):
                raise ValueError('跨镜头台词缺少成对的连续标记；原回复已保留，未提交视频')
        previous=dict(line=next(i for i,(lo,hi,_) in enumerate(source_offsets) if lo<end<=hi),shot=shot_start,raw=event[1]);offset=end
