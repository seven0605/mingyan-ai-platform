import { BoardInbox } from "./BoardInbox";
import { projectCode, projectMatches } from "../lib/projectLabel";
import { Modal } from "./Modal";
import { useEffect, useRef, useState, useMemo } from "react";
import { ArrowDownWideNarrow, ChevronDown, Clapperboard, FolderOpen, LayoutGrid, List,
  MoreHorizontal, Plus, RefreshCw, ChevronLeft, ChevronRight, Search, Trash2, Undo2, X } from "lucide-react";
import type { Project, PageId, ProjectStage } from "../types";
import { listDeletedProjects, request } from "../lib/api";
import { pages, projectTools } from "../navigation";
import "./project-home.css";
import { stages as directorStages } from "./directorData";
import "./director.css";

interface Props {
  projects: Project[];
  loading: boolean;
  error: string | null;
  destination: PageId;
  refresh: () => Promise<void>;
  refreshing: boolean;
  onOpen: (id: string, page: PageId) => void;
  onCreate: () => void;
  onDelete: (id: string) => Promise<void>;
  onRestore: (id: string) => Promise<void>;
}

const stages: Record<ProjectStage, string> = {
  text: "文本", script: "剧本", storyboard: "分镜", assets: "资产", video: "视频",
};
const stamp = new Intl.DateTimeFormat("zh-CN", {
  year:"numeric",month:"2-digit",day:"2-digit",hour:"2-digit",minute:"2-digit",hour12:false
});

const pageSize = 12;
type Checkpoint = { current:number; started:boolean; recheck:boolean };
type Progress = Record<string, Checkpoint | null>;

function useDirectorProgress(ids: string[], projects: Project[]) {
  const [result, setResult] = useState<{key:string; records:Progress}>();
  const key = ids.join(",");
  useEffect(() => {
    if (!key) { setResult(undefined); return; }
    const controller = new AbortController();
    let live = true;
    const timeout = window.setTimeout(() => controller.abort(), 15000);
    const search = new URLSearchParams();
    for (const id of key.split(",")) search.append("ids", id);
    void request<Progress>("/api/director/progress?" + search, {cache:"no-store", signal:controller.signal})
      .then(records => { if (live) setResult({key, records}); })
      .catch(() => { if (live) setResult({key, records:{}}); })
      .finally(() => window.clearTimeout(timeout));
    return () => { live = false; controller.abort(); window.clearTimeout(timeout); };
  }, [key, projects]);
  return result?.key === key ? result.records : undefined;
}

function ProgressLine({state, id}:{state: Checkpoint | null | undefined; id:string}) {
  if (!state) return <span className="ph-next" id={id}>
    {state === null ? "进度暂不可用" : "正在读取进度…"}
  </span>;
  const title = directorStages[state.current]?.title;
  return <span className="ph-next" id={id}>
    <span>{state.recheck ? "复核" : ""}{title}</span>
    <span className="ph-meter" aria-hidden="true">
      {directorStages.map((s,i)=><i key={s.title} className={i<state.current ? "done" : i===state.current ? "now" : ""}/>)}
    </span>
  </span>;
}

