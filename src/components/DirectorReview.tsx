import { type RefObject, useImperativeHandle, useEffect, useMemo, useRef, useState } from "react";
import { Check, ChevronLeft, ChevronRight, Copy, Download, Film, Search } from "lucide-react";
import { titleOnly } from "../lib/boardEpisodes";
import { auditEpisode, timecode } from "../lib/episodeAudit";
import {compareScript,findSource} from "../lib/scriptComparison";
import {ScriptComparison} from "./ScriptComparison";
import { EpisodeTimeline, GroupVoice } from "./EpisodeTimeline";
import type { ScreenplayEpisode, Storyboard, StoryboardGroup } from "../types";
import { DirectorTakes, type TakeTools } from "./DirectorTakes";
import "./directorReview.css";

type Candidate = Pick<Storyboard, "editedPromptIndices" | "episodeNumber" | "episodeTitle" | "styleBible" | "groups" | "continuityNotes">;
type Props = {
  candidate:RefObject<((n:number)=>void)|null>;
  boards: Candidate[];
  episodes: ScreenplayEpisode[];
  counts: Record<number,number>;
  skill: string;
  tools: TakeTools;
  disabled: boolean;
  adopt: (episode:number)=>void;
};
const tabs = ["视频提示词","镜头与声音","前后衔接","剧本原声","剧本对照"] as const;
const span=(g:StoryboardGroup)=>timecode(g.startSeconds)+" – "+timecode(g.endSeconds);

export function exportEpisode(board:Candidate,skill:string,expected?:number){
  const title="第 "+board.episodeNumber+" 集"+(titleOnly(board.episodeNumber,board.episodeTitle)&&" · "+titleOnly(board.episodeNumber,board.episodeTitle));
  const content=[title, expected===undefined ? skill+" · 共 "+board.groups.length+" 组" : skill+" · 候选版 · 已完成 "+board.groups.length+"/"+expected+" 组",
    ...board.groups.map(g=>"第 "+g.index+" 组 · "+span(g)+" · "+g.durationSeconds+" 秒"+(g.takeSkill?" · "+g.takeSkill.name:"")+"\n"+g.videoPrompt)];
  const href=URL.createObjectURL(new Blob(["\uFEFF",content.join("\n\n")],{type:"text/plain;charset=utf-8"}));
  const a=document.createElement("a");
  a.href=href;
  a.download="第"+board.episodeNumber+"集-"+(expected===undefined?"本集提示词":"候选提示词")+"-"+board.groups.length+"组.txt";
  a.click();
  window.setTimeout(()=>URL.revokeObjectURL(href),30000);
}

export function DirectorReview({candidate,boards,episodes,counts,skill,disabled,adopt,tools}:Props) {
  const [episode,select]=useState<number>();
  const picker=useRef<HTMLSelectElement>(null);
  useImperativeHandle(candidate,()=>n=>{
    if(!boards.some(b=>b.episodeNumber===n))return;
    select(n);
    picker.current?.focus({preventScroll:true});
    picker.current?.closest("section")?.scrollIntoView({block:"start"});
  },[boards]);
  const board=boards.find(b=>b.episodeNumber===episode)??boards.at(-1);
  if(!board?.groups.length)return null;
  const total=counts[board.episodeNumber];
  return <section aria-label="分镜候选版" className="bdv-panel">
    <div className="bdv-tools">
      <h3><Film size={16}/> 候选分镜</h3>
      <select ref={picker} value={board.episodeNumber} aria-label="预览候选集" onChange={e=>select(+e.target.value)}>
        {boards.map(b=><option key={b.episodeNumber} value={b.episodeNumber}>
          第 {b.episodeNumber} 集{titleOnly(b.episodeNumber,b.episodeTitle)&&" · "+titleOnly(b.episodeNumber,b.episodeTitle)}（{b.groups.length}/{counts[b.episodeNumber]} 组）
        </option>)}
      </select>
      <button className="button compact secondary" onClick={()=>exportEpisode(board,skill,total)}>
        <Download size={14}/>导出已生成的 {board.groups.length} 组
      </button>
      {!tools.retakeGroup&&board.groups.length===total&&<button className="button compact secondary" disabled={disabled}
        onClick={()=>adopt(board.episodeNumber)}>仅采用第 {board.episodeNumber} 集</button>}
    </div>
    <EpisodeViewer key={board.episodeNumber+"/"+(tools.retakeGroup??0)} board={board} expected={total}
      episode={episodes.find(e=>e.episodeNumber===board.episodeNumber)} skill={skill} disabled={disabled} tools={tools}/>
  </section>
}

