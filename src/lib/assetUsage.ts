import type {AssetKind, VideoAssetIssue, VideoPlanAssetReference} from "../types";
import {chosenImageId, type ImageIds, type VideoGroup, type VideoInspectionResult} from "./videoInspection";

export const kindName = {character:"角色",scene:"场景",prop:"道具"} as const;
const advice:Record<VideoAssetIssue["code"],string> = {
  unconfirmed:"在资产工作台核对形象和主图后确认资产。",
  noImage:"在资产工作台为该资产添加主参考图。",
  missingFile:"检查本机原图文件，或在资产工作台改用可用主图。",
  missingMaster:"检查身份母版文件和该版本的母版绑定。",
  noState:"在批次资产中补齐已登记的状态图，核对对应章节。",
  invalidState:"在批次资产中重新选择本项目内的有效版本。",
};

type Version = VideoPlanAssetReference["availableImages"][number];
type Usage = {
  group:VideoGroup;
  image?:Version;
  label:string;
  messages:string[];
  tips:string[];
  changed?:string;
  previousGroupId?:string;
};
export type AssetUsage = {
  assetId:string;
  kind:AssetKind;
  name:string;
  title:string;
  rows:Usage[];
  pending:number;
  selected:number;
  changes:number;
};
export type UsageScope="all"|"selected"|"pending"|"changes";

function makeUsage(group:VideoGroup,id:string,ref:VideoPlanAssetReference|undefined,choices:ImageIds):Usage{
  const issues=group.issues.filter(i=>i.assetId===id);
  const messages=issues.map(i=>i.message);
  const tips=[...new Set(issues.map(i=>i.detail?advice[i.detail.code]:"点组号定位到该镜头，核对可选状态图。"))];
  if(!ref)return {group,messages,tips,label:"尚未绑定"};
  const chosen=chosenImageId(ref,choices[group.item.id]);
  const image=ref.availableImages.find(option=>option.id===chosen);
  const label=!chosen?"待选状态图":!image?"版本不可用":image.label;
  const missing=issues.some(i=>!i.detail || i.detail.code==="missingFile" || i.detail.code==="missingMaster");
  return {group,messages,tips,label,image:missing?undefined:image};
}

export function assetUsage(report:VideoInspectionResult,choices:ImageIds){
  const assets=new Map<string,AssetUsage>();
  const names=new Map<string,number>();
  for(const group of report.groups.values()){
    const refs=new Map(group.item.assetReferences.map(ref=>[ref.assetId,ref]));
    const bound=new Map<string,Pick<VideoPlanAssetReference,"assetId"|"kind"|"name">>(refs);
    for(const issue of group.issues)if(issue.detail)bound.set(issue.detail.assetId,issue.detail);
    for(const {assetId,kind,name} of bound.values()){
      let asset=assets.get(assetId);
      if(!asset){
        asset={assetId,kind,name,title:name,rows:[],pending:0,selected:0,changes:0};
        assets.set(assetId,asset);
        names.set(name,(names.get(name)??0)+1);
      }
      const row=makeUsage(group,assetId,refs.get(assetId),choices);
      const prev=asset.rows.at(-1);
      const prior=prev?.group.item;
      // Same scene, actual appearances, same asset. Changes are a continuity
      // cue only. No inference across a missing photo or a scene boundary.
      if(prev?.image && row.image && !prev.messages.length && !row.messages.length &&
        prior?.episodeNumber===group.item.episodeNumber && prior.sceneIndex===group.item.sceneIndex &&
        (prev.image.id!==row.image.id || prev.image.identityMasterId!==row.image.identityMasterId)){
        const master=prev.image.identityMasterId!==row.image.identityMasterId;
        row.previousGroupId=prior.id;
        row.changed="同场第 "+prior.groupIndex+" 组用 "+prev.label+(master?"，身份母版有变化":"");
        asset.changes++;
      }
      asset.rows.push(row);
      if(group.selected)asset.selected++;
      if(row.messages.length)asset.pending++;
    }
  }
  for(const asset of assets.values()){
    if((names.get(asset.name)??0)>1){
      const suffix=asset.assetId.slice(-8);
      const similar=[...assets.values()].some(other=>other!==asset&&other.name===asset.name&&other.assetId.slice(-8)===suffix);
      asset.title=asset.name+" · "+(similar?asset.assetId:suffix);
    }
  }
  return [...assets.values()].sort((a,b)=>b.pending-a.pending || b.changes-a.changes || b.rows.length-a.rows.length);
}

export function usageRows(asset:AssetUsage,scope:UsageScope){
  return asset.rows.filter(row=>scope==="all" || (scope==="selected" ? row.group.selected :
    scope==="pending" ? !!row.messages.length : !!row.changed));
}

export function usageText(assets:AssetUsage[],scope:UsageScope){
  const label={all:"全部镜头",selected:"已选镜头",pending:"资产待处理",changes:"同场换图"}[scope];
  const lines=["镜头参考图核对单 · "+label+" · "+assets.length+" 项资产","当前页面选择，未核对提交后的实际视频。"];
  for(const asset of assets){
    lines.push("",kindName[asset.kind]+" · "+asset.title);
    for(const row of usageRows(asset,scope)){
      const {item,selected}=row.group;
      lines.push(["第 "+item.episodeNumber+" 集第 "+item.sceneIndex+" 场第 "+item.groupIndex+" 组",
        selected?"已选":"未选",row.label,row.changed,...row.messages].filter(Boolean).join(" · "));
    }
  }
  return lines.join("\n");
}
