import { BookOpen, ScrollText, Clapperboard, Images, AudioLines, Film } from "lucide-react";
import { request } from "../lib/api";

export const stages = [
  { title:"解析原文", Icon:BookOpen, hint:"导入或粘贴小说、剧本，保存后在本机核对章节、人物和场景线索。" },
  { title:"编剧改编", Icon:ScrollText, hint:"设定集数和节奏，审阅人物动机、冲突和台词，保存并确认剧本。" },
  { title:"导演分镜", Icon:Clapperboard, hint:"选用或导入导演 Skill，从已确认剧本批量生成分镜头提示词，预览后采用。" },
  { title:"资产图", Icon:Images, hint:"调整角色、场景和道具，为每项选择主参考图。" },
  { title:"音频制作", Icon:AudioLines, hint:"逐句试听对白和旁白，导入录音，或保留视频原声。" },
  { title:"视频工作台", Icon:Film, hint:"核对分镜、参考素材和生成范围，手动提交选中的片段。" },
];

export interface Track {
  id:string; episode:number; scene:number; speaker:string; text:string; original:string;
  key?:string; canRestore?:boolean; voice:string; rate:number; mode:"render"|"upload"|"skip"|"pending";
}
type ImageState = "none" | "ok" | "missing" | "changed";
export interface ImageCheck {
  assetId:string;
  primary:ImageState;
  master:ImageState;
  masterId?:string;
  missingHistory?:string[];
  activeMasterMissing?:boolean;
}
export interface Review {
  revision:number; current:number; original:boolean; localVoice:boolean; tracks:Track[];
  steps:{version:string; viewed:string; done:boolean; ready:boolean; reason:string; imageWarning?:string; imageChecks?:ImageCheck[]; note:string}[];
}
export type Change = {
  action:"confirm"|"note"|"render"|"upload"|"skip"|"original"|"custom"|"draft"|"restore";
  line?:string; text?:string; voice?:string; rate?:number; audio?:string;
};
export const directory = (id:string) => "/api/projects/"+encodeURIComponent(id)+"/director";
export const readReview = (id:string, inspectImages=false) => request<Review>(directory(id)+(inspectImages?"?inspectImages=true":""));
export const saveReview = (id:string, state:Review, step:number, note:string, edit:Change) =>
  request<Review>(directory(id), {method:"POST",body:JSON.stringify({
    ...edit, step, note, revision:state.revision, version:state.steps[step].version
  })});
