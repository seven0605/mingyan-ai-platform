import { useEffect, useMemo, useState } from "react";
import {
  AudioLines, ChevronLeft, ChevronRight, Download, Film, FolderOpen, ImageOff, Images,
  LoaderCircle, Play, RefreshCw, Search, X,
} from "lucide-react";
import { request } from "../lib/api";
import type { Project, PageId } from "../types";
import { Modal } from "./Modal";
import "./media-library.css";

const labels = {
  character: "角色", scene: "场景", prop: "物品", voice: "配音", clip: "视频片段", export: "成片",
};
type Kind = keyof typeof labels;
type Filter = Kind | "all" | "missing";
type Item = {
  key: string; kind: Kind; title: string; detail: string; bytes: number; primary: boolean; date: string;
};
type Index = { projectId: string; items: Item[]; warnings: string[] };
type Props = { project: Project; choose: () => void; navigate: (page: PageId) => void };
const filters: Record<Filter, string> = { all: "全部", ...labels, missing: "文件缺失" };
const perPage = 24;

function timestamp(date: string) {
  const value = Date.parse(date);
  return isNaN(value) ? "" : new Date(value).toLocaleString("zh-CN", {
    month:"2-digit", day:"2-digit", hour:"2-digit", minute:"2-digit", hour12:false,
  });
}

function fileSize(size: number) {
  if (!size) return "文件缺失";
  if (size < 1024) return size + " B";
  if (size < 1048576) return Math.ceil(size / 1024) + " KB";
  return (size / 1048576).toFixed(1) + " MB";
}

function Card({ item, url, open }: { item: Item; url: string; open: () => void }) {
  const [fallback, setFallback] = useState(false);
  const movie = item.kind === "clip" || item.kind === "export";
  return <button className="ml-card" onClick={open} aria-label={"查看" + labels[item.kind] + " " + item.title + " " + item.detail}>
    <span className={"ml-frame ml-" + item.kind}>
      {!item.bytes ? <ImageOff size={32}/> :
        item.kind === "voice" ? <AudioLines size={46}/> :
        fallback ? (movie ? <Film size={36}/> : <Images size={36}/>) :
          <img alt="" decoding="async" loading="lazy" src={url+"?thumbnail=true"} onError={()=>setFallback(true)}/>}
      {movie && item.bytes>0 && <span className="ml-play"><Play size={18} fill="currentColor"/></span>}
      <span className="ml-badge">{labels[item.kind]}</span>
      {item.primary && <span className="ml-main">{item.key.startsWith("master-") ? "当前母版" : "主参考图"}</span>}
    </span>
    <span className="ml-meta">
      <strong title={item.title}>{item.title}</strong>
      {movie && item.date && <time dateTime={item.date}>{timestamp(item.date)}</time>}
      <span><span>{item.detail}</span><small className={item.bytes ? "" : "ml-warn"}>{fileSize(item.bytes)}</small></span>
    </span>
  </button>;
}

function Preview({ item, url, position, total, move, close }: {
  item:Item; url:string; position:number; total:number; move:(delta:number)=>void; close:()=>void;
}) {
  const [failed, setFailed] = useState(false);
  const error = () => setFailed(true);
  const movie = item.kind === "clip" || item.kind === "export";
  return <Modal className="ml-preview" aria-labelledby="ml-title" dismissOutside="backdrop" onDismiss={close}>
    <header>
      <div><span>{labels[item.kind]} · {position+1} / {total}</span><h2 id="ml-title">{item.title}</h2></div>
      <button aria-label="关闭素材预览" onClick={close}><X size={20}/></button>
    </header>
    <div className="ml-player">
      {!item.bytes || failed ? <p role="alert">{item.bytes ? "无法预览此文件，请关闭后刷新素材库。" : "本地文件缺失。可从备份恢复后刷新，或回到对应工作台处理。"}</p> :
        item.kind === "voice" ? <audio src={url} controls preload="metadata" onError={error}/> :
          movie ? <video src={url} controls preload="metadata" playsInline onError={error}/> :
            <img src={url} alt={item.title} onError={error}/>}
    </div>
    <p className="ml-info">{item.detail}{timestamp(item.date) && " · "+new Date(item.date).toLocaleString("zh-CN")} · {fileSize(item.bytes)}</p>
    <footer>
      <button disabled={position===0} onClick={()=>move(-1)}><ChevronLeft size={16}/>上一项</button>
      <button disabled={position+1===total} onClick={()=>move(1)}>下一项<ChevronRight size={16}/></button>
      {item.bytes>0 && !failed && <a href={url+"?download=true"} download><Download size={16}/>下载</a>}
    </footer>
  </Modal>;
}