function HomeCard({project, onOpen, destination, confirmDelete, progress}: Pick<Props,"onOpen"|"destination"> & {
  project: Project;
  confirmDelete: (project: Project) => void;
  progress?: Checkpoint | null;
}) {
  const more = useRef<HTMLButtonElement>(null);
  const popup = useRef<HTMLDivElement>(null);
  const [menu,setMenu] = useState(false);
  const [placement,setPlacement] = useState({above:true, space:380, offset:0});
  const [loaded,setLoaded] = useState(false);
  const hue = parseInt(project.id.slice(0, 4),16) % 360;
  const directing = destination === "director";
  const description = "ph-progress-" + project.id;
  return <article className={directing ? "ph-card ph-directing" : "ph-card"} onBlur={e=>{
    if(!e.currentTarget.contains(e.relatedTarget))setMenu(false);
  }} onKeyDown={e=>{
    if(!menu) return;
    if(e.key==="Escape"){setMenu(false); more.current?.focus(); return}
    const actions=Array.from(popup.current?.querySelectorAll("button")??[]);
    if(!actions.length || !["ArrowDown","ArrowUp","Home","End"].includes(e.key)) return;
    e.preventDefault();
    const current=actions.indexOf(document.activeElement as HTMLButtonElement);
    const index=e.key==="Home"?0:e.key==="End"?actions.length-1:
      e.key==="ArrowDown"?(current+1)%actions.length:current<=0?actions.length-1:current-1;
    actions[index].focus();
  }}>
    <button className="ph-open" onClick={()=>onOpen(project.id,destination)} title={project.name}
      aria-describedby={directing ? description : undefined} aria-label={"打开项目 "+project.name+" "+projectCode(project)}>
      <span className="ph-cover" style={{background:"linear-gradient(130deg,hsl("+hue+" 38% 29%),#171826)"}}>
        <Clapperboard size={34} strokeWidth={1.4}/>
        <img className={loaded?"is-ready":""} alt="" loading="lazy" decoding="async"
          src={"/api/projects/"+encodeURIComponent(project.id)+"/cover"}
          onLoad={()=>setLoaded(true)} onError={()=>setLoaded(false)}/>
        <span className="ph-code">{projectCode(project)}</span>
        <span className="ph-stage">{directing && progress
          ? progress.started ? "第 " + (progress.current + 1) + " 步" : "未开始"
          : stages[project.stage]}</span>
      </span>
      <span className="ph-meta">
        <strong>{project.name}</strong>
        {directing && <ProgressLine state={progress} id={description}/>}
        <time dateTime={project.updatedAt}>{stamp.format(new Date(project.updatedAt))} 更新</time>
      </span>
    </button>
    <button ref={more} aria-expanded={menu} className="ph-more" onClick={event=>{
      const rect = event.currentTarget.getBoundingClientRect();
      const below = window.innerHeight - rect.bottom;
      const card = event.currentTarget.parentElement!.getBoundingClientRect();
      const above = rect.top >= below;
      setPlacement({above, space:Math.max(rect.top,below)-14,
        offset:(above ? card.bottom-rect.top : rect.bottom-card.top) + 5});
      event.currentTarget.focus({preventScroll:true});
      setMenu(!menu);
    }}
      aria-label={project.name+" "+projectCode(project)+" 的更多操作"}><MoreHorizontal size={20}/></button>
    {menu&&<div ref={popup} role="group" className={"ph-pop "+(placement.above?"ph-up":"ph-down")}
      style={{maxHeight:placement.space, [placement.above ? "bottom" : "top"]:placement.offset}} aria-label="项目操作">
      {projectTools.map(page=><button key={page} onClick={()=>onOpen(project.id,page)}>{pages[page].label}</button>)}
      <button className="ph-delete" onClick={()=>{
        more.current?.focus({preventScroll:true});
        setMenu(false);
        confirmDelete(project);
      }}><Trash2 size={15}/>删除项目</button>
    </div>}
  </article>;
}

