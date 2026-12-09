import json
import pytest
from server.h3_reply import SECTIONS,normalize_h3_prompt,validate_h3_sections


def complete():
    return '\n'.join(key+':\n'+('[Shot 1]\n<d>[Chinese] 列车来了。</d>' if key=='detailed_description' else 'Keep supplied content.') for key in SECTIONS)


@pytest.mark.parametrize('wrapper',['plain','markdown','json','quoted','text-blocks'])
def test_completed_reply_formats_normalize_without_changing_dialogue_or_shots(wrapper):
    text=complete()
    if wrapper=='markdown':text='```text\n'+text.replace('subject_definitions:','## **Subject Definitions:**').replace('summary:','**Summary:**').replace('overall_soundscape:','### Overall Soundscape：')+'\n```'
    elif wrapper=='json':text=json.dumps({key:('[Shot 1]\n<d>[Chinese] 列车来了。</d>' if key=='detailed_description' else 'Keep supplied content.') for key in reversed(SECTIONS)},ensure_ascii=False)
    elif wrapper=='quoted':text=json.dumps(text,ensure_ascii=False)
    elif wrapper=='text-blocks':text=[{'type':'text','text':text[:40]},{'type':'output_text','text':text[40:]}]
    normalized=normalize_h3_prompt(text);validate_h3_sections(normalized)
    assert '[Shot 1]' in normalized and '<d>[Chinese] 列车来了。</d>' in normalized


@pytest.mark.parametrize('text',['', 'summary:\nIncomplete',complete().replace('non_diegetic_music:\nKeep supplied content.','non_diegetic_music:')])
def test_missing_or_empty_sections_never_invented(text):
    with pytest.raises(ValueError):validate_h3_sections(normalize_h3_prompt(text))


def test_gateway_line_breaks_inside_heading_identifiers_are_restored_losslessly():
    text=complete().replace('overall_soundscape:', 'overall_sound\nscape:').replace('non_diegetic_music:', 'non_diegetic_\nmusic:')
    normalized=normalize_h3_prompt(text);validate_h3_sections(normalized)
    assert '<d>[Chinese] 列车来了。</d>' in normalized


@pytest.mark.parametrize('timestamp',['01:00.000','00:15.000','00:60.000'])
def test_time_codes_outside_requested_video_are_rejected(timestamp):
    from server.h3_reply import validate_h3_times
    with pytest.raises(ValueError):validate_h3_times('[Shot 1] Action.\n[Shot 2] At '+timestamp+'. Action.',15)


def test_valid_time_codes_and_no_exact_first_frame_mode():
    from server.h3_reply import validate_h3_times
    from server.tests.test_h3_project_context import messages
    validate_h3_times('[Shot 1] Action.\n[Shot 2] At 00:01.000. Action.',15)
    for message in messages():
        assert 'NO exact first-frame anchor is supplied' in message['content']
    assert 'Only <Picture 1> is the exact prior terminal frame' in messages(continuity=True)[0]['content']


def test_stream_split_timecode_and_unprefixed_header_preserve_numeric_start():
    from server.h3_reply import validate_h3_times
    content=normalize_h3_prompt('[Shot 1] 00:00\n.000\nAction.\n[Shot 2] 00\n:07.000\nAction.')
    assert '[Shot 2] At 00:07.000' in content
    validate_h3_times(content,15)


def test_unquoted_source_dialogue_is_wrapped_only_when_exact_and_attributed():
    from server.h3_reply import normalize_source_dialogue
    from server.app import h3_dialogue_contract_entries,h3_dialogue_contract_lines
    source='值班员：列车来了。\n站长：“请站到黄线后。”'
    assert h3_dialogue_contract_lines(source)==['列车来了。','请站到黄线后。']
    reply='Dialogue: 值\n班员："列车\n来了。"\nAction: 值班员在站台等候。'
    fixed=normalize_source_dialogue(reply,h3_dialogue_contract_entries(source))
    assert '<d>[Chinese] 列车来了。</d>' in fixed
    assert '<d>[Chinese] 请站到黄线后。</d>' not in fixed
    assert normalize_source_dialogue('Action: 值班员等待。',h3_dialogue_contract_entries(source))=='Action: 值班员等待。'


def test_stream_breaks_inside_reference_and_speech_markers_are_lossless():
    text=normalize_h3_prompt('Subject: <Pic\nture 1>\n[Shot 1]\n<d\n>列车来了。</\nd>')
    assert '<Picture 1>' in text and '<d>列车来了。</d>' in text


@pytest.mark.parametrize('boundary',range(1,len('[Shot 1]')))
def test_first_shot_marker_split_at_every_gateway_boundary(boundary):
    from server.h3_reply import validate_h3_times
    marker='[Shot 1]'
    broken=marker[:boundary]+'\n'+marker[boundary:]
    source=complete().replace(marker,broken)+'\n'
    normalized=normalize_h3_prompt(source)
    validate_h3_sections(normalized)
    assert normalized.count('[Shot 1]')==1
    assert '<d>[Chinese] 列车来了。</d>' in normalized
    validate_h3_times(normalized,15)


def test_first_and_later_markers_split_without_inventing_missing_shots():
    from server.h3_reply import validate_h3_times
    text='[Shot 1\n]\nAction.\n[\nShot 2] At 00:10.000\nAction.'
    normalized=normalize_h3_prompt(text)
    assert normalized=='[Shot 1]\nAction.\n[Shot 2] At 00:10.000\nAction.'
    validate_h3_times(normalized,15)
    assert '[Shot 1]' not in normalize_h3_prompt('[Shot 2] At 00:10.000 Action.')
