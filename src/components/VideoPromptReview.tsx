import { ChevronLeft, ChevronRight, Copy, Download, FileText } from "lucide-react";
import {useState} from "react";
import {Modal} from "./Modal";
import type {VideoClipPreview, VideoProductionPlan, VideoProductionPlanItem, VideoQuote} from "../types";
import "./videoPromptReview.css";

type Item = VideoProductionPlanItem;
type Mode = "clips" | "source" | "test";
type Props = {
  selected: Item[];
  plan: VideoProductionPlan;
  quote: VideoQuote | null;
  fallback: string;
  allowTest: boolean;
};
type Entry = {ids:string[]; prompt:string; seconds:number; clip?:VideoClipPreview};
const modes = {clips:"分段预检", source:"分镜原稿", test:"试片预检"};
const price = (fen:number)=>"¥"+(fen/100).toFixed(2);

export function sourceLabel(item:Item, plan:VideoProductionPlan) {
  const src=plan.promptSources[item.id];
  const name=src?.skill || (item.authored ? "导演稿" : src?.local ? "旧草稿" : "已保存分镜");
  return name+(item.manualPrompt ? " · 本组手改提示词" : src?.edited ? " · 本集有手动编辑" : "");
}

function describe(ids:string[], byId:Map<string,Item>) {
  return "第 "+ids.map(id=>byId.get(id)?.groupIndex).join("、")+" 组";
}

function Slot({slot,byId,plan,version}:{
  slot:VideoClipPreview["slots"][number]; byId:Map<string,Item>; plan:VideoProductionPlan; version:string;
}) {
  const [open,setOpen]=useState(false);
  const [failed,setFailed]=useState(false);
  const title=slot.slot+" "+slot.name+" · "+slot.label;
  const caption=<span><b>{slot.slot}</b> {slot.name} · {slot.label} · {describe(slot.ids,byId)}</span>;
  if(!slot.image)return caption;
  const {reference,option,master}=slot.image;
  const asset=byId.get(slot.ids[0])?.assetReferences[reference];
  const img=asset?.availableImages[option];
  const id=master ? img?.identityMasterId : img?.id;
  if (!asset || asset.name!==slot.name || !id || !/^[a-f0-9-]{36}$/i.test(id) ||
      (!master && slot.label!==img?.label)) return caption;
  const url="/api/projects/"+encodeURIComponent(plan.projectId)+"/assets/"+encodeURIComponent(asset.assetId)+
    (master?"/identity-masters/":"/images/")+id+"?review="+version;
  return <>
    <button type="button" aria-label={"放大 "+title} className="vp-thumbnail" disabled={failed} onClick={()=>setOpen(true)}>
      {failed ? <b>图片不可用</b> : <img alt="" loading="lazy" src={url} onError={()=>setFailed(true)}/>}
      {caption}
    </button>
    {open && <Modal className="vi-copy-dialog vp-lightbox" aria-label={title} onDismiss={()=>setOpen(false)}>
      <div><strong>{title}</strong><button type="button" onClick={()=>setOpen(false)}>关闭素材预览</button></div>
      {failed ? <p role="alert">图片已无法读取，请重新核对素材。</p> :
        <img src={url} alt={title} onError={()=>setFailed(true)}/>}
    </Modal>}
  </>;
}

function saveText(filename:string, text:string) {
  const href=URL.createObjectURL(new Blob(["\uFEFF",text],{type:"text/plain;charset=utf-8"}));
  const link=document.createElement("a");
  link.href=href;
  link.download=filename;
  link.click();
  window.setTimeout(()=>URL.revokeObjectURL(href),30000);
}

function CopyButton({prompt}:{prompt:string}) {
  const [status,setStatus]=useState("");
  async function copy() {
    try {
      await navigator.clipboard.writeText(prompt);
      setStatus("已复制");
    } catch {setStatus("请选中正文复制")}
  }
  return <button type="button" onClick={()=>void copy()}><Copy size={14}/>{status || "复制当前正文"}</button>;
}

