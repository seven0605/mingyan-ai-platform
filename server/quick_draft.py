"""Mingyan's direct chapter-to-screenplay path. No third-party app code.

Small groups bound both input size and output duration. Earlier drafts and the
assigned original text, rather than an auxiliary outline, remain authoritative.
"""
from __future__ import annotations

import json

from server.screenplay_generation import SYSTEM_PROMPT


def direct_ranges(state, *, batch=True):
    remaining = state['ranges'][len(state['episodes']):]
    limit = min(3, max(1, 360 // state['settings']['targetSeconds'])) if batch else 1
    selected, size = [], 0
    for assigned in remaining[:limit]:
        length = assigned['end'] - assigned['start']
        if selected and size + length > state['settings']['inputBudget']:
            break
        selected.append(assigned)
        size += length
    return selected


def direct_messages(source, state, ranges):
    previous = state['episodes'][-1] if state['episodes'] else state.get('previousContinuity')
    payload = {
        'task': '直接编写当前批剧本',
        'title': source['title'],
        'adaptationMode': state['settings']['adaptationMode'],
        'targetSeconds': state['settings']['targetSeconds'],
        'episodeOffset': state.get('episodeOffset', 0),
        'previousEnding': previous['episode']['endingState'] if previous else None,
        'previousContinuity': previous['continuity'] if previous else None,
        'assignments': [dict(episodeNumber=r['episodeNumber'], sourceRange=r['sourceRange'],
            allowedSourceRefs=r['sourceRefs'], source=source['content'][r['start']:r['end']]) for r in ranges],
    }
    instructions = (
        '\n本次直接出剧本正文，不另写摘要、人物索引、故事设定或分集总纲。'
        'assignments已列明每集独立原文范围；按给定集号顺序逐集完成，只使用该集source的事实，'
        '后集承接前集结尾，不能把后一集剧情提前到前集，也不能重复已经发生的事件。'
        'sourceRef和sourceRefs逐字使用对应allowedSourceRefs，不缩写章节标题。'
        '只输出JSON对象 {"episodes":[{"episode":完整单集剧本对象,"continuity":{'
        '"timeAndPlace":"本集结束时间地点","characterStates":[],"relationships":[], '
        '"knownInformation":[],"props":[],"unresolvedThreads":[]}}]}。'
        'continuity列出本集结束时的累计状态，未变化的状态继承，不凭空换服装、伤势、持物或人物知情。'
        '没有明确依据的状态不要编造。无需另写检查过程。'
    )
    base = SYSTEM_PROMPT.replace('只生成当前指定的一集，集号和目标时长必须与用户配置一致。',
        '仅生成assignments列明的剧集，集号和目标时长必须与用户配置一致。')
    if state['settings'].get('sourceKind') == 'script':
        base = '输入是现成剧本。只整理为约定结构、补齐镜头所需的场次和时长。不得改写剧情、说话人或对白，必须保留原有的分场和事件顺序。冲突时优先保留原剧本。' + base
    return [{'role': 'system', 'content': base + instructions},
            {'role': 'user', 'content': json.dumps(payload, ensure_ascii=False)}]


def direct_entries(data):
    if not isinstance(data, dict):
        raise ValueError('回复应为JSON对象')
    entries = data.get('episodes')
    # A single-episode reply from an existing text provider remains usable.
    if entries is None and 'episode' in data:
        entries = [data]
    if not isinstance(entries, list) or not entries:
        raise ValueError('episodes应包含本次请求的剧本正文')
    return entries
