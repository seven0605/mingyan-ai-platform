"""Complete, named H3 reference routing; never sacrifice a character for a slot."""
from __future__ import annotations
import copy
import json
import re

NATIVE_REFERENCE_NODE='MiniMaxH3ReferenceToVideo'
# Native node's published autogrow limit; validated against the connected node.
NATIVE_REFERENCE_LIMIT=9


def reference_capacity(workflow):
    if any(node.get('class_type')==NATIVE_REFERENCE_NODE for node in workflow.values()):return NATIVE_REFERENCE_LIMIT
    slots=[int(value) for value in re.findall(r'\{\{reference_(\d+)\}\}',json.dumps(workflow))]
    return max(slots,default=0)


def complete_reference_selection(references,capacity,priority_text=''):
    unique={}
    for ref in references:unique.setdefault(ref['logicalId'],dict(ref))
    refs=list(unique.values())
    def rank(ref):
        if ref.get('role')=='continuity':return 0
        if ref.get('assetKind')=='character' or ref.get('role')=='identity':return 1
        if ref.get('assetKind')=='scene':return 2
        if ref.get('assetKind')=='prop':return 3
        return 1  # Unknown legacy references are mandatory, not assumed props.
    refs.sort(key=rank)
    required=[ref for ref in refs if rank(ref)<3]
    if len(required)>capacity:
        names='、'.join(dict.fromkeys(str(ref.get('name') or ref['logicalId']) for ref in required))
        raise ValueError(f'参考位不足：必须保留全部角色、身份图、场景及终帧，共{len(required)}张，当前支持{capacity}张：{names}')
    selected=refs[:capacity]
    return selected


def reference_audit(references,selected):
    chosen={ref['logicalId'] for ref in selected}
    omitted=[ref for ref in references if ref['logicalId'] not in chosen]
    if any(ref.get('assetKind')=='character' or ref.get('role') in ('identity','continuity') for ref in omitted):
        raise ValueError('角色或连续性参考图不可遗漏')
    return {'assigned':[{'picture':i,'assetId':ref.get('assetId',''),'name':ref['name'],'role':ref['role'],'imageId':ref['imageId']} for i,ref in enumerate(selected,1)],
            'omittedOptional':[{'name':ref['name'],'assetId':ref.get('assetId','')} for ref in omitted]}


def references_from_items(items):
    result={}
    for item in items:
        data=item.model_dump() if hasattr(item,'model_dump') else item
        for ref in data['assetReferences']:
            for role,image_id in [('identity',ref.get('identityMasterId')),('state',ref['imageId'])]:
                if not image_id:continue
                logical=(f"identity:{ref['assetId']}:{image_id}" if role=='identity' else f"{ref['assetId']}:{image_id}")
                saved=result.setdefault(logical,dict(logicalId=logical,assetId=ref['assetId'],assetKind=ref['kind'],imageId=image_id,name=ref['name'],role=role,itemIds=[]))
                if data['id'] not in saved['itemIds']:saved['itemIds'].append(data['id'])
    return list(result.values())


def expand_reference_workflow(workflow,count):
    result=copy.deepcopy(workflow)
    targets=[node for node in result.values() if node.get('class_type')==NATIVE_REFERENCE_NODE]
    if not targets:
        if count>reference_capacity(result):raise ValueError('当前自定义工作流没有足够参考位，不能省略角色')
        return result
    if not 1<=count<=NATIVE_REFERENCE_LIMIT:raise ValueError(f'H3参考图数量必须在1—{NATIVE_REFERENCE_LIMIT}之间')
    old_loaders=set()
    for node in targets:
        for key,value in list(node['inputs'].items()):
            if key.startswith('ref_images.ref_image_'):
                if isinstance(value,list):old_loaders.add(value[0])
                del node['inputs'][key]
    for index in range(1,count+1):
        placeholder='{{reference_'+str(index)+'}}'
        existing=next((key for key,node in result.items() if node.get('class_type')=='LoadImage' and node.get('inputs',{}).get('image')==placeholder),None)
        key=existing or 'mingyan_reference_'+str(index)
        if not existing:
            if key in result:raise ValueError('参考节点编号与已有工作流冲突')
            result[key]={'class_type':'LoadImage','inputs':{'image':placeholder}}
        for node in targets:node['inputs']['ref_images.ref_image_'+str(index-1)]=[key,0]
    def links(value):
        if isinstance(value,list):
            if len(value)==2 and isinstance(value[0],str) and isinstance(value[1],int):return {value[0]}
            return set().union(*(links(v) for v in value)) if value else set()
        if isinstance(value,dict):return set().union(*(links(v) for v in value.values())) if value else set()
        return set()
    used=links(result)
    for key in old_loaders-used:
        if result.get(key,{}).get('class_type')=='LoadImage':del result[key]
    return result