function Viewer({selected,plan,quote,fallback,allowTest}:Props) {
  const [view,setView]=useState<Mode>("clips");
  const [anchor,setAnchor]=useState("");
  const byId=new Map(selected.map(item=>[item.id,item]));
  const episodes=[...new Set(selected.map(item=>item.episodeNumber))];
  const focus=byId.get(anchor) ?? selected[0];
  const episode=focus.episodeNumber;
  const inEpisode=selected.filter(i=>i.episodeNumber===episode);
  const test=allowTest && quote?.firstTest && byId.get(quote.firstTest.itemId)?.episodeNumber===episode
    ? quote.firstTest : null;
  const mode:Mode = !quote || (view==="test" && !test) ? "source" : view;
  const parts=quote?.clips.filter(clip=>byId.get(clip.ids[0])?.episodeNumber===episode) ?? [];
  const rows:Entry[] = mode==="source" ? inEpisode.map(item=>({
    ids:[item.id],seconds:item.durationSeconds,prompt:plan.promptSources[item.id].text,
  })) : (mode==="test" && test ? [test] : parts).map(clip=>({...clip,clip}));
  const index=Math.max(0,rows.findIndex(row=>row.ids.includes(focus.id)));
  const row=rows[index];
  if (!row) return <p role="alert">分段与所选镜头不一致，请刷新资料后重新核对。</p>;
  const first=byId.get(row.ids[0])!;
  const go=(i:number)=>setAnchor(rows[i].ids[0]);
  const change=(next:Mode)=>{
    if (next==="test" && test) setAnchor(test.itemId);
    setView(next);
  };
  const heading=(entry:Entry,i:number)=>[
    entry.clip ? "第 "+(i+1)+" 段" : sourceLabel(byId.get(entry.ids[0])!,plan),
    describe(entry.ids,byId), entry.seconds+" 秒", entry.clip && price(entry.clip.priceFen)
  ].filter(Boolean).join(" · ");
  const mapping=(entry:Entry)=>{
    const group=byId.get(entry.ids[0])!;
    return entry.clip && !group.authored && group.groupIndex!==1
      ? "段内组号从 1 起算，对应原稿"+describe(entry.ids,byId)+"。素材清单标注原稿组号。" : "";
  };
  const fileTitle="第"+episode+"集-"+modes[mode]+"-"+rows.length+(mode==="source"?"组":"段");
  function download(){
    const header=mode==="source" ? "当前选择的分镜原稿" : quote!.template+" · "+quote!.model+" · 预检，未提交";
    const body=rows.map((entry,i)=>[
      heading(entry,i), ...(mapping(entry)?[mapping(entry)]:[]),
      ...(entry.clip?.slots.map(r=>r.slot+" "+r.name+" · "+r.label+" · "+describe(r.ids,byId)) ?? []),
      "",entry.prompt,
    ].join("\n")).join("\n\n────────\n\n");
    saveText(fileTitle+".txt",fileTitle+"\n"+header+"\n\n"+body);
  }
  return <>
    <div className="vp-tools">
      <select aria-label="核对提示词集数" value={episode} onChange={e=>{
        setAnchor(selected.find(i=>i.episodeNumber===Number(e.target.value))!.id);
        if(view==="test")setView("clips");
      }}>
        {episodes.map(n=><option key={n} value={n}>第 {n} 集</option>)}
      </select>
      {(Object.keys(modes) as Mode[]).filter(m=>m==="source" || (m==="clips" ? quote : test)).map(m=>
        <button key={m} type="button" aria-pressed={mode===m} onClick={()=>change(m)}>{modes[m]}</button>)}
      <button className="vp-download" type="button" onClick={download}>
        <Download size={15}/>{mode==="test"?"导出试片":mode==="source"?"导出本集原稿":"导出本集分段"}
      </button>
    </div>
    <p>{mode==="source" ? "仅显示已选组的原始提示词。"+fallback :
      quote!.template+" · "+quote!.model+" · "+rows.length+" 段 · "+rows.reduce((n,c)=>n+c.seconds,0)+" 秒 · 预计 "+
        price(rows.reduce((n,c)=>n+c.clip!.priceFen,0))+(mode==="test"?" · 单独试片，仅使用开头一组。":" · 各段独立编号。")}
      {" "}切换预览不改变制作范围。</p>
    <div className="vp-rail" aria-label="本集提示词列表">
      {rows.map((entry,i)=><button key={entry.ids[0]} type="button" aria-pressed={index===i} onClick={()=>go(i)}>
        <strong>{entry.clip ? "第 "+(i+1)+" 段" : describe(entry.ids,byId)}</strong>
        <span>{entry.clip ? describe(entry.ids,byId)+" · " : ""}{entry.seconds} 秒</span>
      </button>)}
    </div>
    <div className="vp-actions">
      <strong>{heading(row,index)}</strong>
      <button type="button" disabled={index===0} aria-label="上一条提示词" onClick={()=>go(index-1)}><ChevronLeft size={16}/></button>
      <button type="button" disabled={index===rows.length-1} aria-label="下一条提示词" onClick={()=>go(index+1)}><ChevronRight size={16}/></button>
      <CopyButton key={mode+":"+row.ids[0]+":"+quote?.quoteVersion} prompt={row.prompt}/>
    </div>
    {mapping(row) && <p>{mapping(row)}</p>}
    {!!row.clip?.slots.length && <div className="vp-slots" aria-label="本段素材编号">{row.clip.slots.map(r=>
      <Slot key={quote!.quoteVersion+":"+mode+":"+first.id+":"+r.slot} slot={r} byId={byId}
        plan={plan} version={quote!.quoteVersion}/>)}</div>}
    {row.clip && <div className="vp-compare">
      {row.ids.map(id=>{
        const src=plan.promptSources[id];
        const kept=src?.text && row.prompt.includes(src.text);
        return <button type="button" key={id} onClick={()=>{setAnchor(id);setView("source")}}>
          {describe([id],byId)} · {sourceLabel(byId.get(id)!,plan)} · <span className={kept?"vi-good":"vi-warning"}>{kept?"保留原文":"已重排，请对照"}</span>
        </button>;
      })}
    </div>}
    <pre tabIndex={0} aria-label="当前提示词正文" key={mode+":"+first.id+":"+quote?.quoteVersion}>{row.prompt}</pre>
  </>;
}

export function VideoPromptReview(props:Props) {
  const [open,setOpen]=useState(false);
  if (!props.selected.length) return null;
  return <details className="vp-panel" onToggle={e=>setOpen(e.currentTarget.open)}>
    <summary><span><FileText size={17}/>核对视频提示词</span>
      <small>{props.selected.length} 组{props.quote?" · "+props.quote.clips.length+" 段":" · 原稿"} · 可复制与导出</small>
    </summary>
    {open && <Viewer {...props}/>}
  </details>;
}
