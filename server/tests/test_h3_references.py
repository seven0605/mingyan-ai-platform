import copy
import pytest
from server.h3_references import (reference_capacity,complete_reference_selection,reference_audit,expand_reference_workflow,bind_prompt_subjects)


def ref(name,kind='character',role='state'):
    return dict(logicalId=name,assetId=name,assetKind=kind,name=name,role=role,imageId=name+'-image')


def test_native_graph_expands_all_cast_and_preserves_weights_and_original():
    graph={'h3':{'class_type':'MiniMaxH3ReferenceToVideo','inputs':{'clip':['clip',0],'ref_images.ref_image_0':['load',0]}},'load':{'class_type':'LoadImage','inputs':{'image':'{{reference_1}}'}},'clip':{'class_type':'CLIPLoader','inputs':{'clip_name':'user-selected-weights'}}}
    before=copy.deepcopy(graph)
    expanded=expand_reference_workflow(graph,6)
    assert graph==before and reference_capacity(graph)==9
    assert expanded['clip']==before['clip']
    ports={k:v for k,v in expanded['h3']['inputs'].items() if k.startswith('ref_images.')}
    assert len(ports)==6
    assert [expanded[ports[f'ref_images.ref_image_{n}'][0]]['inputs']['image'] for n in range(6)]==['{{reference_'+str(n)+'}}' for n in range(1,7)]
    assert len(expand_reference_workflow(expanded,2)['h3']['inputs'])==3
    with pytest.raises(ValueError):expand_reference_workflow(graph,10)


def test_only_optional_props_may_overflow_with_explicit_audit():
    mandatory=[ref('end',role='continuity'),*[ref('cast'+str(n)) for n in range(5)],ref('scene','scene')]
    full=[*mandatory,*[ref('prop'+str(n),'prop') for n in range(4)]]
    selected=complete_reference_selection(full,9)
    audit=reference_audit(full,selected)
    assert selected[:7]==mandatory and len(selected)==9
    assert [x['name'] for x in audit['omittedOptional']]==['prop2','prop3']
    with pytest.raises(ValueError,match='参考位不足'):complete_reference_selection(mandatory,6)
    with pytest.raises(ValueError):reference_audit(full,[x for x in selected if x['name']!='cast0'])


def test_subject_remapping_does_not_exchange_roles_or_use_end_frame_as_identity():
    refs=[ref('end',role='continuity'),ref('甲'),ref('乙')]
    prompt='subject_definitions:\n<Subject 1> = 乙, <Picture 3>\n<Subject 2> = 甲, <Picture 2>\nsummary:\n<Subject 2> enters; <Subject 1> watches.'
    result=bind_prompt_subjects(prompt,refs)
    assert 'summary:\n<Subject 1> enters; <Subject 2> watches.' in result
    assert '<Subject 1> = 甲' in result and '<Picture 2>' in result
    assert 'never a substitute' in result
    with pytest.raises(ValueError,match='无法对应'):
        bind_prompt_subjects('subject_definitions:\n<Subject 1> = <Picture 1>\nsummary:\n<Subject 1> enters.',refs)


def test_scene_and_prop_definitions_are_not_written_as_human_identity_rules():
    from server.h3_references import authoritative_subject_definitions
    text=authoritative_subject_definitions([ref('角色'),ref('房间','scene'),ref('信封','prop')])
    lines=text.splitlines()
    assert 'SAME person' in lines[0]
    assert 'Environment reference only' in lines[1] and 'SAME person' not in lines[1] and 'face/identity' not in lines[1]
    assert 'Object reference only' in lines[2] and 'SAME person' not in lines[2] and 'age, hair or costume' not in lines[2]
