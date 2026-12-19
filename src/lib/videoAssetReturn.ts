import type {AssetKind,VideoProductionPlan,VideoProductionPlanItem,VideoPlanAssetReference} from "../types";
import {chosenImageId, type ImageIds} from "./videoInspection";

export type AssetVisit={
  selected:boolean;
  projectId:string; episodeNumber:number; groupIndex:number; itemId:string;
  contentVersion:string; libraryVersion:string;
  assetId:string; kind:AssetKind; name:string; imageId?:string;
};
export type AssetChange={itemId:string; group:string; details:string[]};
export type AssetReview={changes:AssetChange[]; notes:string[]; choices:ImageIds; removed:number};

export function assetTarget(plan:VideoProductionPlan,item:VideoProductionPlanItem,assetId:string,choices:ImageIds,selected:boolean):AssetVisit|null{
  const ref=item.assetReferences.find(r=>r.assetId===assetId);
  const asset=ref??plan.assetIssues?.[item.id]?.find(i=>i.assetId===assetId);
  const contentVersion=plan.episodeVersions?.[item.episodeNumber];
  if(!asset||!contentVersion||!plan.assetLibraryUpdatedAt)return null;
  return {
    selected,projectId:plan.projectId,episodeNumber:item.episodeNumber,groupIndex:item.groupIndex,itemId:item.id,
    contentVersion,libraryVersion:plan.assetLibraryUpdatedAt,
    assetId,kind:asset.kind,name:asset.name,imageId:ref?chosenImageId(ref,choices[item.id]):undefined,
  };
}

function photo(plan:VideoProductionPlan,ref:VideoPlanAssetReference,choices?:ImageIds[string]){
  const id=chosenImageId(ref,choices);
  const option=ref.availableImages.find(i=>i.id===id);
  const label=!id?"待选状态图":option?.label??"版本已失效";
  const missing=plan.unavailableImages?.[ref.assetId]?.[id];
  const master=option?.identityMasterId??"";
  return {id,master,label:label+(missing?"（"+missing+"）":"")};
}

function position(item:VideoProductionPlanItem){
  return "第 "+item.episodeNumber+" 集第 "+item.groupIndex+" 组";
}

export function selectionSummary(plan:VideoProductionPlan,selected:string[],choices:ImageIds){
  const ids=new Set(selected);
  return plan.items.filter(item=>ids.has(item.id)||Object.hasOwn(choices,item.id)).map(item=>{
    const labels=item.assetReferences.map(ref=>ref.name+" · "+photo(plan,ref,choices[item.id]).label);
    return position(item)+(ids.has(item.id)?"（已选）":"（未选）")+"　"+labels.join("，");
  });
}

