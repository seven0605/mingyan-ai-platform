"""Offline, source-preserving segmentation. No provider calls or project constants."""
import re

VERSION='semantic-v2'


def visible_body_findings(scene):
    # Conservative evidence from actions only; quoted/offscreen mentions do not add cast.
    result=[]
    cue=r'(?:^|[。！？!?，,；;\s]|检查|检验|掀开|挑开|抬起|搬动|拖动|抱起|查看|扶住|翻动)'
    pattern=cue+r'(?:将|把)?(?P<name>[\u3400-\u9fff]{2,5}?)(?:的)?(?P<state>尸体|遗体|尸身)'
    for beat in scene['beats']:
        if beat['kind']!='action':continue
        for match in re.finditer(pattern,beat['text']):
            name=match['name']
            if re.search(r'(?:从|向|对|把|将|出|到|在|看|见)$',name):continue
            if any(word in name for word in ('一具','这具','那具','无名','具无','眼前','地上','床上','案上','自己','他的','她的')):continue
            label=name+match['state']
            if label not in [r['name'] for r in result]:result.append({'name':label,'evidence':beat['text'],'sourceRef':beat.get('sourceRef','')})
    return result


def visible_scene_characters(scene):
    return list(dict.fromkeys([*scene['characters'],*[r['name'] for r in visible_body_findings(scene)]]))


def spoken_parts(text,duration,limit):
    """Keep full beats when possible; long beats split only at actual punctuation."""
    if duration<=limit:return [(text,duration)]
    # Prefer complete sentences; only subdivide an overlong sentence into clauses.
    sentences=re.findall(r'.+?(?:[。！？!?；;]+[”’\"]*|$)',text,flags=re.S)
    atoms=[]
    for sentence in sentences:
        if duration*len(sentence)/max(1,len(text))>limit:
            atoms.extend(re.findall(r'.+?(?:[，,：:]+[”’\"]*|$)',sentence,flags=re.S))
        else:atoms.append(sentence)
    parts=[];current='';previous=0;position=0
    for atom in atoms:
        end=round(duration*(position+len(atom))/len(text))
        if end-previous>limit and current:
            boundary=round(duration*position/len(text));parts.append((current,boundary-previous));previous=boundary;current=''
        if end-previous>limit:
            raise ValueError('一段对白超过15秒且没有足够的自然句读；请调整剧本估时或在自然语义处补标点，原话未被截断')
        current+=atom;position+=len(atom)
    if current:parts.append((current,duration-previous))
    assert ''.join(t for t,_ in parts)==text and sum(d for _,d in parts)==duration
    merged=[];carry=''
    for text_part,seconds in parts:
        if seconds==0:carry+=text_part;continue
        merged.append((carry+text_part,seconds));carry=''
    if carry:
        text_part,seconds=merged[-1];merged[-1]=(text_part+carry,seconds)
    assert ''.join(t for t,_ in merged)==text
    return merged


def semantic_blueprints(episode,limit=15):
    blueprints=[];episode_cursor=0
    for scene in episode['scenes']:
        units=[]
        for ordinal,beat in enumerate(scene['beats']):
            duration=beat['estimatedSeconds']
            if beat['kind'] in ('dialogue','voiceover'):
                parts=spoken_parts(beat['text'],duration,limit)
            else:
                count=(duration+limit-1)//limit
                cuts=[round(i*duration/count) for i in range(count+1)]
                parts=[(beat['text'],b-a) for a,b in zip(cuts,cuts[1:])]
            for index,(text,seconds) in enumerate(parts):
                units.append(dict(kind=beat['kind'],speaker=beat['speaker'],text=text,sourceRef=beat.get('sourceRef',''),
                                  duration=seconds,continuation=index>0 and beat['kind'] not in ('dialogue','voiceover'),beatIndex=ordinal))
        if sum(u['duration'] for u in units)!=scene['estimatedSeconds']:raise ValueError('场次节拍估时与场次总时长不一致')
        pending=[];seconds=0;scene_cursor=0
        def emit():
            nonlocal pending,seconds,scene_cursor
            start=episode_cursor+scene_cursor;relative=0;source_units=[]
            for unit in pending:
                source_units.append(dict(**unit,startSeconds=relative,endSeconds=relative+unit['duration']));relative+=unit['duration']
            blueprints.append(dict(index=len(blueprints)+1,sceneIndex=scene['index'],startSeconds=start,endSeconds=start+seconds,
                durationSeconds=seconds,sceneHeading=scene['heading'],characters=visible_scene_characters(scene),props=scene['props'],
                sourceBeats=[{k:u[k] for k in ('kind','speaker','text','sourceRef')} for u in pending],sourceUnits=source_units))
            scene_cursor+=seconds;pending=[];seconds=0
        for unit in units:
            if pending and seconds+unit['duration']>limit:emit()
            pending.append(unit);seconds+=unit['duration']
        if pending:emit()
        episode_cursor+=scene['estimatedSeconds']
    return blueprints
