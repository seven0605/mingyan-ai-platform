"""User asset-card templates shared with the frontend compiler at build time."""
from functools import lru_cache
import json
from pathlib import Path


@lru_cache(maxsize=1)
def templates():
    return json.loads((Path(__file__).parent/'prompts/asset-prompt-templates.json').read_text(encoding='utf-8'))


def compile_auto_prompt(item, standard, collective, aspect_ratio):
    data=templates()
    era=None if standard.costumeEra=='auto' else data['eraLabels'].get(standard.costumeEra,standard.costumeEra)
    template=data['groupTemplate'] if collective else data['templates'][item.kind].replace('{{name}}',item.name).replace('{{aspectRatio}}',aspect_ratio)
    restriction=('仅补充本群体的明确人数、个体区别与服装。' if collective else {
        'character':'单人同身份、同一主造型与妆发；其他剧情人物不入画，多种剧情状态不混搭。',
        'scene':'场景图只呈现固定空间、动线、建筑、陈设、材质与光源，禁止任何人物、人体、服装或表演。',
        'prop':'纯道具图只呈现同一物体的结构、材质、尺寸与纹样，禁止人物、人手、人体或人物动作。',
    }[item.kind])
    return '\n\n'.join([
        f'【{data["name"]}｜{item.name}】',
        '【画风】\n'+data['styles'][standard.visualStandard],
        '【固定模板】\n'+template,
        '【时代与身份】\n'+(data['eraRule'].replace('{{era}}',era) if era else data['eraAuto']),
        '【本资产具体细节】\n'+restriction+'\n剧本说明：'+item.description+'\n视觉锚点：'+item.visualAnchor+'\n连续性约束：'+item.continuityNotes,
        '【参考与优先级】\n'+data['rules'],
        f'【输出约束】画幅{aspect_ratio}；保持本资产设计、材质与状态一致，禁止水印、乱码与无关内容。',
    ])


def card_prompt(item, standard, collective, ratio, supplied):
    """Never treat a settings signature as proof of card layout."""
    if item.kind != "character":
        return supplied
    data=templates()
    required=data['groupTemplate'] if collective else data['templates']['character'].replace('{{name}}',item.name)
    if ratio != ("16:9" if collective else "9:16"):
        raise ValueError("角色画幅与模板不一致，请重新保存资产清单")
    if not collective and any(x in supplied for x in (
            "无分栏", "无拼贴", "仅一张全身照", "单人全身定妆照", "不要四宫格", "禁止四宫格", "不得输出四宫格")):
        raise ValueError("单人资产卡不能用单张全身照，请在资产页按四宫格模板重绘")
    if required in supplied:
        return supplied
    if "【固定模板】" in supplied:
        raise ValueError("角色模板已变化，请重新编译后生成")
    return required+"\n\n【补充外观资料，不改变固定版式】\n"+supplied
