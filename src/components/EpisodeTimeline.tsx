import { useEffect, useRef, useState } from "react";
import { Check, ChevronDown, ClipboardList, Copy, Download } from "lucide-react";
import { auditText, timecode, type Audit, type Line, type ReviewTab } from "../lib/episodeAudit";
import "./episodeTimeline.css";

type Props={
  report:Audit;
  episode:number;
  candidate:boolean;
  selected?:number;
  select:(number:number,tab?:ReviewTab)=>void;
};

function exportList(text:string,name:string){
  const url=URL.createObjectURL(new Blob(["\uFEFF",text],{type:"text/plain;charset=utf-8"}));
  const link=document.createElement("a");
  link.href=url;link.download=name;link.click();
  window.setTimeout(()=>URL.revokeObjectURL(url),30000);
}

export function EpisodeTimeline({report,episode,candidate,selected,select}:Props){
  const [expanded,setExpanded]=useState(false);
  const [scope,setScope]=useState("全部");
  const [copied,setCopied]=useState<"ok"|"failed">();
  const list=useRef<HTMLDivElement>(null);
  const toggle=useRef<HTMLButtonElement>(null);
  const {clips,findings,expected,shots,end,duration,partial}=report;
  const current=clips.find(c=>c.group.index===selected);
  const errors=findings.filter(f=>f.level==="异常").length;
  const reminders=findings.filter(f=>f.level==="提醒").length;
  const marks=findings.length-errors-reminders;
  const visible=findings.filter(f=>scope==="全部"||scope===f.level||scope===f.category);
  const categories=["全部","异常","提醒","标记","时码","原声","接戏","提示词","版本"];
  const heading="第 "+episode+" 集"+(candidate?"候选":"已保存");
  useEffect(()=>{
    const parent=list.current;
    const active=parent?.querySelector<HTMLElement>("[aria-pressed=true]");
    if(!parent||!active)return;
    const {left,right,width}=parent.getBoundingClientRect();
    const rect=active.getBoundingClientRect();
    if(rect.left<left||rect.right>right)parent.scrollLeft+=rect.left-left-(width-rect.width)/2;
  },[selected,report]);
  useEffect(()=>{setCopied(undefined)},[report]);
  useEffect(()=>{
    if(!copied)return;
    const timer=window.setTimeout(()=>setCopied(undefined),3000);
    return ()=>window.clearTimeout(timer);
  },[copied]);
  async function copy(){
    try{await navigator.clipboard.writeText(auditText(report,episode,candidate));setCopied("ok")}
    catch{setCopied("failed")}
  }
  return <section aria-label={heading+"审片时间轴"} className="et">
    <div className="et-head">
      <div><strong>{partial?"已有时间轴":"整集时间轴"}</strong>
        <span>{timecode(end)}{partial&&duration!==undefined?" / "+timecode(duration):""} · {shots} 镜</span>
      </div>
      <button type="button" className="et-toggle" ref={toggle} aria-expanded={expanded}
        onClick={()=>setExpanded(v=>!v)}>
        <ClipboardList size={15}/>{expanded?"收起清单":"核对清单"}
        {!!errors&&<b data-level="异常">{errors} 异常</b>}
        {!!reminders&&<b data-level="提醒">{reminders} 提醒</b>}
        {!!marks&&<b>{marks} 标记</b>}
        <ChevronDown size={14}/>
      </button>
    </div>
    <div className="et-track" ref={list} role="group" aria-label="按时间定位分镜组">
      {clips.map(({group:g,findings:notes},i)=>{
        const severity=notes.some(f=>f.level==="异常")?"异常":notes.some(f=>f.level==="提醒")?"提醒":notes.length?"标记":"";
        return <button type="button" key={g.index} style={{flexGrow:g.durationSeconds}}
          aria-label={"定位第 "+g.index+" 组，"+timecode(g.startSeconds)+" 至 "+timecode(g.endSeconds)+(severity?"，有"+severity:"")}
          title={"第 "+g.index+" 组 · 第 "+g.sceneIndex+" 场 · "+g.durationSeconds+" 秒 · "+g.segments.length+" 镜"}
          data-level={severity} aria-pressed={selected===g.index} onClick={()=>select(g.index)}
          onKeyDown={event=>{
            if(event.metaKey||event.altKey||event.ctrlKey)return;
            const target=event.key==="Home"?0:event.key==="End"?clips.length-1:
              event.key==="ArrowLeft"?i-1:event.key==="ArrowRight"?i+1:-1;
            if(!clips[target])return;
            event.preventDefault();
            list.current?.querySelectorAll("button")[target]?.focus({preventScroll:true});
            select(clips[target].group.index);
          }}>
          <strong>{String(g.index).padStart(2,"0")}</strong>
          {severity&&<i/>}
          <span>{g.segments.map((seg,k)=><em key={k} style={{flexGrow:seg.endSeconds-seg.startSeconds}}/>)}</span>
        </button>;
      })}
      {partial&&<div className="et-pending">余 {expected-clips.length} 组</div>}
    </div>
    <div className="et-location">{current?<><span>{timecode(current.group.startSeconds)} – {timecode(current.group.endSeconds)}</span>
      <span title={current.scene}>第 {current.group.sceneIndex} 场{current.scene?" · "+current.scene:""}</span></>:
      <span>选择时间轴上的组号可直接定位。</span>}
      {duration===undefined&&<span>未关联同版剧本，原声未核对</span>}
    </div>
    {expanded&&<div className="et-notes">
      <div className="et-actions">
        <select aria-label="筛选审片清单" value={scope} onChange={e=>setScope(e.target.value)}>
          {categories.map(k=>{
            const count=findings.filter(f=>k==="全部"||f.level===k||f.category===k).length;
            return <option key={k} value={k} disabled={!count&&k!=="全部"&&k!==scope}>{k} · {count}</option>;
          })}
        </select>
        <button type="button" onClick={()=>void copy()}>{copied==="ok"?<Check size={14}/>:<Copy size={14}/>}{copied==="ok"?"清单已复制":"复制全部清单"}</button>
        <button type="button" onClick={()=>exportList(auditText(report,episode,candidate),heading+"审片清单.txt")}><Download size={14}/>导出清单</button>
      </div>
      {copied==="failed"&&<p role="status">剪贴板不可用，可导出 TXT 清单。</p>}
      <p>{partial?"只核对已有的 "+clips.length+" 组。":""}点击条目定位，提醒需人工判断。核对不会改写提示词。</p>
      <div className="et-items">
        {visible.map((f,i)=><button key={i} type="button" onClick={()=>{
          setExpanded(false);
          select(f.group,f.tab);
          toggle.current?.focus({preventScroll:true});
        }}>
          <b data-level={f.level}>{f.level} · {f.category}</b><strong>第 {f.group} 组</strong>
          <span>{f.text}</span>
        </button>)}
        {!visible.length&&<p>{findings.length?"没有匹配的条目。":"当前未发现时码或提示词问题。仍需人工审片。"}</p>}
      </div>
    </div>}
  </section>;
}

