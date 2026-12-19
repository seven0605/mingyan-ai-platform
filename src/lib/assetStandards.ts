import type {
  AssetStandardSettings,
  AssetVisualStandard,
  CostumeEra,
} from "../types";

export interface VisualStandardOption {
  id: AssetVisualStandard;
  label: string;
  shortLabel: string;
  summary: string;
  layout: string;
  compatibleWithChineseCostume: boolean;
}

export interface CostumeEraOption {
  id: CostumeEra;
  label: string;
  detail: "detailed" | "foundation" | "unset";
}

export const DEFAULT_ASSET_STANDARD: AssetStandardSettings = {
  visualStandard: "live-action",
  costumeEra: "auto",
};

export const ASSET_PROMPT_TEMPLATE_VERSION = "asset-single-scene-prop-20261202";

export function isCollectiveCharacter(kind: "character" | "scene" | "prop", name: string, details = "") {
  if (kind !== "character") return false;
  if (/^(?:[2-9２-９]|[1-9][0-9]+|[两二三四五六七八九十数几]+)(?:名|位|个)(?!月)/.test(details.trim())) return true;
  const value = name.trim().normalize("NFKC");
  if (/(?:们|众人|卫众|护卫们|婆子侍女)$/.test(value) || /^(?:一众|一群|众多|众位|若干|多名|成群)/.test(value)) return true;
  const count = /^([0-9一二三四五六七八九十百千万两数几]+)(?:名|位|个|人)/.exec(value)?.[1];
  return Boolean(count && (/^[0-9]+$/.test(count) ? Number(count) > 1 : count !== "一"));
}

export function assetStandardSignature(settings: AssetStandardSettings) {
  return `${settings.visualStandard}|${settings.costumeEra}|${ASSET_PROMPT_TEMPLATE_VERSION}`;
}

export function assetAspectRatio(
  standard: AssetVisualStandard,
  kind: "character" | "scene" | "prop",
  name = "",
  details = "",
) {
  if (isCollectiveCharacter(kind, name, details)) return "16:9";
  void standard; // The card format is independent of the selected visual style.
  if (kind === "prop") return propAspectRatio(name, details);
  return kind === "scene" ? "16:9" : "9:16";
}

export function propAspectRatio(name: string, details = "") {
  const measure = (labels: string) => {
    const match = new RegExp(`(?:${labels})[约为度：:\\s]*([0-9]+(?:\\.[0-9]+)?)\\s*(厘米|毫米|米|cm|mm|m)`, "i").exec(details);
    return match ? Number(match[1]) * ({ "毫米": 0.1, mm: 0.1, "米": 100, m: 100 }[match[2].toLowerCase()] ?? 1) : null;
  };
  const height = measure("高度|高"), width = measure("宽度|宽|腹径|直径");
  if (height && width) return width / height > 1.4 ? "16:9" : width / height < 0.7 ? "9:16" : "1:1";
  if (/横向|横放|横版/.test(details)) return "16:9";
  if (/竖向|竖放|立式/.test(details)) return "9:16";
  if (/瓶|剑|长刀|伞|长枪|杖|棍|长矛|戟/.test(name)) return "9:16";
  if (/钥匙|长盒|卷轴|算盘|长匣/.test(name)) return "16:9";
  return "1:1";
}

export const VISUAL_STANDARD_OPTIONS: VisualStandardOption[] = [
  {
    id: "live-action",
    label: "真人写实 · 通用资产卡",
    shortLabel: "真人写实",
    summary: "真实演员、皮肤与服装材质，强调同一角色和实拍制作感。",
    layout: "人物：上45%头像、下55%无头身体，中性灰；场景：16:9单图；道具：按外形选画幅的单图。",
    compatibleWithChineseCostume: true,
  },
  {
    id: "guofeng-3d",
    label: "国风 3D 动画",
    shortLabel: "国风 3D",
    summary: "国风审美、PBR 材质与皮肤 SSS，适合高品质三维漫剧资产。",
    layout: "人物：上45%头像、下55%无头身体，中性灰；场景：16:9单图；道具：按外形选画幅的单图。",
    compatibleWithChineseCostume: true,
  },
  {
    id: "handpainted-3d2d",
    label: "手绘 3 渲 2",
    shortLabel: "手绘 3 渲 2",
    summary: "非真人造型、单主光、分块明暗、手绘纹理与选择性描边。",
    layout: "人物：上45%头像、下55%无头身体，中性灰；场景：16:9单图；道具：按外形选画幅的单图。",
    compatibleWithChineseCostume: true,
  },
  {
    id: "western-dark-medieval",
    label: "西方真人 · 暗黑中世纪",
    shortLabel: "西方暗黑中世纪",
    summary: "冷峻、做旧、实拍质感的中世纪奇幻制作资产，不绑定真实单一朝代。",
    layout: "人物：上45%头像、下55%无头身体，中性灰；场景：16:9单图；道具：按外形选画幅的单图。",
    compatibleWithChineseCostume: false,
  },
  {
    id: "victorian-gothic",
    label: "西方真人 · 维多利亚",
    shortLabel: "维多利亚真人",
    summary: "1837—1901 年英国维多利亚时代暗黑奇幻，按早、中、晚期校验。",
    layout: "人物：上45%头像、下55%无头身体，中性灰；场景：16:9单图；道具：按外形选画幅的单图。",
    compatibleWithChineseCostume: false,
  },
];

export const COSTUME_ERA_OPTIONS: CostumeEraOption[] = [
  { id: "auto", label: "未指定朝代", detail: "unset" },
  { id: "xia", label: "夏", detail: "foundation" },
  { id: "shang", label: "商", detail: "foundation" },
  { id: "zhou", label: "周", detail: "foundation" },
  { id: "qin", label: "秦", detail: "foundation" },
  { id: "han", label: "汉", detail: "detailed" },
  { id: "three-kingdoms", label: "三国", detail: "foundation" },
  { id: "jin", label: "晋", detail: "foundation" },
  { id: "northern-southern", label: "南北朝", detail: "foundation" },
  { id: "sui", label: "隋", detail: "foundation" },
  { id: "tang", label: "唐", detail: "detailed" },
  { id: "five-dynasties", label: "五代十国", detail: "foundation" },
  { id: "song", label: "宋", detail: "detailed" },
  { id: "yuan", label: "元", detail: "foundation" },
  { id: "ming", label: "明", detail: "detailed" },
  { id: "qing", label: "清", detail: "foundation" },
];
