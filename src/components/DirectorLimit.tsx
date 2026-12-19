import {useRef,useLayoutEffect,useState,type ReactNode} from "react";
import {Check, CircleStop, ListEnd} from "lucide-react";
import type {Quote,Run} from "../lib/directorCheckpoint";
import {limitFor,sourceCues,retryNotice,requestCost,describeLimit,type EpisodeSlot,type GroupLimit} from "../lib/directorLimit";
import type {Screenplay} from "../types";
import "./directorLimit.css";

type Props={
  batch:Quote|Run; slot?:EpisodeSlot; script:Screenplay; unit:string;
  price?:(value:string)=>void; disabled:boolean;
  onGenerate:(limit:GroupLimit)=>void; children:ReactNode;
};
function clock(second:number){
  return String(Math.floor(second/60)).padStart(2,"0")+":"+String(second%60).padStart(2,"0");
}

export function DirectorLimit({batch,slot,script,unit,price,disabled,onGenerate,children}:Props){
  const [open,toggle]=useState(false);
  const [stop,setStop]=useState(String(slot?.first??1));
  const list=useRef<HTMLDivElement>(null);
  useLayoutEffect(()=>{
    const box=list.current;
    const row=box?.querySelector<HTMLButtonElement>('button[aria-pressed=true]');
    if(!box||!row)return;
    // Reveal the requested group inside the list without moving the page
    // or taking focus from the numeric field.
    const outer=box.getBoundingClientRect(),inner=row.getBoundingClientRect();
    if(inner.top<outer.top||inner.height>outer.height)box.scrollTop+=inner.top-outer.top;
    else if(inner.bottom>outer.bottom)box.scrollTop+=inner.bottom-outer.bottom;
  },[open,stop]);
  if(!slot||slot.left<2)return <div className="bd-row bd-actions">{children}</div>;
  if(!open)return <div className="bd-row bd-actions">
    {children}
    <button type="button" className="button secondary bd-choose-end" disabled={disabled} onClick={()=>toggle(true)}>
      <ListEnd size={15}/>选本集停止点
    </button>
  </div>;
  const ep=script.updatedAt===batch.plan.screenplayUpdatedAt?
    script.episodes.find(e=>e.episodeNumber===slot.n):undefined;
  const cues=sourceCues(slot,batch.guide,ep);
  const limit=limitFor(slot,stop);
  const selected=limit&&cues?.slice(0,limit.requests);
  const retry="error" in batch?retryNotice(batch):"";
  const complete=limit?.until===batch.total;
  function run(bound:GroupLimit){
    if(disabled)return;
    const message="仅生成"+describeLimit(bound)+"，最多 "+bound.requests+" 次文本请求，"+requestCost(unit,bound.requests)+"。"+
      (complete?"完成后等待采用。":"到指定组自动暂停，不会进入下一集。")+
      (batch.plan.directorBrief?"本批导演要求会随每组发送给文本模型。":"")+
      retry+"确认生成？";
    if(confirm(message))onGenerate(bound);
  }
  return <section className="bd-limit" aria-label="选择本集停止点">
    <div className="bd-limit-title">
      <strong>第 {slot.n} 集 · 从第 {slot.first} 组开始</strong>
      <button type="button" className="button secondary compact" onClick={()=>toggle(false)}>返回常用选项</button>
    </div>
    <p>从首个未完成组连续生成。点选最后一组，确认前不消耗额度。</p>
    {cues?<div className="bd-limit-list" ref={list} role="group" aria-label="本集未完成组">
      {cues.map(cue=>{
        const stopHere=limit?.last===cue.index;
        const included=!!limit&&cue.index<=limit.last;
        return <button type="button" key={cue.index} disabled={disabled} aria-pressed={stopHere}
          aria-label={"停在第 "+cue.index+" 组 · "+clock(cue.start)+" 至 "+clock(cue.end)+" · "+cue.heading+" · "+cue.voices+" 段原声"}
          className={included?"included":""} onClick={()=>setStop(String(cue.index))}>
          <b>第 {cue.index} 组</b>
          <span>{clock(cue.start)}–{clock(cue.end)}</span>
          <span className="bd-limit-scene">第 {cue.scene} 场 · {cue.heading}</span>
          <span>{cue.voices?cue.voices+" 段原声":"无原声台词"}</span>
          <span>{stopHere?<><CircleStop size={15}/>停在这里</>:included?<><Check size={15}/>本次生成</>:"稍后"}</span>
        </button>
      })}
    </div>:<p>暂无可核对的剧本时码，仍可按已保存的组数设置停止点。</p>}
    <div className="bd-limit-select">
      <label>生成到第几组（含）<input type="text" inputMode="numeric" value={stop} disabled={disabled}
        aria-invalid={!limit} onChange={e=>setStop(e.target.value.replace(/[０-９]/g,s=>String.fromCharCode(s.charCodeAt(0)-65248)))}/></label>
      {price&&<label>参考单价（元/请求，可选）<input type="number" placeholder="未知" min="0" step="any" value={unit}
        disabled={disabled} onChange={e=>price(e.target.value)}/></label>}
      {limit?<div role="status">
        <strong>{describeLimit(limit)} · {limit.requests} 次请求</strong>
        {selected?.length&&<span> · {selected.at(-1)!.end-selected[0].start} 秒 · {selected.reduce((sum,g)=>sum+g.voices,0)} 段原声</span>}
        <p>{requestCost(unit,limit.requests)} · 完成后本集剩 {slot.count-limit.last} 组，本批剩 {batch.total-limit.until} 组</p>
      </div>:<p role="alert">请输入 {slot.first} 到 {slot.count} 之间的整数。</p>}
      <button type="button" className="button primary" disabled={disabled||!limit} onClick={()=>limit&&run(limit)}>
        {limit?"生成到第 "+limit.last+" 组"+(complete?"":"后暂停"):"请选择停止点"}
      </button>
    </div>
  </section>;
}