function TrashDialog({item, onDelete, onRestore, onClose}: Pick<Props,"onDelete"|"onRestore"> & {
  item: Project | "bin";
  onClose: () => void;
}) {
  const [entries, setEntries] = useState<Project[] | null>(null);
  const [busy, setBusy] = useState("");
  const [failure, setFailure] = useState("");
  useEffect(() => {
    let active = true;
    if (item === "bin") {
      listDeletedProjects().then(items => {
        if (active) setEntries(items);
      }).catch(error => {
        if (active) setFailure(error instanceof Error ? error.message : "读取回收站失败");
      });
    }
    return () => {
      active = false;
    };
  }, [item]);

  async function submit(id: string) {
    if (busy) return;
    setBusy(id);
    setFailure("");
    try {
      if (item === "bin") {
        await onRestore(id);
        setEntries(items => items?.filter(project => project.id !== id) ?? []);
      } else {
        await onDelete(id);
        onClose();
      }
    } catch (error) {
      setFailure(error instanceof Error ? error.message : "操作失败，请重试");
    } finally {
      setBusy("");
    }
  }

  return <Modal className="ph-dialog" aria-labelledby="ph-dialog-title" dismissOutside={false}
    onDismiss={()=>{ if(!busy) onClose(); }}>
    {item === "bin" ? <>
      <header>
        <h2 id="ph-dialog-title">回收站</h2>
        <button aria-label="关闭回收站" disabled={!!busy} onClick={onClose}><X size={19}/></button>
      </header>
      {!entries && !failure && <p role="status">正在读取回收站…</p>}
      {entries?.length === 0 && <p role="status">回收站为空</p>}
      {entries?.map(project => <div className="ph-trash-row" key={project.id}>
        <div><strong>{project.name} · {projectCode(project)}</strong>
          <time dateTime={project.updatedAt}>{stamp.format(new Date(project.updatedAt))} 更新</time>
        </div>
        <button disabled={!!busy} onClick={()=>submit(project.id)}>
          <Undo2 size={15}/>{busy === project.id ? "恢复中…" : "恢复"}
        </button>
      </div>)}
    </> : <>
      <h2 id="ph-dialog-title">删除项目「{item.name}」{projectCode(item)}？</h2>
      <p>项目将移入回收站，素材、成片和任务记录都会保留，可随时恢复。</p>
    </>}
    {failure && <p className="ph-failure" role="alert">{failure}</p>}
    {item !== "bin" && <footer>
      <button disabled={!!busy} onClick={onClose}>取消</button>
      <button className="ph-confirm" disabled={!!busy} onClick={()=>submit(item.id)}>
        {busy ? "删除中…" : "删除项目"}
      </button>
    </footer>}
  </Modal>;
}