function actualLine(line:Line){
  return timecode(line.start)+" – "+timecode(line.end)+" · "+(line.kind==="voiceover"?"画外音":"对白")+" · "+line.speaker+"："+line.text;
}

export function GroupVoice({report,selected}:{report:Audit;selected:number}){
  const clip=report.clips.find(c=>c.group.index===selected);
  if(!clip||report.duration===undefined)return <p>没有可对应的已确认剧本，未核对原声。</p>;
  if(!clip.voices.length&&!clip.extras.length)return <p>已确认剧本在本组时段没有对白或画外音。</p>;
  return <div className="et-voice">
    <p>以下为已确认剧本的本集时间码，逐条比对提示词中的原声时间轴。</p>
    {clip.outOfOrder&&
      <p className="et-conflict">提示词中的原声顺序与时间码不符。请核对先后次序。</p>}
    {clip.voices.map((v,i)=><article key={i}>
      <b>{timecode(v.start)} – {timecode(v.end)} · {v.kind==="voiceover"?"画外音 · 不驱动口型":"对白"}</b>
      <div>{v.speaker}：{v.text}</div>
      <small data-match={v.status==="一致"}>{v.status==="一致"?"时间、说话人和原话一致":v.status==="跨组待核"?"原声跨组，生成后续组后再核对":
        v.status==="待核对"?"未找到对应时间码，请核对视频提示词。":v.status}</small>
      {v.actual&&(v.status!=="一致"||v.actual.start!==v.start||v.actual.end!==v.end)&&
        <div className="et-actual">本组提示词 · {actualLine(v.actual)}</div>}
    </article>)}
    {clip.extras.map((v,i)=><article key={"extra-"+i}>
      <b>提示词中额外或错位的原声</b>
      <div className="et-actual">{actualLine(v)}</div>
    </article>)}
  </div>;
}
