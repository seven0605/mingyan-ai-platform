import type {nextEpisode,Run} from "./directorCheckpoint";
import type {ScreenplayEpisode} from "../types";

export type EpisodeSlot=NonNullable<ReturnType<typeof nextEpisode>>;
type Cue={index:number;scene:number;start:number;end:number;voices:number};
export type GroupGuide={episode:number;groups:Cue[]};
export type GroupLimit={
  episode:number; first:number; last:number; requests:number; until:number;
};

// The cursor is a prefix of the whole batch. A stop point is relative to
// the pending episode only, even when other episodes have been adopted.
export function limitFor(slot:EpisodeSlot,input:string):GroupLimit|undefined{
  const last=Number(input);
  if(!/^[1-9][0-9]*$/.test(input)||!Number.isSafeInteger(last)||last<slot.first||last>slot.count)return;
  const requests=last-slot.first+1;
  const until=slot.end-slot.left+requests;
  if(requests>slot.left||!Number.isSafeInteger(until)||until>slot.end)return;
  return {episode:slot.n,first:slot.first,last,requests,until};
}

export function verifiedStop(bound:GroupLimit,slot:EpisodeSlot,done:number){
  const current=limitFor(slot,String(bound.last));
  if(!current||bound.episode!==slot.n||bound.first!==slot.first||bound.until!==current.until
    ||bound.requests!==current.requests||done+bound.requests!==current.until){
    throw Error("起始组或停止点已变化，请重新核对进度。");
  }
  return current.until;
}

export function describeLimit(limit:GroupLimit){
  return "第 "+limit.episode+" 集第 "+limit.first+(limit.first===limit.last?"":" 至 "+limit.last)+" 组";
}

// Guidance never authorizes a request. Ignore stale, partial or mismatched
// cues without disabling review of an existing checkpoint.
export function sourceCues(slot:EpisodeSlot,guide?:GroupGuide,ep?:ScreenplayEpisode){
  if(!ep||ep.episodeNumber!==slot.n||guide?.episode!==slot.n||!Array.isArray(guide.groups)
    ||guide.groups.length!==slot.count||!Array.isArray(ep.scenes))return;
  const cues=[];
  let index=0,elapsed=0;
  for(const scene of ep.scenes){
    const until=elapsed+scene.estimatedSeconds;
    while(elapsed<until){
      const cue=guide.groups[index++];
      if(!cue||cue.index!==index||cue.start!==elapsed||cue.scene!==scene.index||
        !Number.isSafeInteger(cue.end)||cue.end<=elapsed||cue.end>until||cue.end-elapsed>15||
        !Number.isSafeInteger(cue.voices)||cue.voices<0)return;
      if(index>=slot.first)cues.push({...cue,heading:scene.heading});
      elapsed=cue.end;
    }
  }
  if(index===slot.count&&elapsed===ep.estimatedSeconds&&cues.length===slot.left)return cues;
}

export function requestCost(unit:string,count:number){
  const price=Number(unit)*count;
  if(!Number.isFinite(price)||price<=0)return "单价未知，费用以实际计费为准";
  return (price<0.01?"不足 ¥0.01":"约 ¥"+price.toFixed(2))+"（按填写单价）";
}

// All recovery limits can spend quota on the same pending group. A new
// response can replace a stored reply even if it fails validation again.
export function retryNotice(batch:Run){
  if(!batch.error)return "";
  return (batch.review||batch.repairText?"可先免费核对暂存回复。重新请求可能替换这份回复。":"")+
    "请先核对用量，重试可能重复计费。";
}

export function uncertainCharge(run:Run){
  return /回执|中断|超时|HTTP \d{3}|核对用量|网络/.test(run.error);
}
