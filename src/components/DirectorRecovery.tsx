import type {Screenplay} from "../types";
import type {Run} from "../lib/directorCheckpoint";
import {sourceCues,uncertainCharge,type EpisodeSlot} from "../lib/directorLimit";
import {timecode} from "../lib/episodeAudit";

type Props={run:Run;slot?:EpisodeSlot;script?:Screenplay;canResume:boolean};

export function DirectorRecovery({run,slot,script,canResume}:Props){
  const held=!!(run.review||run.repairText);
  const episode=script?.episodes.find(e=>e.episodeNumber===slot?.n);
  const cue=slot&&sourceCues(slot,run.guide,episode)?.[0];
  const advice=held?"先免费核对暂存回复，保存时不调用模型。":
    uncertainCharge(run)?"请确认服务可用，核对用量后再决定是否重试。":
    "建议先只重试本组，完成后自动暂停。";
  let reason=run.error;
  if(!held&&reason==="模型回复不是完整的分镜 JSON")
    reason="模型返回的分镜数据不完整。旧版未保存这组的模型回复。";
  else if(!held&&reason.includes("未逐字保留原对白"))
    reason="旧版未通过对白校验，未保存该组回复。新版直接使用已确认剧本中的原声。";
  if(canResume&&slot&&!held&&uncertainCharge(run))reason=reason.replace(/[，。]请先?核对用量。?$/,"。");
  return <div className="bd-recovery" role="alert">
    <div>
      <strong>{slot?"第 "+slot.n+" 集第 "+slot.first+" 组未完成":"本批次已暂停"}</strong>
      {cue&&<span>第 {cue.scene} 场 · {timecode(cue.start)}–{timecode(cue.end)} · {cue.voices?cue.voices+" 段原声":"无原声台词"}</span>}
    </div>
    <p>{reason}</p>
    {canResume&&slot&&<p>{advice}{run.done>0?"已保存的 "+run.done+" 组不会重做。":""}重试可能重复计费。</p>}
  </div>;
}
