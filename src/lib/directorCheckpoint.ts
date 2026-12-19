import {samePayload} from "./takeReceipt";
import type { GroupGuide } from "./directorLimit";
import type { Storyboard } from "../types";
import type { TakeData } from "../components/DirectorTakes";
import type { BatchEpisode } from "./boardEpisodes";
import { request } from "./api";

type Layout={
  guide?:GroupGuide; total:number; counts:Record<number,number>; skillName:string;
  plan:{directorBrief?:string; episodes:number[]; targetModel:string; aspectRatio:string; versions:Record<number,string>;
    skillId:string; skillVersion:string; screenplayUpdatedAt:string; expectedBoardVersions?:Record<number,string>};
};
export type Quote=Layout & {quote:string};
export type Review={videoPrompt:string; sounds:string[]; lines:string[]};
export type Run=Layout & TakeData & {
  retakeGroup?:number; screenplayChanged?:boolean; screenplayUnverified?:boolean; missingSkill?:boolean; adopted?:number[]; repairText?:string; review?:Review;
  id:string; revision:number; done:number; running:boolean; error:string; boards?:Storyboard[];
};

export function nextEpisode(batch:Layout, done:number){
  let start=0;
  for(const n of batch.plan.episodes){
    const count=batch.counts[n];
    const end=start+count;
    if(done<end)return {n,count,first:done-start+1,left:end-done,end};
    start=end;
  }
}

// Lightweight POST receipts omit the previews. Count the acknowledged groups
// without assuming their text is available until the final read succeeds.
export function batchProgress(run:Run):BatchEpisode[]{
  const result:BatchEpisode[]=[];
  let left=run.done;
  for(const number of run.plan.episodes){
    const total=run.counts[number];
    const saved=Math.min(total,left);
    if(!run.adopted?.includes(number))result.push({number,total,saved,preview:!!saved&&!!run.boards});
    left-=saved;
  }
  return result;
}

function valid(condition:unknown):asserts condition{
  if(!condition)throw Error("进度与本批次不符，已停止请求。");
}
const positive=(x:number)=>Number.isSafeInteger(x)&&x>0;
const same=(a:number[]=[],b:number[]=[])=>a.length===b.length&&a.every((n,i)=>n===b[i]);

function layout(state:Layout){
  const numbers=state.plan?.episodes;
  const brief=state.plan?.directorBrief;
  valid(brief===undefined||typeof brief==="string"&&brief.length>0&&Array.from(brief).length<=600&&brief===brief.trim());
  valid(Array.isArray(numbers)&&numbers.length&&new Set(numbers).size===numbers.length
    && numbers.every(n=>positive(n)&&positive(state.counts?.[n]))
    && positive(state.total)&&state.total===numbers.reduce((sum,n)=>sum+state.counts[n],0)
    && typeof state.skillName==="string"&&state.skillName.trim());
}

export function checkQuote(quote:Quote,expected:Layout["plan"]){
  layout(quote);
  const plan=quote.plan;
  valid(typeof quote.quote==="string"&&quote.quote&&same(plan.episodes,expected.episodes)
    && sameSettings(plan,expected) && expected.episodes.every(n=>plan.versions[n]===expected.versions[n]
      && plan.expectedBoardVersions?.[n]===expected.expectedBoardVersions?.[n]));
  return quote;
}

function sameSettings(a:Layout["plan"],b:Layout["plan"]){
  return a.directorBrief===b.directorBrief && a.targetModel===b.targetModel && a.aspectRatio===b.aspectRatio
    && a.skillId===b.skillId && a.skillVersion===b.skillVersion && a.screenplayUpdatedAt===b.screenplayUpdatedAt;
}
function sameLayout(state:Run,previous:Layout){
  return state.retakeGroup===("retakeGroup" in previous?previous.retakeGroup:undefined)
    && state.total===previous.total && state.skillName===previous.skillName
    && sameSettings(state.plan,previous.plan) && same(state.plan.episodes,previous.plan.episodes)
    && state.plan.episodes.every(n=>state.counts[n]===previous.counts[n]
      && state.plan.versions[n]===previous.plan.versions[n]
      && state.plan.expectedBoardVersions?.[n]===previous.plan.expectedBoardVersions?.[n]);
}