// The editor is a detour inside the video workspace. Never transplant an
// eN-gM selection onto a changed shot, a new project or a newer saved list.
export function reviewAssetReturn(before:VideoProductionPlan,after:VideoProductionPlan,choices:ImageIds):AssetReview{
  if(after.projectId!==before.projectId)throw Error("项目不一致，未载入其他作品。");
  if(before.confirmedAt!==after.confirmedAt || JSON.stringify(before.selectedItemIds)!==JSON.stringify(after.selectedItemIds)
    || JSON.stringify(before.referenceImageIds)!==JSON.stringify(after.referenceImageIds))
    throw Error("另一窗口已更新生产清单，已保留原选择供核对。");
  if(before.items.length!==after.items.length)throw Error("分镜组数量已变化，请重新打开生产清单。");
  const notes:string[]=[];
  const changes:AssetChange[]=[];
  const retained:ImageIds={};
  let removed=0;
  if(before.assetLibraryUpdatedAt!==after.assetLibraryUpdatedAt)notes.push("项目共用资产已更新。");
  if(before.current&&!after.current)notes.push("原生产清单已过期。返回后需重新核对，保存时才会替换。");
  if(JSON.stringify(before.batchItemIds)!==JSON.stringify(after.batchItemIds))notes.push("本批范围已变化，将保留原勾选。");
  if(before.storyboardUpdatedAt!==after.storyboardUpdatedAt)notes.push("项目分镜更新时间已变化，已逐集核对当前范围。");
  for(const [i,item] of before.items.entries()){
    const next=after.items[i];
    const n=item.episodeNumber;
    if(!before.episodeVersions?.[n] || before.episodeVersions[n]!==after.episodeVersions?.[n] ||
      item.id!==next.id || n!==next.episodeNumber || item.groupIndex!==next.groupIndex ||
      item.sceneIndex!==next.sceneIndex || item.prompt!==next.prompt || item.durationSeconds!==next.durationSeconds ||
      item.aspectRatio!==next.aspectRatio || item.targetModel!==next.targetModel ||
      !!before.legacyEpisodeNumbers?.includes(n)!==!!after.legacyEpisodeNumbers?.includes(n))
      throw Error(position(item)+"的分镜或视频设置已变化，无法直接沿用原镜头选择。");
    const details:string[]=[];
    const oldRefs=new Map(item.assetReferences.map(ref=>[ref.assetId,ref]));
    const newRefs=new Map(next.assetReferences.map(ref=>[ref.assetId,ref]));
    const previous=choices[item.id]??{};
    if(choices[item.id]){
      const kept=Object.entries(previous).filter(([id])=>newRefs.has(id)&&oldRefs.has(id));
      removed+=Object.keys(previous).length-kept.length;
      if(kept.length)retained[item.id]=Object.fromEntries(kept);
    }
    for(const [id,ref] of oldRefs){
      const current=newRefs.get(id);
      const old=photo(before,ref,previous);
      if(!current){
        details.push(ref.name+" · "+old.label+" 已解除绑定"+(Object.hasOwn(previous,id)?"，不再保留该项选图":""));
        continue;
      }
      if(ref.kind!==current.kind||ref.name!==current.name)throw Error(position(item)+"的资产身份已变化，请核对新清单。");
      const now=photo(after,current,retained[item.id]);
      const changes=[];
      if(old.id!==now.id||old.label!==now.label)changes.push(old.label+" → "+now.label);
      if(old.master!==now.master)changes.push("绑定的身份母版已变化");
      if(ref.imageId!==current.imageId&&old.id===now.id)changes.push(old.id?"默认图有变化，保留原选图":"默认图有变化，仍需选择状态图");
      if(ref.availableImages.map(v=>v.id).join(",")!==current.availableImages.map(v=>v.id).join(","))
        changes.push("可选图版本已变化");
      if(changes.length)details.push(ref.name+" · "+changes.join("，"));
    }
    for(const [id,ref] of newRefs)if(!oldRefs.has(id))details.push("新增 "+ref.name+" · "+photo(after,ref).label);
    if(!details.length&&JSON.stringify([...oldRefs.keys()])!==JSON.stringify([...newRefs.keys()]))details.push("参考图顺序发生变化");
    if(JSON.stringify(item.blockingReasons)!==JSON.stringify(next.blockingReasons))
      details.push(next.blockingReasons.length?"待核对 · "+next.blockingReasons.join("，"):"原有阻塞项已解除");
    if(details.length)changes.push({itemId:item.id,group:position(item),details});
  }
  return {changes,notes,choices:retained,removed};
}

export type PhotoChoice={imageId:string;label:string;libraryVersion:string};

export function chooseForShot(target:AssetVisit,choice:PhotoChoice,plan:VideoProductionPlan,choices:ImageIds):ImageIds{
  if(plan.projectId!==target.projectId || plan.assetLibraryUpdatedAt!==choice.libraryVersion ||
    plan.episodeVersions?.[target.episodeNumber]!==target.contentVersion)
    throw Error("选图时资料已变化，本次选图尚未应用。请重新核对再选择。");
  const group=plan.items.find(i=>i.id===target.itemId&&i.episodeNumber===target.episodeNumber&&i.groupIndex===target.groupIndex);
  const refs=group?.assetReferences.filter(ref=>ref.assetId===target.assetId)??[];
  const ref=refs[0];
  if(refs.length!==1||ref.name!==target.name||ref.kind!==target.kind||
    ref.availableImages.filter(i=>i.id===choice.imageId).length!==1)
    throw Error("镜头不再绑定这个资产或版本，本次选图尚未应用。");
  const problem=plan.unavailableImages?.[target.assetId]?.[choice.imageId];
  if(problem)throw Error(problem+"，请核对其他可用版本。");
  return {...choices,[target.itemId]:{...choices[target.itemId],[target.assetId]:choice.imageId}};
}