export function ProjectHome({projects, loading, error, onOpen, onCreate, onDelete, onRestore, destination, refresh, refreshing}:Props){
  const [trash, setTrash] = useState<Project | "bin" | null>(null);
  const [query,setQuery]=useState("");
  const search=useRef<HTMLInputElement>(null);
  const [notice,setNotice]=useState("");
  async function remove(id:string) {
    await onDelete(id);
    setNotice("已移入回收站，可在回收站中恢复。");
    requestAnimationFrame(()=>search.current?.focus({preventScroll:true}));
  }
  async function restore(id:string) {
    await onRestore(id);
    setNotice("项目已恢复。");
  }
  const [page,setPage]=useState(0);
  const [order,setOrder]=useState("recent");
  const [list,setList]=useState(false);
  const text=query.trim().toLocaleLowerCase();
  const results=useMemo(()=>projects.filter(p=>projectMatches(p,text)).sort((a,b)=>
    order==="name"?a.name.localeCompare(b.name,"zh-CN"):
    order==="created"?b.createdAt.localeCompare(a.createdAt):b.updatedAt.localeCompare(a.updatedAt)),[projects, text, order]);
  const total = Math.ceil(results.length / pageSize);
  const index = Math.max(0, Math.min(page, total-1));
  const visible = results.slice(index * pageSize, (index+1) * pageSize);
  const progress = useDirectorProgress(destination === "director" ? visible.map(p => p.id) : [], projects);
  const heading = useRef<HTMLHeadingElement>(null);
  const failed = progress && visible.some(p => !progress[p.id]);
  function showPage(next:number) {
    setPage(next);
    requestAnimationFrame(() => {
      heading.current?.focus({preventScroll:true});
      heading.current?.scrollIntoView({block:"start"});
    });
  }
  function filter(value:string) {
    setPage(0);
    setQuery(value);
  }
  const picking = destination !== "projects";
  return <div className="ph-shell">
    <main className="ph-inner">
      <header className="ph-title">
        <h1>{pages[destination].label}</h1>
        <div className="ph-actions">
          <button className="ph-new" onClick={onCreate} disabled={loading||!!error}><Plus size={19}/>新建项目</button>
        </div>
      </header>
      {destination === "director" && <section className="dr-intro" aria-label="导演模式制作流程">
        <p>新建项目，或选择已有项目继续制作。每一步都可以修改，确认后再继续。</p>
        <ol>{directorStages.map(({title,Icon}) => <li key={title}><Icon size={21}/>{title}</li>)}</ol>
      </section>}
      {destination === "library" && <p className="ph-library-hint">
        选择项目，查看本机保存的参考图、配音、视频片段和成片。
      </p>}
      <section aria-label="我的项目">
        <div className="ph-tools">
          <div className="ph-heading">
            <h2 ref={heading} tabIndex={-1}>{picking ? "选择项目" : "全部项目"} {!loading&&!error&&<span>{results.length}</span>}</h2>
            <button onClick={()=>setTrash("bin")}><Trash2 size={15}/>回收站</button>
            <button className="ph-reload" disabled={refreshing} onClick={()=>void refresh()} aria-label="刷新项目" title="刷新项目">
              <RefreshCw size={15}/>
            </button>
          </div>
          <div className="ph-controls">
            <label className="ph-find"><Search size={16}/>
              <input ref={search} type="text" aria-label="搜索项目" value={query} onChange={e=>filter(e.target.value)} placeholder="项目名或编号"/>
              {query&&<button aria-label="清空搜索" onClick={()=>filter("")}><X size={15}/></button>}
            </label>
            <label className="ph-order"><ArrowDownWideNarrow size={17}/>
              <select aria-label="项目排序" value={order} onChange={e=>{setOrder(e.target.value);setPage(0)}}>
                <option value="recent">最近更新</option><option value="created">最近创建</option><option value="name">项目名称</option>
              </select><ChevronDown size={13}/>
            </label>
            <div className="ph-mode">
              <button aria-pressed={!list} title="网格视图" aria-label="网格视图" onClick={()=>setList(false)}><LayoutGrid size={17}/></button>
              <button aria-pressed={list} title="列表视图" aria-label="列表视图" onClick={()=>setList(true)}><List size={18}/></button>
            </div>
          </div>
        </div>
        {!loading&&!error&&["projects","director","storyboard","film"].includes(destination) &&
          <BoardInbox projects={projects} query={text} onOpen={onOpen}/>}
        {notice && <div className="ph-update" role="status">{notice}
          <button aria-label="关闭提示" onClick={()=>setNotice("")}><X size={16}/></button>
        </div>}
        {failed && !error && <p className="ph-retry" role="status">
          部分项目进度暂时无法读取，可打开项目核对。<button disabled={refreshing} onClick={()=>void refresh()}>重新读取</button>
        </p>}
        {error?<div className="ph-empty" role="alert">项目列表读取失败，{error}<button disabled={refreshing} onClick={()=>void refresh()}>重新连接</button></div>:
          loading?<div className="ph-empty" role="status">正在读取项目…</div>:
          !results.length?<div className="ph-empty"><FolderOpen size={36} strokeWidth={1.5}/>
            {text?<>没有匹配的项目<button onClick={()=>filter("")}>查看全部</button></>:
              <>还没有项目<button onClick={onCreate}>创建第一个项目</button></>}
          </div>:
          <div className={list?"ph-projects ph-list":"ph-projects"}>
            {visible.map(project=><HomeCard key={project.id} project={project} destination={picking ? destination : "film"}
              progress={progress ? progress[project.id] ?? null : undefined} onOpen={onOpen} confirmDelete={setTrash}/>)}
          </div>}
        {!loading && !error && total>1 && <nav className="ph-pages" aria-label="项目翻页">
          <button onClick={()=>showPage(index-1)} disabled={index===0}><ChevronLeft size={16}/>上一页</button>
          <span aria-live="polite">第 {index+1} / {total} 页</span>
          <button onClick={()=>showPage(index+1)} disabled={index+1>=total}>下一页<ChevronRight size={16}/></button>
        </nav>}
      </section>
    </main>
    {trash && <TrashDialog item={trash} onDelete={remove} onRestore={restore} onClose={()=>setTrash(null)}/>}
  </div>;
}
