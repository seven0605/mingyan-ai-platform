import json,subprocess,shutil
from pathlib import Path
from server.app import AssetItem,AssetStandardSettings,asset_aspect_ratio
from server.asset_auto_prompt import compile_auto_prompt


def test_dimensions_units_and_shape_have_matching_prompt_and_request_frames():
    examples=[('测试瓶','高约7厘米、腹径约3厘米','9:16'),('测试牌','高10cm宽30cm','16:9'),
              ('测试杆','高1.5米、宽20毫米','9:16'),('方盒','高10cm宽10cm','1:1'),
              ('蜡烛','立式蜡烛','9:16'),('算盘','','16:9'),('铜印','','1:1')]
    cases=[]
    for name,anchor,ratio in examples:
        item=AssetItem(id='offline-example',kind='prop',name=name,visualAnchor=anchor)
        standard=AssetStandardSettings()
        assert asset_aspect_ratio(standard.visualStandard,item.kind,item.name,item.visualAnchor)==ratio
        prompt=compile_auto_prompt(item,standard,False,ratio)
        assert f'画幅{ratio}' in prompt and '仅生成一张' in prompt and '不展示细节特写' in prompt
        cases.append(dict(item=item.model_dump(),standard=standard.model_dump()))
    result=subprocess.run([shutil.which('node') or 'node','scripts/test-asset-compiler.cjs'],input=json.dumps(cases),encoding='utf-8',capture_output=True,check=True,cwd=Path(__file__).resolve().parents[2])
    assert [x['ratio'] for x in json.loads(result.stdout)]==[x[2] for x in examples]


def test_scene_has_interior_three_wall_rule_and_explicit_exterior_exception():
    for name in ['日 内 客厅','日 外 山路']:
        prompt=compile_auto_prompt(AssetItem(id='offline',kind='scene',name=name),AssetStandardSettings(),False,'16:9')
        assert '45°角' in prompt and '28mm' in prompt and '平视' in prompt
        assert '室内三面墙' in prompt and '外景不套此要求' in prompt
        assert '固定五区域' not in prompt and '摄影机移到' not in prompt