export default function MediaLibrary({project, choose, navigate}:Props) {
  const [version, setVersion] = useState(0);
  const [index, setIndex] = useState<Index>();
  const [error, setError] = useState("");
  const [query, setQuery] = useState("");
  const [kind, setKind] = useState<Filter>("all");
  const [page, setPage] = useState(0);
  const [preview, setPreview] = useState<number>();
  const path = "/api/projects/"+encodeURIComponent(project.id)+"/media-library";
  useEffect(()=>{
    const controller = new AbortController();
    request<Index>(path, {signal:controller.signal,cache:"no-store"}).then(data=>{
      if (controller.signal.aborted) return;
      if (data.projectId!==project.id) throw new Error("项目已切换，请重新选择。");
      setIndex(data);
    }).catch(reason=>{if (!controller.signal.aborted) setError(reason.message || "无法读取本地素材");});
    return ()=>controller.abort();
  },[path, project.id, version]);

  const reload = () => {
    setIndex(undefined); setError(""); setPreview(undefined); setPage(0); setVersion(v=>v+1);
  };
  const counts = useMemo(()=>{
    const map = new Map<Filter,number>();
    for (const item of index?.items ?? []) {
      map.set(item.kind, (map.get(item.kind) ?? 0)+1);
      if (!item.bytes) map.set("missing",(map.get("missing")??0)+1);
    }
    map.set("all", index?.items.length ?? 0);
    return map;
  },[index]);
  const results = useMemo(()=>{
    const term = query.trim().toLowerCase();
    return (index?.items ?? []).filter(item=>
      (kind==="all" || (kind==="missing" ? !item.bytes : item.kind===kind)) &&
      [item.title,item.detail,labels[item.kind]].some(text=>text.toLowerCase().includes(term))
    );
  },[index,kind,query]);
  const start = page*perPage, totalPages = Math.ceil(results.length/perPage);
  const active = preview===undefined ? undefined : results[preview];
  const turnPage = (delta:number) => {
    setPage(page+delta);
    requestAnimationFrame(()=>{
      const first = document.querySelector<HTMLButtonElement>(".ml-card");
      first?.focus({preventScroll:true});
      first?.scrollIntoView({block:"start"});
    });
  };
  const url = (item:Item)=>path+"/"+encodeURIComponent(item.key);
  return <main className="ml-page">
    <header>
      <div><h1>素材库</h1><p>{project.name} · 本机项目</p></div>
      <div className="ml-tools">
        <button onClick={choose}><FolderOpen size={17}/>切换项目</button>
        <button onClick={reload} disabled={!index&&!error}><RefreshCw size={16}/>刷新</button>
      </div>
    </header>
    {error ? <p className="ml-empty" role="alert">{error}</p> :
      !index ? <div className="ml-empty" role="status"><LoaderCircle className="spinning"/>正在读取本机素材…</div> : <>
        {!!index.warnings.length && <p className="ml-warn" role="alert">{index.warnings.join("、")}的部分记录无法读取，请核对本机数据或备份。</p>}
        <div className="ml-bar">
          <div className="ml-filters" role="group" aria-label="素材分类">
            {(Object.keys(filters) as Filter[]).map(id=>id==="missing"&&!counts.get(id)&&kind!==id ? null :
              <button key={id} aria-pressed={kind===id} onClick={()=>{setKind(id);setPage(0)}}>
                {filters[id]} <span>{counts.get(id)??0}</span>
              </button>)}
          </div>
          <div className="ml-search">
            <Search size={17}/><input type="search" placeholder="搜索名称、状态或台词" aria-label="搜索素材"
              value={query} onChange={e=>{setQuery(e.target.value);setPage(0)}}/>
          </div>
        </div>
        {!index.items.length ? <section className="ml-empty">
          <Images size={36}/><h2>项目里还没有素材</h2>
          <p>制作资产图、录制配音、生成视频或导出成片后，可以在这里查看和下载。</p>
          <button onClick={()=>navigate("director")}>进入导演模式<ChevronRight size={16}/></button>
        </section> : !results.length ? <div className="ml-empty" role="status">
          没有匹配的素材<button onClick={()=>{setQuery("");setKind("all");setPage(0)}}>查看全部</button>
        </div> : <>
          <section className="ml-cards" aria-label="本机素材">
            {results.slice(start,start+perPage).map((item,i)=>
              <Card key={item.key} item={item} url={url(item)} open={()=>setPreview(start+i)}/>)}
          </section>
          {totalPages>1 && <nav className="ml-pager" aria-label="素材分页">
            <button disabled={!page} onClick={()=>turnPage(-1)}>上一页</button>
            <span>{page+1} / {totalPages}</span>
            <button disabled={page+1===totalPages} onClick={()=>turnPage(1)}>下一页</button>
          </nav>}
        </>}
        {active && preview!==undefined && <Preview key={active.key} item={active} url={url(active)} position={preview}
          total={results.length} close={()=>setPreview(undefined)} move={delta=>setPreview(preview+delta)}/>}
      </>}
  </main>;
}
