import type {AssetVisit,PhotoChoice} from "./videoAssetReturn";
import type {Review} from "../components/directorData";
import type {VideoProductionPlan} from "../types";

export type DirectorHold={
  target:AssetVisit; selected:number; audio:boolean; choice?:PhotoChoice;
};
export type DirectorVisit={
  review:Review;
  backend:"api"|"comfyui";
  paused:boolean;
  suspend:(current:Review,hold:DirectorHold)=>void;
  refresh:(current:Review)=>void;
};

// Keep only identifiers in the comparison, never a script, recording or director note.
export function directorStamp(review:Review,backend:DirectorVisit["backend"]){
  const versions=review.steps.map(step=>step.version);
  const voices=review.original?[]:review.tracks.filter(t=>t.key).map(t=>[t.id,t.key]);
  return {backend,revision:review.revision,versions,voices:JSON.stringify(voices)};
}
export function validateReview(current:Review|null|undefined):asserts current is Review{
  if(!current||!Number.isSafeInteger(current.revision)||current.revision<0||
    !Number.isSafeInteger(current.current)||current.current<0||current.current>5||
    !Array.isArray(current.steps)||current.steps.length!==5||!Array.isArray(current.tracks)||
    typeof current.original!=="boolean"||
    current.tracks.some(t=>!t||!t.id||typeof t.id!=="string"||(t.key!=null&&typeof t.key!=="string"))||
    current.steps.some((s,i)=>!s||typeof s.version!=="string"||!s.version||
      typeof s.note!=="string"||typeof s.viewed!=="string"||typeof s.ready!=="boolean"||
      s.done!==(i<current.current)||(s.done&&!s.ready))){
    throw Error("导演进度不完整。原选择已保留，请重新核对。");
  }
}

export function checkDirectorReturn(origin:ReturnType<typeof directorStamp>,now:Review,
  backend:DirectorVisit["backend"],plan:VideoProductionPlan,audio:boolean,interrupted:boolean){
  validateReview(now);
  if(now.current!==5||now.steps[3].viewed!==plan.assetLibraryUpdatedAt)
    throw Error("资产或导演确认进度已变化，请重新核对。");
  if(origin.backend!==backend)throw Error("视频通道已切换，请先核对原选择，再重新读取清单。");
  const stamp=directorStamp(now,backend);
  const changed=origin.revision!==stamp.revision||origin.versions.some((v,i)=>v!==stamp.versions[i]);
  const voiceChange=origin.voices!==stamp.voices;
  const keepAudio=audio&&!voiceChange&&backend==="api"&&!now.original&&now.tracks.some(t=>t.key);
  const notes:string[]=[];
  if(changed||interrupted)notes.push(interrupted?
    "导演步骤已重新确认，请核对原镜头范围与参考图。":"导演记录已更新，请核对当前版本。");
  if(audio&&!keepAudio)notes.push("已确认的配音发生变化，已取消附带录音。需要使用新录音时，请回到视频页重新勾选。");
  else if(keepAudio&&notes.length)notes.push("录音版本未变，保留「附带已确认的配音」选项。");
  else if(voiceChange)notes.push("配音版本已更新，本次仍不附带录音。");
  return {stamp,keepAudio,notes};
}
