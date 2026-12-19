"""Retain assistant output before parsing; never use reasoning as screenplay.

No request headers, keys, prompts or hidden reasoning are archived. Complete
episode objects may be recovered from a length-limited list; missing text is
never repaired, invented, or interpreted as executable code.
"""
from __future__ import annotations

import json
import re


class ModelReplyError(ValueError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def scrub(value, secret):
    if isinstance(value, str):
        return value.replace(secret, '[已隐藏密钥]') if secret else value
    if isinstance(value, list):
        return [scrub(item, secret) for item in value]
    if isinstance(value, dict):
        return {key: ('[已隐藏]' if key.lower() in {'api_key', 'apikey', 'authorization', 'cookie', 'password'}
                      else scrub(item, secret)) for key, item in value.items()}
    return value


def retain_chat_response(text, secret=''):
    """Keep output content + completion metadata, excluding hidden reasoning."""
    try:
        body = json.loads(text)
    except (ValueError, TypeError):
        return {'invalidEnvelope': scrub(text, secret)}
    if not isinstance(body, dict):
        return {'invalidEnvelopeType': type(body).__name__}
    choices = body.get('choices')
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        return {'missingChoices': True}
    choice = choices[0]
    message = choice.get('message')
    message = message if isinstance(message, dict) else {}
    content = message.get('content', choice.get('text'))
    if isinstance(content, list):
        content = [item for item in content if isinstance(item, str) or (
            isinstance(item, dict) and item.get('type', 'text') in ('text', 'output_text'))]
    elif isinstance(content, dict) and content.get('type', 'text') not in ('text', 'output_text'):
        content = None
    usage = body.get('usage')
    usage = usage if isinstance(usage, dict) else {}
    reason = choice.get('finish_reason')
    return scrub({'content': content, 'finishReason': reason if isinstance(reason, str) else None,
                  'refusal': message.get('refusal'),
                  'usage': {key: usage[key] for key in ('prompt_tokens', 'completion_tokens', 'total_tokens')
                            if isinstance(usage.get(key), (int, float))}}, secret)


def text_content(value):
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return ''.join(text_content(item) for item in value)
    if isinstance(value, dict):
        text = value.get('text')
        return text if isinstance(text, str) else ''
    return ''


def json_start(text, *, single_object=False):
    text = text.strip().lstrip('\ufeff')
    # Discard a separately marked reasoning section, never parse its examples.
    if single_object:
        # Strip only marked leading reasoning. Do not mine an unfinished
        # thought, or silently remove text from a quoted video prompt.
        text = re.sub(r'^(?:<think>.*?</think>\s*)+', '', text, flags=re.S|re.I)
        if re.search(r'</?(?:think|reasoning)\b',text,re.I):
            raise ModelReplyError("reasoning", "模型回复含未分离的推理内容，本组未采用")
        # A recognized heading is not an array. Never peel a partial list
        # or arbitrary bracketed text to get to an inner shot.
        text = re.sub(r'^\[\s*(?:分镜结果|分镜头提示词|导演分镜|分镜|JSON|输出结果)\s*\]\s*:?\s*',
                      '', text, count=1, flags=re.I)
    else:
        text = re.sub(r'<think>.*?</think>', '', text, flags=re.S).strip()
    if text.startswith('```'):
        text = re.sub(r'^```(?:json)?\s*', '', text, count=1, flags=re.I)
    if text.startswith('"'):
        try:
            decoded = json.loads(text)
            if isinstance(decoded, str):
                return decoded.strip()
        except ValueError:
            pass
    positions = [p for p in (text.find('{'), text.find('[')) if p >= 0]
    return text[min(positions):] if positions else text


def complete_episode_prefix(text, *, array_key='episodes', identity_keys=('episode', 'episodeNumber')):
    """Parse only complete top-level entries, never inner fragments of a draft."""
    decoder = json.JSONDecoder()
    text = json_start(text)
    position = 0
    if text.startswith('{'):
        position = 1
        while True:
            position += len(text[position:]) - len(text[position:].lstrip())
            try:
                key, end = decoder.raw_decode(text, position)
            except ValueError:
                return []
            if not isinstance(key, str):
                return []
            position = end
            position += len(text[position:]) - len(text[position:].lstrip())
            if text[position:position+1] != ':':
                return []
            position += 1
            position += len(text[position:]) - len(text[position:].lstrip())
            if key == array_key:
                break
            try:
                _, position = decoder.raw_decode(text, position)
            except ValueError:
                return []
            position += len(text[position:]) - len(text[position:].lstrip())
            if text[position:position+1] != ',':
                return []
            position += 1
    if text[position:position+1] != '[':
        return []
    position += 1
    entries = []
    while True:
        position += len(text[position:]) - len(text[position:].lstrip())
        try:
            entry, end = decoder.raw_decode(text, position)
        except ValueError:
            break
        if not isinstance(entry, dict) or not any(key in entry for key in identity_keys):
            break
        entries.append(entry)
        position = end
        position += len(text[position:]) - len(text[position:].lstrip())
        if text[position:position+1] != ',':
            break
        position += 1
    return entries


def _json_punctuation(text):
    """Repair only the container syntax, never punctuation inside dialogue."""
    result = []
    quoted = escaped = False
    symbols = dict(zip("｛｝［］：，", "{}[]:,"))
    for char in text:
        if quoted:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                quoted = False
        elif char == '"':
            quoted = True
        elif char in "\ufeff\u200b\u2060":
            continue
        elif char.isspace():
            char = " "
        else:
            char = symbols.get(char, char)
        result.append(char)
    return "".join(result)


def _unique_fields(pairs):
    # Keep the error independent of provider-supplied keys and text.
    result = {}
    for key, value in pairs:
        if key in result:
            raise ModelReplyError("duplicate_field", "同一分镜对象有重复字段，请核对模型原文后只保留一份")
        result[key] = value
    return result


def decode_chat_response(retained, *, episode_list=False, list_key=None, multiline_strings=False, single_object=False):
    if retained.get('refusal'):
        raise ModelReplyError('refusal', '文本服务拒绝生成本次内容')
    if 'invalidEnvelope' in retained or retained.get('invalidEnvelopeType') or retained.get('missingChoices'):
        raise ModelReplyError('envelope', '文本服务未返回可识别的对话响应（缺少有效 choices/message）')
    text = text_content(retained.get('content'))
    limited = retained.get('finishReason') in ('length', 'max_tokens')
    if not text.strip():
        raise ModelReplyError('output_limit' if limited else 'empty',
            '模型达到输出长度上限，但没有返回可用正文' if limited else '模型没有返回正文；不会把推理过程当成剧本')
    if limited and not (episode_list or list_key):
        raise ModelReplyError('output_limit', '模型回复达到输出长度上限；本步分析结果不完整，未采用该结果')
    if re.search(r'[｛｝［］：，\ufeff\u200b\u2060\u3000]', text):
        text = _json_punctuation(text)
    cleaned = json_start(text, single_object=single_object)
    try:
        # Some directors emit literal line breaks or tabs inside long video prompts.
        # Keep those characters verbatim. Never complete a truncated document.
        allow_lines = multiline_strings and not re.search(r'[\x00-\x08\x0b\x0c\x0e-\x1f]', cleaned)
        decoder = json.JSONDecoder(strict=not allow_lines, object_pairs_hook=_unique_fields if single_object else None)
        data, end = decoder.raw_decode(cleaned)
        trailing = cleaned[end:].strip().removeprefix('```').strip()
        if trailing.startswith(('{', '[')) or (single_object and re.search(r'\{|\[\s*[\[\]{}]', trailing)):
            raise ModelReplyError('multiple_json', '模型返回了多个独立JSON结果，无法确定应采用哪一个')
    except json.JSONDecodeError as error:
        if (limited and episode_list) or list_key:
            prefix = complete_episode_prefix(text, array_key=list_key or 'episodes',
                identity_keys=('id', 'name') if list_key else ('episode', 'episodeNumber'))
            if prefix:
                return {list_key or 'episodes': prefix}
        if limited:
            raise ModelReplyError('output_limit', '模型回复达到输出长度上限，正文已截断；不采用未完成内容') from error
        raise ModelReplyError('json_format', f'模型返回的JSON格式不完整（第{error.lineno}行、第{error.colno}列）') from error
    if single_object and isinstance(data,list):
        if len(data)!=1 or not isinstance(data[0],dict):
            raise ModelReplyError("json_root","本组需返回唯一分镜对象，不能从多个结果中猜选")
        data=data[0]
    if isinstance(data, list) and (episode_list or list_key):
        data = {list_key or 'episodes': data}
    if not isinstance(data, dict):
        raise ModelReplyError('json_root', '模型回复的JSON根结构应为对象')
    return data
