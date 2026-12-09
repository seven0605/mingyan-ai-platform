"""Local screenplay-to-shot compiler authored for Mingyan.

This is a deterministic first draft, not an AI directing/quality approval.
Dialogue fragments partition the original text exactly, including across groups.
"""
from __future__ import annotations


def group_source_literals(episode, blueprint):
    """Verbatim source references, not permission to add another visual subject.

    Keep speaker-prefixed dialogue fragments so a short quoted name cannot
    erase that name from unrelated visual instructions during validation.
    """
    if 'sourceUnits' in blueprint:
        return [u['speaker']+'：'+u['text'] if u['kind'] in ('dialogue','voiceover') and u['speaker'] else u['text'] for u in blueprint['sourceUnits']]
    cursor = 0
    for scene in episode['scenes']:
        if scene['index'] == blueprint['sceneIndex']:
            break
        cursor += scene['estimatedSeconds']
    else:
        return []
    start = blueprint['startSeconds'] - cursor
    end = start + blueprint['durationSeconds']
    literals = [scene['heading']]
    beat_cursor = 0
    for beat in scene['beats']:
        duration = beat['estimatedSeconds']
        left, right = max(start, beat_cursor), min(end, beat_cursor + duration)
        if left < right:
            if beat['kind'] in ('dialogue', 'voiceover'):
                text = beat['text'][int((left - beat_cursor) * len(beat['text']) / duration):
                                    int((right - beat_cursor) * len(beat['text']) / duration)]
                if text:
                    literals.append(f"{beat['speaker'] or '旁白'}：{text}")
            else:
                literals.append(beat['text'])
        beat_cursor += duration
    names = {name for item in episode['scenes'] for name in item['characters']}
    return sorted({text for text in literals if text and text.strip() not in names}, key=len, reverse=True)


def compile_quick_groups(episode, blueprints, *, aspect_ratio):
    scenes = {scene['index']: scene for scene in episode['scenes']}
    groups = []
    scene_starts = {}
    cursor = 0
    for scene in episode['scenes']:
        scene_starts[scene['index']] = cursor
        cursor += scene['estimatedSeconds']
    for blueprint in blueprints:
        scene = scenes[blueprint['sceneIndex']]
        start = blueprint['startSeconds'] - scene_starts[scene['index']]
        end = start + blueprint['durationSeconds']
        segments, dialogue = [], []
        beat_cursor = 0
        for beat in scene['beats']:
            duration = beat['estimatedSeconds']
            left, right = max(start, beat_cursor), min(end, beat_cursor + duration)
            if left < right:
                # Identical integer boundaries on adjacent groups ensure every
                # original character is included exactly once, in original order.
                voiced = beat['kind'] in ('dialogue', 'voiceover')
                text = (beat['text'][int((left - beat_cursor) * len(beat['text']) / duration):
                                    int((right - beat_cursor) * len(beat['text']) / duration)] if voiced else
                        beat['text'] if left == beat_cursor else '延续本节拍已经开始的动作，不重新开始。')
                line = f"{beat['speaker'] or '旁白'}：{text}" if voiced and text else ''
                if line:
                    dialogue.append(line)
                action = ('画面只保留本场出镜人物和环境，画外音不增加出镜人物，也不驱动画面人物对口型。'
                          if beat['kind'] == 'voiceover' else
                          f"{beat['speaker'] or '旁白'}的台词按当前时间段呈现，人物动作承接上一段。"
                          if voiced else text or '延续本节拍已经开始的动作，不重新开始。')
                segments.append(dict(startSeconds=left - start, endSeconds=right - start,
                    camera='稳定中近景，保持本场摄影机所在侧与视线方向。',
                    action=action, motionVisual='按剧本动作自然衔接，避免突然跳位。',
                    expression='依据本段动作和台词表演，不添加新的剧情反应。',
                    environment=scene['heading'], effects='无额外特效。',
                    sound=line or '当前场景环境声及动作音效，无背景音乐。'))
            beat_cursor += duration
        if 'sourceUnits' in blueprint:
            segments=[];dialogue=[]
            for unit in blueprint['sourceUnits']:
                voiced=unit['kind'] in ('dialogue','voiceover')
                line=f"{unit['speaker'] or '旁白'}：{unit['text']}" if voiced else ''
                if line:dialogue.append(line)
                action=('画外音不增加出镜人物，不驱动画面人物对口型。' if unit['kind']=='voiceover' else
                        f"{unit['speaker']}按完整台词表达，动作与切镜由当前导演模板编排。" if voiced else
                        '延续已经开始的动作，不重新开始；动作原句仅供识别：'+unit['text'] if unit['continuation'] else unit['text'])
                segments.append(dict(startSeconds=unit['startSeconds'],endSeconds=unit['endSeconds'],
                    camera='按本段观察目标选择景别，保持同场轴线。',action=action,
                    motionVisual='沿用当前动作相位和持物关系。',expression='依据原剧本已有信息表演。',
                    environment=scene['heading'],effects='无额外特效。',sound=line or '原场景环境声与动作拟音。'))
        if not segments:
            raise ValueError('剧本节拍未覆盖场次时间轴，不能快速拆镜')
        same_scene = bool(groups and groups[-1]['sceneIndex'] == scene['index'])
        continuity = ('承接上一镜末尾动作、人物位置、服装、持物和视线，动作不得重新开始。'
                      if same_scene else '按本场剧本建立场景与人物，场次切换不继承上一场空间站位。')
        group = {key: blueprint[key] for key in ('index', 'sceneIndex', 'startSeconds', 'endSeconds', 'durationSeconds')}
        group.update(purpose=scene['objective'], hookType='剧本节拍自然衔接',
            metadata=f"{scene['heading']} · 本地快捷拆镜草稿", sceneDescription=scene['heading'],
            firstFrameLock=continuity, segments=segments,
            qualityBase='人物身份、服装和场景外观以当前项目绑定资产为准。',
            visualStyle='沿用当前项目视觉标准及资产参考图。',
            subjects=blueprint.get('characters',scene['characters']) or ['场景环境'],
            spatialRelations='沿用剧本明确的空间关系；未指定的站位不作为已确认事实。',
            actionTimeline='\n'.join(f"{s['startSeconds']:g}—{s['endSeconds']:g}秒：{s['action']}" for s in segments),
            cameraLanguage='稳定机位、自然切换，保持同场轴线和屏幕方向。',
            emotionalTurn='依据当前节拍和台词推进，不增加剧情。', keyDialogue='\n'.join(dialogue),
            negativePrompt='无字幕、无水印、无背景音乐；不增加未出场人物；不重复上一镜台词和动作。',
            generationParams=f"{blueprint['durationSeconds']:g}秒，{aspect_ratio}，24fps", videoPrompt='')
        groups.append(group)
    return groups
