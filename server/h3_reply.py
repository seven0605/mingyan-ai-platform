"""Lossless normalization of completed assistant text; never invent missing shots."""
from __future__ import annotations
import json
import re
from server.model_reply import text_content

SECTIONS=('subject_definitions','summary','retention_analysis','detailed_description','overall_soundscape','non_diegetic_music')
LABELS={re.sub('[^a-z]','',key):key for key in SECTIONS}
LABELS.update({'主体定义':'subject_definitions','概述':'summary','保留分析':'retention_analysis','详细描述':'detailed_description','整体声景':'overall_soundscape','非叙事音乐':'non_diegetic_music'})


def section_key(value):
    return LABELS.get(re.sub(r'[^a-z\u4e00-\u9fff]','',str(value).lower()))


def normalize_h3_prompt(value):
    text=text_content(value).strip().lstrip('\ufeff')
    text=re.sub(r'^```(?:text|plaintext|json|markdown)?\s*|\s*```$', '', text, flags=re.I).strip()
    try: structured=json.loads(text)
    except (ValueError,TypeError):structured=None
    if isinstance(structured,str):return normalize_h3_prompt(structured)
    if isinstance(structured,dict):
        sections={section_key(key):value for key,value in structured.items() if section_key(key)}
        if all(key in sections for key in SECTIONS):
            # Strings and ordered text blocks retain their supplied content.
            if all(isinstance(sections[key],str) or (isinstance(sections[key],list) and all(isinstance(v,str) for v in sections[key])) for key in SECTIONS):
                text='\n'.join(key+':\n'+(sections[key] if isinstance(sections[key],str) else '\n'.join(sections[key])) for key in SECTIONS)
        else:
            for key in ('prompt','video_prompt','h3_prompt','content','text'):
                if isinstance(structured.get(key),str):return normalize_h3_prompt(structured[key])
    # Some compatible gateways insert a newline between streamed token chunks,
    # even inside a protocol identifier. Join only known heading identifiers.
    for key in SECTIONS:
        letters = [r"[_\s-]*" if char == '_' else re.escape(char)+r"\s*" for char in key]
        pattern = r"(?mi)^[ \t]*(?:#{1,6}\s*)?(?:\*\*|__)?" + ''.join(letters) + r"(?:\*\*|__)?[ \t]*[:：][ \t]*(?:\*\*|__)?"
        text=re.sub(pattern,key+':',text)
    # Protocol tokens may be split at arbitrary gateway stream boundaries.
    # Normalize only explicit shot headers and their supplied numeric timestamps.
    # The first shot has no timestamp: normalize its marker independently too.
    # Compatible gateways can split any part of an explicit marker across chunks.
    text=re.sub(r'(?mi)^[ \t]*\[\s*S\s*h\s*o\s*t\s*(\d(?:\s*\d)*)\s*\]',
                lambda m:'[Shot '+re.sub(r'\s','',m[1])+']',text)
    shot_pattern=r'(?mi)^\s*\[\s*S\s*h\s*o\s*t\s*(\d+)\s*\]\s*(?:A\s*t\s*)?(\d(?:\s*\d)?)\s*:\s*(\d\s*\d)(?:\s*\.\s*(\d(?:\s*\d){0,2}))?'
    def shot_header(match):
        number=int(match[1]);minute=re.sub(r'\s','',match[2]);second=re.sub(r'\s','',match[3]);fraction=re.sub(r'\s','',match[4] or '000').ljust(3,'0')
        return f'[Shot {number}] At {int(minute):02d}:{int(second):02d}.{fraction}'
    text=re.sub(shot_pattern,shot_header,text)
    text=re.sub(r'<\s*(/?)\s*d\s*>',lambda match:'<'+match[1]+'d>',text,flags=re.I)
    for kind in ('Picture','Subject'):
        pattern=r'<\s*'+r'\s*'.join(kind)+r'\s*(\d(?:\s*\d)*)\s*>'
        text=re.sub(pattern,lambda match:'<'+kind+' '+re.sub(r'\s','',match[1])+'>',text,flags=re.I)
    text=re.sub(r'(?mi)^D\s*i\s*a\s*l\s*o\s*g\s*u\s*e\s*:\s*','Dialogue: ',text)
    normalized=[]
    for line in text.splitlines():
        match=re.match(r'^\s*(?:#{1,6}\s*)?(?:\d+[.)]\s*)?[\[（(]?\s*(?:\*\*|__)?([A-Za-z_ -]+|主体定义|概述|保留分析|详细描述|整体声景|非叙事音乐)(?:\*\*|__)?\s*[\]）)]?\s*[:：]?\s*(?:\*\*|__)?(.*)$',line)
        key=section_key(match[1].strip()) if match else None
        if key:
            normalized.append(key+':')
            if match[2].strip():normalized.append(match[2].strip())
        else:normalized.append(line)
    return '\n'.join(normalized).strip()


def validate_h3_sections(content):
    headings=list(re.finditer(r'(?m)^('+ '|'.join(SECTIONS) +r'):\s*',content))
    found=[match[1] for match in headings]
    if found!=list(SECTIONS):
        missing=[key for key in SECTIONS if key not in found]
        raise ValueError('H3 回复缺少完整段落：'+(', '.join(missing) if missing else '段落重复或顺序错误')+'；模型回复已保存')
    for index,match in enumerate(headings):
        end=headings[index+1].start() if index+1<len(headings) else len(content)
        if not content[match.end():end].strip():raise ValueError('H3 回复段落为空：'+match[1]+'；模型回复已保存')


def validate_h3_times(content, seconds):
    shots=list(re.finditer(r'(?m)^\[Shot (\d+)\]',content))
    previous=-1.0
    for index,shot in enumerate(shots):
        end=shots[index+1].start() if index+1<len(shots) else len(content)
        block=content[shot.end():end]
        if index==0:continue
        match=re.match(r'\s*At\s+(\d{1,2}):(\d{2})(?:\.(\d{1,3}))?',block,flags=re.I)
        if not match:raise ValueError(f'H3 第{shot[1]}镜缺少可识别时间码；回复已保存')
        minute,second=int(match[1]),int(match[2]);fraction=float('0.'+(match[3] or '0'))
        start=minute*60+second+fraction
        if second>=60 or not (0<start<seconds) or start<=previous:
            raise ValueError(f'H3 第{shot[1]}镜时间码不在{seconds}秒范围内或顺序错误；回复已保存')
        previous=start


def normalize_source_dialogue(content, contracts):
    """Add H3 speech tags only around a source-exact, explicitly attributed line."""
    for speaker,dialogue in contracts:
        def token(text):return r'\s*'.join(re.escape(char) for char in text if not char.isspace())
        source_pattern=token(dialogue)
        pattern=(r'(?m)(^(?:Dialogue\s*:\s*)?'+token(speaker)+r'\s*[:：]\s*)(?:[“\"]\s*)?('+source_pattern+r')(?:\s*[”\"])?')
        content=re.sub(pattern,lambda match:match[1]+'<d>[Chinese] '+dialogue+'</d>',content)
    return content
