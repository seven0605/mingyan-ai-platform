import { useEffect, useRef, useState } from "react";
import { ChevronLeft, ChevronRight, Search } from "lucide-react";
import { episodeMatch, episodeRange, type BoardEpisode } from "../lib/boardEpisodes";
import "./boardEpisodes.css";

const filters: Record<string,(episode:BoardEpisode)=>boolean>={
  "全部剧集":()=>true,
  "已保存":e=>e.status==="已保存",
  "待制作":e=>e.status==="待制作",
  "旧草稿":e=>e.status==="旧草稿",
  "剧本已更新":e=>e.status==="剧本已更新",
  "手动修改":e=>e.edited,
};
const all="全部剧集";
function statusText(e:BoardEpisode){
  const saved=e.status==="旧草稿"?"本地草稿":e.status;
  const progress=e.batch?(e.batch.saved?"候选 "+e.batch.saved+"/"+e.batch.total+" 组":"批次中"):"";
  if(progress&&!e.board)return progress;
  return [saved,e.edited?"手改":"",progress||(e.status==="已保存"?e.board?.groups.length+" 组":"")]
    .filter(Boolean).join(" · ");
}

const label=(e:BoardEpisode)=>"第 "+e.number+" 集"+(e.title?" · "+e.title:"");

function useFilter(episodes:BoardEpisode[], extra:typeof filters, name:string, jump?:(n:number)=>void){
  const [query,setQuery]=useState("");
  const [status,setStatus]=useState(all);
  const options={...filters,...extra};
  const matching=episodes.filter(episodeMatch(query));
  const results=matching.filter(options[status]);
  function reset(){setQuery("");setStatus(all)}
  const active=!!query.trim()||status!==all;
  const controls=<div className="be-filter">
    <label><Search size={15}/>
      <input type="search" aria-label={name+"搜索"} placeholder="集号、范围或标题" value={query}
        onChange={event=>setQuery(event.target.value)}
        onKeyDown={event=>{
          if(event.nativeEvent.isComposing)return;
          if(event.key==="Escape"){event.preventDefault();reset()}
          if(event.key==="Enter" && jump && results.length){event.preventDefault();jump(results[0].number)}
        }}/>
    </label>
    <select value={status} aria-label={name+"筛选"} onChange={event=>setStatus(event.target.value)}>
      {Object.keys(options).map(key=>{
        const count=matching.filter(options[key]).length;
        return <option key={key} value={key} disabled={!count && key!==all && key!==status}>{key} · {count}</option>;
      })}
    </select>
  </div>;
  return {results,controls,active,reset};
}

