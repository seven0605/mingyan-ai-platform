"""User asset-card templates shared with the frontend compiler at build time."""
from functools import lru_cache
import json
from pathlib import Path


@lru_cache(maxsize=1)
def templates():
    return json.loads((Path(__file__).parent/'prompts/asset-prompt-templates.json').read_text())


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