function validate(state:Run,detail:boolean){
  layout(state);
  valid(typeof state.id==="string"&&state.id&&positive(state.revision)
    && typeof state.running==="boolean"&&typeof state.error==="string"
    && Number.isSafeInteger(state.done)&&state.done>=0&&state.done<=state.total
    && !!state.plan.versions && Object.keys(state.plan.versions).length===state.plan.episodes.length
    && state.plan.episodes.every(n=>typeof state.plan.versions[n]==="string"));
  valid(state.screenplayChanged===undefined||typeof state.screenplayChanged==="boolean");
  valid(state.screenplayUnverified===undefined||typeof state.screenplayUnverified==="boolean");
  if(state.retakeGroup!==undefined){
    const [n]=state.plan.episodes;
    valid(positive(state.retakeGroup)&&state.plan.episodes.length===1&&state.done===state.total
      &&state.retakeGroup<=state.total&&!!state.plan.expectedBoardVersions?.[n]);
  }
  const accepted=state.adopted??[];
  valid(Array.isArray(accepted)&&accepted.length<state.plan.episodes.length&&new Set(accepted).size===accepted.length);
  let end=0;
  const complete:number[]=[];
  for(const n of state.plan.episodes){
    end+=state.counts[n];
    if(end<=state.done)complete.push(n);
  }
  valid(accepted.every(n=>complete.includes(n)));
  if(!detail)return;
  const expected=batchProgress(state).filter(e=>e.saved);
  valid(Array.isArray(state.boards)&&expected.length===state.boards.length);
  const boards=new Map(state.boards.map(b=>[b.episodeNumber,b]));
  for(const e of expected){
    const b=boards.get(e.number);
    valid(b&&Array.isArray(b.groups)&&b.groups.length===e.saved
      && b.groups.every((g,i)=>g.index===i+1&&typeof g.videoPrompt==="string"&&Array.isArray(g.segments)));
  }
  if(state.retakeGroup){
    const board=state.boards[0],index=state.retakeGroup,key=board.episodeNumber+"/"+index;
    const take=state.takes?.[key];
    valid(Object.keys(state.takes??{}).every(k=>k===key)&&Object.keys(state.takeFailures??{}).every(k=>k===key));
    if(take)valid(positive(take.active)&&Array.isArray(take.versions)&&take.versions.length>=2&&
      take.versions.every(v=>v.group.index===index&&Array.isArray(v.group.segments))&&
      samePayload(take.versions[take.active-1]?.group,board.groups[index-1]));
  }
  if(state.review)valid(typeof state.review.videoPrompt==="string"&&Array.isArray(state.review.lines)
    && Array.isArray(state.review.sounds));
  if(state.repairText)valid(typeof state.repairText==="string");
}

export function checkPublished(boards:Storyboard[],projectId:string,required:number[]=[]){
  valid(Array.isArray(boards)&&boards.every(b=>b.projectId===projectId&&positive(b.episodeNumber)
    && typeof b.contentVersion==="string"&&b.contentVersion&&Array.isArray(b.groups)&&b.groups.length));
  const numbers=new Set(boards.map(b=>b.episodeNumber));
  valid(numbers.size===boards.length&&required.every(n=>numbers.has(n)));
  return boards;
}

export function checkReopened(state:Run,source:Storyboard,index:number){
  validate(state,true);
  const plan=state.plan,n=source.episodeNumber;
  valid(!plan.directorBrief&&state.retakeGroup===index&&!state.running&&!state.error&&!state.takes&&!state.takeFailures
    &&plan.episodes[0]===n&&plan.expectedBoardVersions?.[n]===source.contentVersion
    &&plan.screenplayUpdatedAt===source.screenplayUpdatedAt&&plan.versions[n]===source.updatedAt
    &&plan.skillId===source.directorSkill?.id&&plan.skillVersion===source.directorSkill.version
    &&plan.targetModel===source.targetModel&&plan.aspectRatio===source.aspectRatio
    &&samePayload(state.boards?.[0]?.groups,source.groups));
  return state;
}

export function checkApplied(result:Storyboard[],projectId:string,state:Run){
  const n=state.plan.episodes[0];
  const saved=checkPublished(result,projectId,[n]).find(b=>b.episodeNumber===n)!;
  valid(saved.contentVersion!==state.plan.expectedBoardVersions?.[n]
    &&samePayload(saved.groups,state.boards?.[0].groups)
    &&samePayload(saved.editedPromptIndices??[],state.boards?.[0].editedPromptIndices??[]));
  return result;
}

export function checkStart(state:Run,quote:Quote){
  validate(state,false);
  valid(sameLayout(state,quote)&&state.done===0&&!state.error&&!state.running);
  return state;
}

export function checkAdvance(state:Run,previous:Run,take=false){
  validate(state,take);
  valid(sameLayout(state,previous)&&state.id===previous.id&&state.revision>previous.revision
    && !state.running&&same(state.adopted,previous.adopted)
    && state.done===previous.done+(take||state.error?0:1));
  return state;
}

export async function readRun(base:string,last?:Run|null){
  const state=await request<Run|null>(base,{cache:"no-store",signal:AbortSignal.timeout(20000)});
  if(state===null)return null;
  validate(state,true);
  if(last?.id===state.id){
    valid(sameLayout(state,last)&&state.revision>=last.revision&&state.done>=last.done
      && last.adopted?.every(n=>state.adopted?.includes(n))!==false);
    if(state.revision===last.revision)valid(state.done===last.done&&same(state.adopted,last.adopted)
      && !(state.running&&!last.running));
  }
  return state;
}
