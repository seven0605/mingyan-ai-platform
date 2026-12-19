import json
import shutil
import subprocess
from pathlib import Path
from uuid import uuid4

from server.app import AssetItem,AssetStandardSettings,asset_aspect_ratio,asset_standard_signature,is_collective_character
from server.asset_auto_prompt import compile_auto_prompt,templates

ROOT=Path(__file__).resolve().parents[2]


def test_frontend_and_automation_match_for_all_styles_kinds_and_eras():
    cases=[]
    for visual in templates()['styles']:
        for era in ['auto','han','tang','song','ming','qing']:
            for kind,name in [('character','男值班员'),('character','三位站务员'),('scene','候车大厅'),('prop','铜钥匙')]:
                item=AssetItem(id=str(uuid4()),kind=kind,name=name,description='性别：男性；提及女儿不改变本人性别' if kind=='character' else '仅本项目资产',visualAnchor='灰色布料或古铜材质，采用明确记录',continuityNotes='按已确认状态保留')
                cases.append(dict(item=item.model_dump(),standard=AssetStandardSettings(visualStandard=visual,costumeEra=era).model_dump()))
    result=subprocess.run([shutil.which('node') or 'node','scripts/test-asset-compiler.cjs'],input=json.dumps(cases),encoding='utf-8',capture_output=True,cwd=ROOT,check=True)
    outputs=json.loads(result.stdout)
    for case,out in zip(cases,outputs,strict=True):
        item=AssetItem.model_validate(case['item']);standard=AssetStandardSettings.model_validate(case['standard'])
        ratio=asset_aspect_ratio(standard.visualStandard,item.kind,item.name,item.visualAnchor)
        prompt=compile_auto_prompt(item,standard,is_collective_character(item.kind,item.name),ratio)
        assert out==dict(prompt=prompt,ratio=ratio,signature=asset_standard_signature(standard))
        assert '{{' not in prompt
        if item.kind=='character' and not is_collective_character(item.kind,item.name):
            assert '上排头像占45%' in prompt and '下排身体占55%' in prompt and '整个头、脸、头发均在画外' in prompt
        if item.kind=='prop':assert ratio in {'9:16','16:9','1:1'}
        if item.kind=='scene':assert ratio=='16:9' and '28mm' in prompt and '室内三面墙' in prompt


def test_exported_rules_match_user_template_and_frontend_source():
    assert templates()==json.loads((ROOT/'src/lib/assetCardTemplates.json').read_text(encoding='utf-8'))
    assert templates()['version']=='asset-single-scene-prop-20261202'
    assert '上排头像占45%'  in templates()['templates']['character']
    assert '一张16:9完整场景图片' in templates()['templates']['scene']
    assert '不展示细节特写' in templates()['templates']['prop']
    for prompt in templates()['templates'].values():
        assert '凤掌九天' not in prompt and '葬天人' not in prompt