def authoritative_subject_definitions(references):
    groups={}
    for index,ref in enumerate(references,1):
        if ref.get('role')=='continuity':continue
        key=ref.get('assetId') or ref['logicalId']
        groups.setdefault(key,{'name':ref['name'],'kind':ref.get('assetKind','asset'),'pictures':[]})['pictures'].append((index,ref['role']))
    lines=[]
    for index,group in enumerate(groups.values(),1):
        pictures='; '.join(f'<Picture {number}> = '+('face/identity authority' if role=='identity' and group['kind']=='character' else 'this asset visual-state authority') for number,role in group['pictures'])
        if group['kind']=='character':
            rule="Use only these assigned pictures for this subject; never borrow another subject's face, age, hair or costume. Multiple views on one sheet depict the SAME person, not extra cast members."
        elif group['kind']=='scene':
            rule='Environment reference only: preserve architecture, layout, materials and lighting. Multiple views describe the same space; do not turn them into extra people, panels or cuts.'
        elif group['kind']=='prop':
            rule='Object reference only: preserve shape, scale, material and surface detail. Multiple views show the same object; do not create an extra human or import a hand from its reference sheet.'
        else:
            rule='Use only the assigned reference for this asset and its stated role; do not infer extra cast members or change asset type.'
        lines.append(f'<Subject {index}> = {group["name"]} ({group["kind"]}). {pictures}. {rule}')
    if any(ref.get('role')=='continuity' for ref in references):lines.append('The prior terminal frame is a composition/action continuity anchor, never a substitute for the separately assigned character identity references.')
    return '\n'.join(lines)


def bind_prompt_subjects(content, references):
    """Remap model subject tags before replacing definitions, preserving body roles."""
    match=re.search(r'(?s)^subject_definitions:(.*?)(?=\nsummary:)',content)
    if not match:raise ValueError('H3缺少人物绑定区段')
    by_asset={}
    picture_subject={}
    names={}
    for number,ref in enumerate(references,1):
        if ref.get('role')=='continuity':continue
        key=ref.get('assetId') or ref['logicalId']
        subject=by_asset.setdefault(key,len(by_asset)+1)
        picture_subject[number]=subject
        names[ref['name']]=subject
    definitions=match.group(1)
    chunks=re.split(r'(?i)(?=<(?:Subject)\s+\d+>|(?<![\w<])Subject\s+\d+\s*=)',definitions)
    mapping={}
    for chunk in chunks:
        label=re.match(r'(?i)\s*<?Subject\s+(\d+)>?',chunk)
        if not label:continue
        # Only the declaration's own asset name or assigned picture establishes identity.
        named={value for name,value in names.items() if name in chunk}
        pictured={picture_subject[int(n)] for n in re.findall(r'(?i)<Picture\s+(\d+)>',chunk) if int(n) in picture_subject}
        candidates=named or pictured
        if len(candidates)==1:mapping[int(label.group(1))]=next(iter(candidates))
    body=content[match.end():]
    def remap(found):
        number=int(found.group(1))
        if number not in mapping:raise ValueError(f'H3人物编号{number}无法对应已绑定角色，未提交视频')
        return '<Subject '+str(mapping[number])+'>'
    body=re.sub(r'(?i)<?Subject\s+(\d+)>?',remap,body)
    return 'subject_definitions:\n'+authoritative_subject_definitions(references)+'\n'+body.lstrip('\n')


def reference_asset_contracts(library, references):
    """Freeze only referenced assets' approved text; no secrets or unrelated cast."""
    required={str(ref.get('assetId','')) for ref in references if ref.get('assetId')}
    return {item['id']:{key:item.get(key,'') for key in ('name','kind','description','visualAnchor','continuityNotes')}
            for item in library['items'] if item['id'] in required}