type BrowserProps={
  episodes:BoardEpisode[]; selected:number; select:(n:number)=>void; disabled:boolean;
  showCandidate:(n:number)=>void; showDirector:()=>void;
};
export function EpisodeNavigator({episodes,selected,select,disabled,showCandidate,showDirector}:BrowserProps){
  const list=useRef<HTMLDivElement>(null);
  const current=episodes.find(e=>e.number===selected);
  const {results,controls,active,reset}=useFilter(episodes,{
    "批次中":e=>!!e.batch,"可预览候选":e=>!!e.batch?.preview,
  },"分集查看",select);
  const index=results.findIndex(e=>e.number===selected);
  // Only scroll the list itself. Loading a checkpoint must leave the page at the cursor.
  useEffect(()=>{
    const parent=list.current;
    if(!parent)return;
    const el=parent.querySelector<HTMLElement>(".active");
    if(!el){parent.scrollTop=0;return}
    const bounds=parent.getBoundingClientRect(), rect=el.getBoundingClientRect();
    if(rect.top<bounds.top||rect.bottom>bounds.bottom)
      parent.scrollTop+=rect.top-bounds.top-(parent.clientHeight-rect.height)/2;
  },[selected,index,results.length]);
  const go=(i:number)=>{
    if(!results[i]||disabled)return;
    select(results[i].number);
  };
  return <fieldset disabled={disabled} className="be-browser" aria-label="分集查看">
    <div className="be-row">
      {controls}
      <span role="status">{results.length} / {episodes.length} 集 · 仅查看，不改变批量勾选</span>
      {active&&<button type="button" className="be-link" onClick={reset}>显示全剧</button>}
    </div>
    <div className="storyboard-episode-tabs" ref={list} aria-label="选择剧集" role="group"
      onKeyDown={event=>{
        const pos=results.findIndex(e=>e.number===Number((event.target as HTMLElement).dataset.number));
        if(pos<0||event.altKey||event.ctrlKey||event.metaKey)return;
        const next=event.key==="ArrowLeft"?pos-1:event.key==="ArrowRight"?pos+1:
          event.key==="Home"?0:event.key==="End"?results.length-1:-1;
        if(!results[next])return;
        event.preventDefault();
        go(next);
        list.current?.querySelectorAll("button")[next]?.focus({preventScroll:true});
      }}>
      {results.map(e=><button type="button" className={e.number===selected?"active":""}
        key={e.number} data-number={e.number} data-status={e.status} aria-pressed={e.number===selected}
        title={label(e)+" · "+e.seconds+" 秒"} onClick={()=>select(e.number)}>
        <strong>{label(e)}</strong>
        <small>{statusText(e)}</small>
      </button>)}
    </div>
    {!results.length&&<p>没有匹配的剧集。可输入集号、标题或范围，如 2、5-8。</p>}
    {current&&<div className="be-current">
      <div><strong title={label(current)}>当前查看 · {label(current)}</strong>
        <span>{index<0?"当前集在筛选结果外 · ":""}{current.seconds} 秒 · {statusText(current)}
          {current.board?.directorSkill && " · "+current.board.directorSkill.name}
        </span></div>
      {current.batch?.preview?<button type="button" className="be-link" onClick={()=>showCandidate(selected)}>
        查看本集候选 · {current.batch.saved}/{current.batch.total} 组</button>:
        <button type="button" className="be-link" onClick={showDirector}>{current.batch?"查看批次进度":"返回导演区"}</button>}
      <div className="be-arrows">
        <button type="button" aria-label="查看上一集" disabled={index<=0} onClick={()=>go(index-1)}><ChevronLeft size={17}/></button>
        <button type="button" aria-label="查看下一集" disabled={index>=results.length-1} onClick={()=>go(index+1)}><ChevronRight size={17}/></button>
      </div>
    </div>}
  </fieldset>;
}

type BatchProps={episodes:BoardEpisode[]; checked:number[]; check:(ns:number[])=>void};
export function BatchEpisodes({episodes,checked,check}:BatchProps){
  const selected=new Set(checked);
  const {results,controls,active,reset}=useFilter(episodes,{
    "已勾选":e=>selected.has(e.number),"待生成":e=>e.pending,
  },"批量选集");
  const hidden=checked.length-results.filter(e=>selected.has(e.number)).length;
  const edited=episodes.filter(e=>selected.has(e.number)&&e.edited);
  return <div className="bd-scope">
    <div className="be-row">
      <strong>批量选集 · {checked.length}/{episodes.length} 集</strong>
      {controls}
      {active?<><button type="button" disabled={!results.length}
        onClick={()=>{check(results.map(e=>e.number));reset()}}>仅选匹配的 {results.length} 集</button>
        <button type="button" onClick={reset}>显示全剧</button></>:<>
        <button type="button" onClick={()=>check(episodes.map(e=>e.number))}>全选</button>
        <button type="button" onClick={()=>check(episodes.filter(e=>e.pending).map(e=>e.number))}>仅选待生成</button>
      </>}
      <button type="button" onClick={()=>check([])}>{active?"清空全部勾选":"清空"}</button>
    </div>
    <div className="bd-episodes">
      {results.map(e=><label className="bd-choice" key={e.number} title={label(e)+" · "+e.status}>
        <input type="checkbox" checked={selected.has(e.number)} onChange={event=>check(event.target.checked?
          [...checked,e.number].sort((a,b)=>a-b):checked.filter(i=>i!==e.number))}/>
        <span>{active?label(e):"第 "+e.number+" 集"}{e.edited?" · 手改":""}</span>
      </label>)}
    </div>
    {!results.length&&<p>没有匹配的剧集。可输入 2、5-8 一次选择多集。</p>}
    <p className="be-summary">批量范围 · {episodeRange(checked)}
      {!!hidden&&<b> · 筛选外仍勾选 {hidden} 集</b>}
      {!!edited.length&&<b> · 含手动修改 {edited.length} 集</b>}</p>
  </div>;
}
