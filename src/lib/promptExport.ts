import type {Screenplay, Storyboard} from "../types";
import type {Run} from "./directorCheckpoint";
import {episodeRange,titleOnly} from "./boardEpisodes";
import {timecode} from "./episodeAudit";
import {promptArchive,type PromptMember} from "./promptArchive";

export type ExportSource="saved"|"candidate";
export const sourceName={saved:"已保存版",candidate:"候选版"};
type Entry={index:number;start:number;end:number;prompt:string;director:string;edited:boolean};
export type ExportEpisode={
  number:number;title:string;groups:Entry[];expected:number;
  edited:boolean;model:string;ratio:string;focus?:number;
};
type Section={rows:ExportEpisode[];scope:number;unavailable:number;waiting:number};
export type PromptCatalog={project:string;saved:Section;candidate:Section};

function usable(board:Storyboard,total:number){
  return Number.isSafeInteger(total)&&board.groups.length>0&&board.groups.length<=total&&
    board.groups.every((g,i)=>g.index===i+1&&Number.isFinite(g.startSeconds)&&Number.isFinite(g.endSeconds)
      &&g.startSeconds>=0&&g.endSeconds>g.startSeconds&&typeof g.videoPrompt==="string"&&g.videoPrompt.trim().length>0);
}

// Project only the active group text and public labels. No raw replies, prior
// takes, director notes, batch direction or rule bodies enter the export tree.
export function promptCatalog(id:string,script:Screenplay,saved:Storyboard[],run:Run|null):PromptCatalog{
  const current=!!id&&script.projectId===id&&script.status==="approved"&&!!script.updatedAt;
  const scope=current?script.episodes.map(ep=>ep.episodeNumber):[];
  const numbers=new Set(scope);
  const pending=run?.plan.episodes.filter(n=>!run.adopted?.includes(n))??[];
  const canRead=current&&!!run&&!run.screenplayChanged&&!run.screenplayUnverified&&script.updatedAt===run.plan.screenplayUpdatedAt;
  function collect(boards:Storyboard[],source:ExportSource):Section{
    const candidates=source==="candidate";
    const requested=candidates?pending:scope;
    const expectedNumbers=new Set(requested);
    const rows:ExportEpisode[]=[];
    const seen=new Set<number>();
    const duplicates=new Set<number>();
    for(const b of boards){
      const n=b.episodeNumber;
      if(!Number.isSafeInteger(n)||n<1||!numbers.has(n)||!expectedNumbers.has(n))continue;
      if(seen.has(n)){duplicates.add(n);continue}
      seen.add(n);
      // Candidate payloads normally carry no project or script metadata of their own.
      if(candidates&&((b.projectId!=null&&b.projectId!==id)||
        (b.screenplayUpdatedAt!=null&&b.screenplayUpdatedAt!==script.updatedAt)))continue;
      if(!candidates&&(b.projectId!==id||b.screenplayUpdatedAt!==script.updatedAt||
        !b.model||b.model.startsWith("local-screenplay-compiler")))continue;
      const expected=candidates?run!.counts[n]:b.groups.length;
      if(!usable(b,expected))continue;
      const director=candidates?run!.skillName:b.directorSkill?.name??"";
      const edited=new Set(b.editedPromptIndices??[]);
      rows.push({number:n,title:titleOnly(n,b.episodeTitle),expected,
        model:candidates?run!.plan.targetModel:b.targetModel,ratio:candidates?run!.plan.aspectRatio:b.aspectRatio,
        edited:!!b.manuallyEdited||edited.size>0,focus:candidates?run!.retakeGroup:undefined,
        groups:b.groups.map(g=>({index:g.index,start:g.startSeconds,end:g.endSeconds,
          prompt:g.videoPrompt,director:g.takeSkill?.name??director,edited:edited.has(g.index)}))});
    }
    const valid=rows.filter(r=>!duplicates.has(r.number)).sort((a,b)=>a.number-b.number);
    const waiting=candidates&&canRead?pending.filter(n=>!seen.has(n)).reduce((sum,n)=>sum+run!.counts[n],0):0;
    return {rows:valid,scope:requested.length,unavailable:requested.length-valid.length,waiting};
  }
  return {project:id.slice(0,8).replace(/[^a-zA-Z0-9_-]/g,"_"),
    saved:collect(saved,"saved"),candidate:collect(canRead?run.boards??[]:[],"candidate")};
}

export function selectionSummary(rows:ExportEpisode[]){
  return {
    range:episodeRange(rows.map(r=>r.number)),
    groups:rows.reduce((n,r)=>n+r.groups.length,0),
    missing:rows.reduce((n,r)=>n+r.expected-r.groups.length,0),
    edited:rows.filter(r=>r.edited).length,
  };
}

const padded=(n:number)=>String(n).padStart(3,"0");
const label=(s:string)=>s.replace(/[\r\n\t]+/g," ").trim();

export function makePromptExport(catalog:PromptCatalog,source:ExportSource,selected:readonly number[],zip:boolean){
  const ids=new Set(selected);
  const rows=catalog[source].rows.filter(r=>ids.has(r.number));
  if(!rows.length||ids.size!==selected.length||rows.length!==selected.length)
    throw Error("导出范围已变化，请重新选择集数。");
  const {range,groups,missing}=selectionSummary(rows);
  const tag=sourceName[source]+(missing?"-部分完成":"");
  const episodes=range.replace(/\s/g,"");
  const filename="明琰-"+catalog.project+"-"+tag+"-"+(episodes.length<=40?episodes:rows.length+"集")+"-"+groups+"组";
  const lines=["明琰 · 分镜头提示词 · #"+catalog.project+" · "+sourceName[source],
    range+" · 共 "+rows.length+" 集 · "+groups+" 组"+(missing?" · 所选集仍缺 "+missing+" 组":"")];
  if(source==="candidate")lines.push("尚未采用，仅含本次所选集已保存的当前拍法。");
  const files:PromptMember[]=[];
  for(const row of rows){
    const ep="E"+padded(row.number);
    lines.push("","第 "+row.number+" 集"+(row.title?" · "+label(row.title):""),
      [row.groups.length+"/"+row.expected+" 组",row.model&&label(row.model),row.ratio,
       row.edited?"含手改":"",row.focus?"单组重拍 · 第 "+row.focus+" 组":""
      ].filter(Boolean).join(" · "));
    for(const g of row.groups){
      const path=ep+"/"+ep+"-G"+padded(g.index)+".txt";
      const stamp=[timecode(g.start)+"–"+timecode(g.end),g.director&&label(g.director),
        g.edited?"提示词手改":""].filter(Boolean).join(" · ");
      lines.push("","第 "+g.index+" 组 · "+stamp);
      if(zip){
        lines.push(path);
        files.push({name:path,text:g.prompt});
      }else lines.push(g.prompt);
    }
  }
  const text="\uFEFF"+lines.join("\n");
  return {name:filename+(zip?".zip":".txt"),blob:zip?
    promptArchive([{name:"清单.txt",text},...files]):new Blob([text],{type:"text/plain;charset=utf-8"})};
}
