import type {EpisodeFocus, VideoProductionPlan} from "../types";

// Only project the user's view. Keep the original batch and saved IDs so
// confirmation, hold checks and stale-plan warnings can see what is outside.
export function episodePlan(plan:VideoProductionPlan,focus?:EpisodeFocus):VideoProductionPlan {
  if(!focus)return plan;
  const n=focus.episodeNumber;
  const items=plan.items.filter(i=>i.episodeNumber===n);
  if(!items.length || plan.projectId!==focus.projectId || plan.episodeVersions?.[n]!==focus.contentVersion
      || plan.legacyEpisodeNumbers?.includes(n)){
    throw Error("第 "+n+" 集的分镜版本已变化。请返回分镜工作台核对并重新打开本集。");
  }
  const ids=new Set(items.map(i=>i.id));
  const continuation=plan.continuation;
  return {...plan,episodeFocus:focus,items,legacyEpisodeNumbers:[],
    continuation:continuation?.episodeNumber===n && continuation.remainingItemIds.every(id=>ids.has(id)) ? continuation : null,
    assetIssues:Object.fromEntries(Object.entries(plan.assetIssues??{}).filter(([id])=>ids.has(id))),
    referenceImageIds:Object.fromEntries(Object.entries(plan.referenceImageIds).filter(([id])=>ids.has(id)))};
}

export function initialSelection(plan:VideoProductionPlan){
  if(plan.confirmedAt&&!plan.current)return [];
  const legacy=new Set(plan.legacyEpisodeNumbers);
  const eligible=new Set(plan.items.filter(item=>!legacy.has(item.episodeNumber)).map(i=>i.id));
  if(plan.episodeFocus) {
    const saved=plan.current ? plan.selectedItemIds.filter(id=>eligible.has(id)) : [];
    return saved.length ? saved : Array.from(eligible);
  }
  return plan.current && plan.selectedItemIds.length ? plan.selectedItemIds :
    plan.batchItemIds.filter(id=>eligible.has(id));
}
