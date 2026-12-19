import {samePayload} from "../lib/takeReceipt";
import type { Run } from "../lib/directorCheckpoint";
import { DirectorTakes, type TakeTools } from "./DirectorTakes";

export function FocusedTake({run,tools,disabled,canDiscard,show,close,apply,discard}:{
  run:Run; tools:TakeTools; disabled:boolean; canDiscard:boolean;
  show:boolean; close:()=>void; apply:(version:number)=>void; discard:()=>void;
}){
  const number=run.plan.episodes[0];
  const index=run.retakeGroup!;
  const group=run.boards?.[0]?.groups[index-1];
  const key=number+"/"+index;
  const takes=run.takes?.[key];
  const version=takes?.active??1;
  const changed=takes&&version>1&&!samePayload(group,takes.versions[0].group);
  const failure=run.takeFailures?.[key];
  const label="第 "+number+" 集第 "+index+" 组";
  return <>
    <div className="bd-focus">
      <strong>{label} · 单组重拍</strong>
      <span>{changed?"已选版本 "+version+" · "+(group?.takeSkill?.name??run.skillName):
        version>1?"与原版相同，无需替换":takes?"当前保留原版 · 可对比 "+takes.versions.length+" 个版本":"正在查看已采用版"}</span>
    </div>
    <p>其他组仅供对照。每次生成新拍法需确认 1 次文本请求，比较、切换和采用免费。只在确认采用后替换本组。</p>
    {failure&&<p role="alert">上次重拍未通过。原版仍在，请先核对回复和用量。</p>}
    <div className="bd-row">
      <button className={"button "+(changed?"secondary":"primary")} disabled={disabled||!group}
        onClick={tools.openFocused}>{failure?"查看重拍记录":takes?"对比本组拍法":"选择本组拍法"}</button>
      {changed&&<button className="button primary" disabled={disabled} onClick={()=>apply(version)}>
        仅采用第 {index} 组 · 版本 {version}</button>}
      <button className="button secondary" disabled={!canDiscard} onClick={discard}>结束对比，保留原版</button>
    </div>
    {show&&group&&<DirectorTakes key={run.id} skill={run.skillName} episode={number} group={group} tools={tools}
      disabled={disabled} close={close}/>}
  </>;
}
