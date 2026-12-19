"""Verbatim source evidence for current and archived board validation."""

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
