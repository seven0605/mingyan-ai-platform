import {useState} from "react";
import type {VideoProductionPlanItem} from "../types";
import {Modal} from "./Modal";

export type VideoAction = "selection" | "test" | "continue";

function ranges(indices:number[]) {
  const chunks:string[]=[];
  for(let i=0;i<indices.length;i++){
    const start=indices[i];
    while(i+1<indices.length && indices[i+1]===indices[i]+1) i++;
    chunks.push(start===indices[i] ? String(start) : start+"–"+indices[i]);
  }
  return chunks.join("、");
}

interface Props {
  action:VideoAction;
  items:VideoProductionPlanItem[];
  price:string;
  legacy:Set<number>;
  reused:number;
  saved:boolean;
  preservePlan?:boolean;
  dirty:boolean;
  replacing:boolean;
  audio:boolean;
  testPrompt?:string;
  segmentLabel?:string;
  outside:number;
  disabled:boolean;
  cancel:()=>void;
  submit:()=>void;
}

export function VideoSubmitReview({segmentLabel,preservePlan,action,items,price,legacy,reused,saved,dirty,replacing,audio,testPrompt,outside,disabled,cancel,submit}:Props) {
  const [accepted,setAccepted]=useState(false);
  const parts=new Map<number,number[]>();
  const assets=new Set<string>();
  let seconds=0;
  for(const item of items) {
    if(!parts.has(item.episodeNumber)) parts.set(item.episodeNumber,[]);
    parts.get(item.episodeNumber)!.push(item.groupIndex);
    seconds+=item.durationSeconds;
    for(const ref of item.assetReferences) assets.add(ref.assetId);
  }
  const legacyParts=[...parts.keys()].filter(n=>legacy.has(n));
  const testing=action==="test";
  const title=testing?"确认试片范围":action==="continue"?"确认本集续做范围":replacing?"确认整批重制":"确认视频生成范围";
  return <Modal className="vi-copy-dialog vi-submit" initialFocus=".secondary"
    onDismiss={cancel} aria-labelledby="vi-submit-title">
    <h2 id="vi-submit-title">{title}</h2>
    {segmentLabel && <p className="vi-cost">{segmentLabel}</p>}
    <p>新生成 {items.length} 组 · 分镜 {seconds} 秒 · 引用 {assets.size} 项资产{audio?" · 附带配音参考":""}</p>
    <ul aria-label="实际提交的镜头组">
      {[...parts].map(([n,indices])=><li key={n}><strong>第 {n} 集</strong>
        <span>第 {ranges(indices)} 组{legacy.has(n) && <b> · 旧草稿</b>}</span></li>)}
    </ul>
    {action==="continue" && <p>接受并沿用本集已完成的前 {reused} 组，只制作上面列出的剩余镜头。原片和暂停记录保留。</p>}
    {testing && <p>试片结束后停止。{saved?"已保存的生产清单保持原样。":"本次会记录试片范围。"}
      {dirty && "离开后未保存的选择不会保留。需要保留时请先取消并保存生产清单。"}</p>}
    {!testing && preservePlan && <p>原生产清单保持不变。本次选中的镜头和参考图会随任务保存。</p>}
    {!testing && !preservePlan && outside>0 && <p className="vi-caution">本次会替换生产清单。原清单有 {outside} 组不在本次范围内，相关选择将不再保留。</p>}
    {replacing && <p>按纠正后的角色参考图从头制作，旧队列仍保留。</p>}
    {!!legacyParts.length && <label className="vi-caution"><input type="checkbox" checked={accepted}
      onChange={event=>setAccepted(event.target.checked)}/>第 {legacyParts.join("、")} 集仍使用旧的本地草稿。我已核对，允许用于此次生成。</label>}
    {testing && testPrompt && <details><summary>查看本次试片提示词</summary><pre>{testPrompt}</pre></details>}
    <p className="vi-cost">{price}</p>
    <div className="vi-copy-actions">
      <button className="button secondary" type="button" onClick={cancel}>取消</button>
      <button className="button primary" type="button" disabled={disabled || !items.length || (!!legacyParts.length && !accepted)}
        onClick={submit}>确认{testing?"试片":"生成"}并消耗额度</button>
    </div>
  </Modal>;
}
