import json
import pytest
from pathlib import Path
from server.h3_prompting import build_h3_reference_messages, project_sized_h3_workflow, STYLES
from server.app import H3_DIRECTOR_STORYBOARD_SKILL,render_comfyui_workflow


def messages(style='live-action',ratio='16:9',era='auto',continuity=False,seconds=15):
    return build_h3_reference_messages(reference_lines=['<Picture 1>: 测试角色; sole visual authority.'],
        source_timeline='值班员说：列车进站了。',literal_lock_block='服装：深蓝制服，保持原文。',
        has_continuity=continuity,seconds=seconds,aspect_ratio=ratio,visual_standard=style,costume_era=era,director_skill=H3_DIRECTOR_STORYBOARD_SKILL)


@pytest.mark.parametrize('style',list(STYLES))
@pytest.mark.parametrize('ratio',['16:9','9:16'])
def test_project_style_ratio_period_and_exact_source_are_preserved(style,ratio):
    system,user=[m['content'] for m in messages(style,ratio)]
    assert STYLES[style] in user and f'15-second, {ratio}' in user
    assert 'Story period is unspecified' in user
    assert 'Ming-dynasty' not in user and 'Ming-dynasty' not in system
    assert '服装：深蓝制服，保持原文。' in user and '列车进站了。' in user
    assert '<Picture 1>' in user and 'subject_definitions:' in system and '<d>[Chinese]' in system
    assert 'NO exact first-frame anchor is supplied' in system and 'director skill' in system


def test_selected_period_and_continuity_do_not_leak_to_next_project():
    first=messages('handpainted-3d2d','9:16','song',True,5)[1]['content']
    second=messages('live-action','16:9','auto')[1]['content']
    assert 'period identifier: song' in first and '[keyframe completion + reference generation]' in first
    assert '5-second, 9:16' in first
    assert 'period identifier: song' not in second and '[keyframe completion + reference generation]' not in second
    assert '[reference generation]' in second


def test_project_sized_workflow_routes_both_axes_without_changing_weights():
    original=json.loads(Path('workflows/pika-h3-flex-ref2va-768p.json').read_text(encoding='utf-8'))
    workflow=project_sized_h3_workflow(original)
    assert project_sized_h3_workflow(workflow)==workflow
    for width,height,expected in [(1280,720,(1344,768)),(720,1280,(768,1344))]:
        rendered=render_comfyui_workflow(workflow,dict(width=width,height=height,prompt='test',seconds=5,seed=1,reference_1='one.png',reference_2='two.png',reference_3='three.png',reference_4='four.png'))
        node=next(v for v in rendered.values() if v['class_type']=='MiniMaxH3ReferenceToVideo')
        assert node['inputs']['width']==['project_frame_width_aligned',1]
        assert node['inputs']['height']==['project_frame_height_aligned',1]
        a=rendered['project_frame_width']['inputs']['value'];b=rendered['project_frame_height']['inputs']['value']
        # Expressions use the same safe arithmetic operations already supported
        # by the cloud's math node. Bound the evaluation to those operations.
        values=[]
        for key in ('project_frame_width_aligned','project_frame_height_aligned'):
            expression=rendered[key]['inputs']['expression']
            values.append(eval(expression,{'__builtins__':{},'max':max,'round':round},{'a':a,'b':b}))
        assert tuple(values)==expected
    for key,node in original.items():
        if node['class_type'] in ('CLIPLoader','UNETLoader','LoraLoaderModelOnly','VAELoader'):
            assert workflow[key]==node


def test_workflow_conversion_removes_unused_fixed_selector_and_keeps_input_immutable():
    source={'r':dict(class_type='ResolutionSelector',inputs={'aspect_ratio':'16:9 (Widescreen)'}),
            'h':dict(class_type='MiniMaxH3ReferenceToVideo',inputs={'width':['r',0],'height':['r',1],'model':'existing'})}
    converted=project_sized_h3_workflow(source)
    assert 'r' not in converted and 'r' in source
    assert source['h']['inputs']['width']==['r',0] and converted['h']['inputs']['model']=='existing'
    source['another']=dict(class_type='OtherNode',inputs={'width':['r',0]})
    assert 'r' in project_sized_h3_workflow(source)


@pytest.mark.parametrize('ratio',['1:1','',None])
def test_unsupported_aspect_is_rejected_before_any_network(ratio):
    with pytest.raises(ValueError):messages(ratio=ratio)
