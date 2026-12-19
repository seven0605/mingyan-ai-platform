import type { AssetItem, AssetStandardSettings } from "../types";
import { isCollectiveCharacter, VISUAL_STANDARD_OPTIONS, assetAspectRatio } from "./assetStandards";
import data from "./assetCardTemplates.json";

export interface CompiledAssetPrompt {
  prompt: string;
  warnings: string[];
  standardLabel: string;
  eraLabel: string | null;
}

export function assetTemplate(item: AssetItem, settings: AssetStandardSettings) {
  const collective = isCollectiveCharacter(item.kind, item.name, item.visualAnchor);
  return collective ? data.groupTemplate : data.templates[item.kind].replaceAll("{{name}}", item.name).replaceAll("{{aspectRatio}}", assetAspectRatio(settings.visualStandard,item.kind,item.name,item.visualAnchor));
}

/** User asset-card rules shared with the packaged automation worker. */
export function compileAssetPrompt(item: AssetItem, settings: AssetStandardSettings): CompiledAssetPrompt {
  const collective = isCollectiveCharacter(item.kind, item.name, item.visualAnchor);
  const era = settings.costumeEra === "auto" ? null
    : (data.eraLabels as Record<string, string>)[settings.costumeEra] ?? settings.costumeEra;
  const template = assetTemplate(item, settings);
  const restriction = collective ? "仅补充本群体的明确人数、个体区别与服装。"
    : item.kind === "character" ? "单人同身份、同一主造型与妆发；其他剧情人物不入画，多种剧情状态不混搭。"
    : item.kind === "scene" ? "场景图只呈现固定空间、动线、建筑、陈设、材质与光源，禁止任何人物、人体、服装或表演。"
    : "纯道具图只呈现同一物体的结构、材质、尺寸与纹样，禁止人物、人手、人体或人物动作。";
  const prompt = [
    `【${data.name}｜${item.name}】`,
    `【画风】\n${data.styles[settings.visualStandard]}`,
    `【固定模板】\n${template}`,
    `【时代与身份】\n${era ? data.eraRule.replaceAll("{{era}}", era) : data.eraAuto}`,
    `【本资产具体细节】\n${restriction}\n剧本说明：${item.description}\n视觉锚点：${item.visualAnchor}\n连续性约束：${item.continuityNotes}`,
    `【参考与优先级】\n${data.rules}`,
    `【输出约束】画幅${assetAspectRatio(settings.visualStandard,item.kind,item.name,item.visualAnchor)}；保持本资产设计、材质与状态一致，禁止水印、乱码与无关内容。`,
  ].join("\n\n");
  return { prompt, warnings: [], eraLabel: era,
    standardLabel: VISUAL_STANDARD_OPTIONS.find((s) => s.id === settings.visualStandard)?.label ?? settings.visualStandard };
}

export function assetPromptTemplateManifest() { return data; }