type ViewerProps = {
  board:Candidate;
  episode?:ScreenplayEpisode;
  expected?:number;
  reopen?:(index:number)=>void;
  skill:string;
  disabled:boolean;
} & ({tools:TakeTools; edit?:never} | {tools?:never; edit:(group:StoryboardGroup)=>void; board:Storyboard});

export function EpisodeViewer({board,episode,expected,skill,tools,disabled,edit,reopen}:ViewerProps){
  const content=useRef<HTMLDivElement>(null);
  const report=useMemo(()=>{
    const versions:Record<number,number>={};
    const failures:number[]=[];
    for(const g of board.groups){
      const id=board.episodeNumber+"/"+g.index;
      const count=tools?.takes?.[id]?.versions.length;
      if(count)versions[g.index]=count;
      if(tools?.takeFailures?.[id])failures.push(g.index);
    }
    return auditEpisode({groups:board.groups,episode,expected,versions,failures,
      edited:board.editedPromptIndices});
  },[episode,expected,board,tools?.takes,tools?.takeFailures]);
  const comparison=useMemo(()=>compareScript(board.episodeNumber,episode,board.groups,expected),[board,episode,expected]);
  const [searchScript,setSearchScript]=useState(false);
  const [focusBeat,point]=useState<{index:number;number:number}>();
  const [retake,open]=useState<number>();
  const comparing=board.groups.find(g=>g.index===retake);
  const slot=(i:number)=>board.episodeNumber+"/"+i;
  function label(i:number){
    if(edit)return board.editedPromptIndices?.includes(i)?"手改":"";
    const versions=tools.takes?.[slot(i)]?.versions.length;
    if(tools.takeFailures?.[slot(i)])return "待核对";
    return versions?versions+" 版":tools.retakeGroup===i?"重拍":board.editedPromptIndices?.includes(i)?"手改":"";
  }
  const [index,selectIndex]=useState<number|undefined>(edit?board.groups[0]?.index:tools.retakeGroup);
  const [tab,choose]=useState<typeof tabs[number]>("视频提示词");
  const [query,filter]=useState("");
  const [copied,mark]=useState<number>();
  const keyword=query.trim().toLowerCase();
  const fromScript=searchScript&&!comparison.reason;
  const matches=useMemo(()=>{
    const result=new Map<number,number>();
    if(fromScript&&keyword)for(const [n,source] of comparison.groups){
      const hit=findSource(source,keyword);
      if(hit)result.set(n,hit.number);
    }
    return result;
  },[comparison,fromScript,keyword]);
  const visible=!keyword?board.groups:fromScript?board.groups.filter(g=>matches.has(g.index)):board.groups.filter(g=>[g.purpose,g.videoPrompt,g.keyDialogue,...g.subjects,
    g.cameraLanguage,g.spatialRelations,g.firstFrameLock,g.emotionalTurn,g.sceneDescription,
    ...g.segments.flatMap(seg=>[seg.action,seg.expression,seg.camera,seg.motionVisual,seg.environment,seg.effects,seg.sound])]
    .some(t=>t.toLowerCase().includes(keyword)));
  const group=visible.find(g=>g.index===index)??(edit?visible[0]:visible.at(-1));
  const source=group&&comparison.groups.get(group.index);
  function setMode(value:boolean){
    setSearchScript(value);
    point(undefined);
    if(value)choose("剧本对照");
    else if(tab==="剧本对照")choose("视频提示词");
  }
  function jump(n:number,number:number){
    if(!visible.some(g=>g.index===n))filter("");
    point({index:n,number});
    selectIndex(n);
  }
  const at=group?visible.indexOf(group):-1;
  const previous=group?board.groups[board.groups.indexOf(group)-1]:undefined;
  const list=useRef<HTMLElement>(null);
  useEffect(()=>{
    mark(undefined);
    // A saved edit can remove the search term from the focused shot.
    if(!tools)filter("");
  },[board,tools===undefined]);
  useEffect(()=>{
    const container=list.current;
    const selected=container?.querySelector<HTMLElement>('[aria-pressed=true]');
    if(!selected||!container)return;
    const panel=container.getBoundingClientRect();
    const rect=selected.getBoundingClientRect();
    if(rect.top<panel.top||rect.bottom>panel.bottom)
      container.scrollTop+=rect.top-panel.top-(panel.height-rect.height)/2;
    if(rect.left<panel.left||rect.right>panel.right)
      container.scrollLeft+=rect.left-panel.left-(panel.width-rect.width)/2;
  },[group?.index,keyword]);
  function move(i:number){
    if(!visible[i])return;
    point(undefined);selectIndex(visible[i].index);
  }
  async function copy(g:StoryboardGroup){
    try{await navigator.clipboard.writeText(g.videoPrompt);mark(g.index)}
    catch{mark(-g.index)}
    window.setTimeout(()=>mark(undefined),2500);
  }
  return <>
    <EpisodeTimeline report={report} selected={group?.index} candidate={!!tools} episode={board.episodeNumber}
      select={(n,targetTab)=>{
        if(!visible.some(g=>g.index===n))filter("");
        point(undefined);selectIndex(n);
        if(targetTab){
          choose(targetTab);
          requestAnimationFrame(()=>{
            content.current?.focus({preventScroll:true});
            content.current?.scrollIntoView({block:"center"});
          });
        }
      }}/>
    <div className="bdv-layout">
    <div className="bdv-list">
      {!comparison.reason&&<div className="sc-scope" role="group" aria-label="检索范围">
        <button type="button" aria-pressed={!fromScript} onClick={()=>setMode(false)}>搜分镜</button>
        <button type="button" aria-pressed={fromScript} onClick={()=>setMode(true)}>搜剧本</button>
      </div>}
      <label className="bdv-search"><Search size={15}/><input aria-label={edit?"搜索已保存分镜":"搜索本集分镜"} type="search" value={query}
        placeholder={fromScript?"剧本动作、原话、场次或道具":"搜索角色、动作或对白"}
        onChange={e=>{point(undefined);filter(e.target.value);if(fromScript)choose("剧本对照")}}/></label>
      {fromScript&&<div className="sc-hits">{keyword?"匹配 "+visible.length+" 组":"按剧本原文定位"}{report.partial?" · 仅搜已生成部分":""}</div>}
      <nav ref={list} aria-label="选择分镜组" className="bdv-groups">
        {visible.map(g=><button id={(edit?"saved-group-":"bdv-group-")+g.index} key={g.index} aria-pressed={g===group}
          title={g.purpose} onClick={()=>{point(undefined);selectIndex(g.index)}}>
          <span>{String(g.index).padStart(2,"0")}</span>
          <div><small>{span(g)} · {g.segments.length} 镜<em>{label(g.index)}</em></small>
            <strong>{g.purpose}</strong></div>
        </button>)}
      </nav>
    </div>
    {!group?<div className="bdv-none">{fromScript?"已生成部分没有匹配的剧本内容":"未找到匹配的分镜"}<button className="button secondary compact" onClick={()=>filter("")}>清空搜索</button></div>:
      <div className="bdv-view">
        <div className="bdv-group-title">
          <button disabled={at<=0} aria-label={edit?"审片上一组":"预览上一组"} title="预览上一组，不发起请求" onClick={()=>move(at-1)}><ChevronLeft size={16}/></button>
          <strong>第 {group.index} 组</strong>
          <button disabled={at===visible.length-1} aria-label={edit?"审片下一组":"预览下一组"} title="预览下一组，不发起请求" onClick={()=>move(at+1)}><ChevronRight size={16}/></button>
          <span>{span(group)} · {group.durationSeconds} 秒{group.takeSkill&&" · 本组导演 "+group.takeSkill.name}</span>
          {edit?<button className="bdv-takes" disabled={disabled} onClick={()=>{selectIndex(group.index);edit(group)}}>编辑第 {group.index} 组</button>:
          tools.retakeGroup&&tools.retakeGroup!==group.index?null:
          <button className="bdv-takes" disabled={disabled} onClick={()=>tools.retakeGroup?tools.openFocused?.():open(group.index)}>
            {tools.takeFailures?.[slot(group.index)]?"核对重拍":tools.takes?.[slot(group.index)]?"对比拍法":"换个拍法"}
          </button>}
          {edit&&reopen&&group.authoredAssetIds==null&&<button className="bdv-takes" disabled={disabled}
            onClick={()=>{selectIndex(group.index);reopen(group.index)}}>单独重拍第 {group.index} 组</button>}
          <button onClick={()=>void copy(group)}>{copied===group.index?<Check size={14}/>:<Copy size={14}/>}
            {copied===group.index?"已复制":"复制提示词"}</button>
        </div>
        {copied===-group.index&&<p role="alert">剪贴板不可用，请选中提示词手动复制。</p>}
        <div className="bdv-tabs">{tabs.map(t=><button key={t} aria-pressed={tab===t} onClick={()=>choose(t)}>{t}</button>)}</div>
        <div ref={content} className={tab==="剧本对照"?"bdv-content sc-body":"bdv-content"} key={group.index+tab} tabIndex={0} aria-label={tab+"正文"}>
          {tab==="剧本对照"?source?
            <ScriptComparison key={edit?board.contentVersion:undefined} source={source} group={group} edited={!!board.editedPromptIndices?.includes(group.index)}
              beat={focusBeat?.index===group.index?focusBeat.number:matches.get(group.index)} jump={jump}
              keyword={fromScript?keyword:""}/>:<p role="status">{comparison.reason}</p>:
            tab==="剧本原声"?<GroupVoice report={report} selected={group.index}/>:tab==="视频提示词"?<div className="bdv-prompt">{group.videoPrompt}</div>:tab==="镜头与声音"?
            <><div className="bdv-strip" aria-label="镜头时长分布">{group.segments.map((seg,i)=>
              <span key={i} title={"第 "+(i+1)+" 镜 · "+seg.startSeconds+"–"+seg.endSeconds+" 秒"} style={{flex:seg.endSeconds-seg.startSeconds}}/>)}</div>
            {group.segments.map((seg,i)=><article key={i}>
              <b>镜头 {i+1}　{seg.startSeconds}–{seg.endSeconds} 秒</b>
              <p>{seg.camera} · {seg.motionVisual}</p><div>{seg.action}</div><div>{seg.expression}</div>
              <p>{seg.environment}{seg.effects==="无"?"":" · "+seg.effects}</p><p className="bdv-sound">{seg.sound}</p>
            </article>)}</>:
            <>{previous&&<article><b>上一组落幅 · 第 {previous.index} 组</b>
                <div>{previous.segments.at(-1)?.action}</div><p>{previous.spatialRelations}</p></article>}
              <article><b>本组首帧</b><div>{group.firstFrameLock}</div><p>{group.spatialRelations}</p></article>
              <article><b>本组落幅</b><div>{group.segments.at(-1)?.action}</div><p>{group.segments.at(-1)?.expression}</p></article>
              <article><b>本集视觉设定</b><div>{board.styleBible}</div></article></>}
        </div>
      </div>}
    {tools&&comparing&&<DirectorTakes key={slot(comparing.index)} skill={skill} group={comparing}
      episode={board.episodeNumber} tools={tools} disabled={disabled} close={()=>open(undefined)}/>}
    </div>
  </>;
}
