import type {VideoAssetIssue,VideoProductionPlan,VideoProductionPlanItem,VideoPlanAssetReference} from "../types";

export type ImageIds = VideoProductionPlan["referenceImageIds"];
export type VideoIssue = {message:string; assetId?:string; detail?:VideoAssetIssue};
export type VideoGroup = {item:VideoProductionPlanItem; issues:VideoIssue[]; selected:boolean};

export function chosenImageId(ref:VideoPlanAssetReference, choices:ImageIds[string]|undefined) {
  return choices?.[ref.assetId] ?? (ref.requiresStateSelection ? "" : ref.imageId);
}

export function inspectVideo(plan:VideoProductionPlan|null, selected:Set<string>, choices:ImageIds) {
  const groups = new Map<string,VideoGroup>();
  const pending:VideoGroup[] = [];
  const episodes = new Map<number,{count:number;selected:number;seconds:number;pending:number}>();
  for (const item of plan?.items ?? []) {
    // The legacy reasons list deliberately coalesces duplicate messages.
    // Restore separate issue rows from explicit IDs, never from a name match.
    const details = plan?.assetIssues?.[item.id] ?? [];
    const issues:VideoIssue[] = [];
    for (const message of new Set(item.blockingReasons)) {
      const matching=details.filter(d=>d.message===message);
      if(!matching.length)issues.push({message});
      for(const detail of matching){
        if(!issues.some(i=>i.assetId===detail.assetId&&i.message===message))
          issues.push({message,assetId:detail.assetId,detail});
      }
    }
    if (!item.ready && issues.length===0) issues.push({message:"请核对该组分镜和资产"});
    for (const ref of item.assetReferences) {
      const id = chosenImageId(ref,choices[item.id]);
      const missing = plan?.unavailableImages?.[ref.assetId]?.[id];
      const message = !id ? "需要选择状态图" :
        missing || (ref.availableImages.length && !ref.availableImages.some(image=>image.id===id)
          ? "所选版本已失效" : "");
      if (!message) continue;
      if (missing && ref.imageId===id && details.some(d=>d.assetId===ref.assetId &&
          (d.code==="missingFile" || d.code==="missingMaster"))) continue;
      issues.push({message:ref.name+" · "+message,assetId:ref.assetId});
    }
    const group = {item,issues,selected:selected.has(item.id)};
    groups.set(item.id,group);
    if (issues.length) pending.push(group);
    const episode = episodes.get(item.episodeNumber) ?? {count:0,selected:0,seconds:0,pending:0};
    episode.count++;
    if (group.selected) episode.selected++;
    if (issues.length) episode.pending++;
    episode.seconds+=item.durationSeconds;
    episodes.set(item.episodeNumber,episode);
  }
  return {groups,episodes,pending,selectedPending:pending.filter(g=>g.selected)};
}
export type VideoInspectionResult = ReturnType<typeof inspectVideo>;

export function issueIndex(groups:VideoGroup[]) {
  const index = new Map<string,{issue:VideoIssue; groups:VideoGroup[]}>();
  for (const group of groups) {
    for (const issue of group.issues) {
      const key = JSON.stringify([issue.assetId,issue.message]);
      const entry = index.get(key) ?? {issue,groups:[]};
      entry.groups.push(group);
      index.set(key,entry);
    }
  }
  return [...index.values()].sort((a,b)=>b.groups.length-a.groups.length);
}
