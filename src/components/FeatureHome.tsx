import { projectCode } from "../lib/projectLabel";
import { BoardInbox } from "./BoardInbox";
import { ArrowRight, Clapperboard, ChevronRight, FolderOpen, Image, Play, Plus, Type } from "lucide-react";
import { pages } from "../navigation";
import type { PageId, Project } from "../types";
import "./project-home.css";
import "./feature-home.css";

interface Props {
  navigate: (page: PageId) => void;
  projects: Project[];
  onOpen: (id: string, page: PageId) => void;
  onCreate: () => void;
  loading: boolean;
  error: string | null;
}

const tools: [PageId, string][] = [
  ["source", "导入原文，编写分集剧本"],
  ["storyboard", "选用导演 Skill，按集生成提示词"],
  ["assets", "制作和管理项目参考图"],
  ["prompts", "查看生图和视频创作模板"],
  ["video", "选择分镜和参考素材生成视频"],
  ["export", "按集拼接镜头，导出成片"],
];
const management: PageId[] = ["overview", "tasks", "library"];

function CanvasNodes() {
  return <span className="fh-nodes" aria-hidden="true">
    <svg viewBox="0 0 240 160" fill="none" stroke="currentColor" strokeWidth="2">
      <path d="M16 45 C80 45 58 116 126 116 S160 54 222 54" />
      <path d="M-36 122 C45 122 38 45 81 45 S135 54 222 54" opacity=".35" />
    </svg>
    <span><Type /></span><span><Image /></span><span><Play /></span>
  </span>;
}

export function FeatureHome({ projects, onOpen, navigate, onCreate, loading, error }: Props) {
  const recent = [...projects].sort((a,b) => b.updatedAt.localeCompare(a.updatedAt)).slice(0,3);
  return <div className="ph-shell">
    <main className="ph-inner fh-home">
      <header className="ph-title">
        <h1>首页</h1>
        <div className="ph-actions">
          <button onClick={() => navigate("projects")}><FolderOpen size={18}/>我的项目</button>
          <button className="ph-new" disabled={loading || !!error} onClick={onCreate}>
            <Plus size={19}/>新建项目
          </button>
        </div>
      </header>
      {error && <p role="alert">项目列表读取失败，<button onClick={() => window.location.reload()}>重新连接</button></p>}
      {!loading&&!error&&<BoardInbox projects={projects} onOpen={onOpen}/>}
      <section className="fh-featured" aria-label="快速创作">
        <button className="fh-film" aria-label={pages.film.label} onClick={() => navigate("film")}>
          <strong>{pages.film.label}</strong>
          <span>选定导演分镜后，制作资产和视频</span>
          <span className="fh-start">开始制作 <ArrowRight size={16}/></span>
        </button>
        <button className="fh-director" aria-label={pages.director.label} onClick={() => navigate("director")}>
          <Clapperboard className="fh-slate" strokeWidth={1.1} aria-hidden/>
          <strong>{pages.director.label}</strong>
          <span>从小说到视频，逐步编辑与确认</span>
          <span className="fh-start">进入片场 <ArrowRight size={16}/></span>
        </button>
        <button className="fh-canvas" aria-label={pages.canvas.label} onClick={() => navigate("canvas")}>
          <CanvasNodes/>
          <strong>{pages.canvas.label}</strong>
          <span>连接文本、图片和视频节点</span>
          <span className="fh-start">打开画布 <ArrowRight size={16}/></span>
        </button>
      </section>
      {recent.length>0 && <section aria-labelledby="fh-recent">
        <h2 id="fh-recent">最近项目<button onClick={()=>navigate("projects")}>查看全部 <ChevronRight size={15}/></button></h2>
        <div className="fh-recent">
          {recent.map(p=><button key={p.id} onClick={()=>onOpen(p.id,"overview")} title={p.name}>
            <span><Clapperboard size={22}/><img alt="" src={"/api/projects/"+encodeURIComponent(p.id)+"/cover"}
              onError={e=>e.currentTarget.hidden=true}/></span>
            <span><strong>{p.name}</strong><small>{{text:"文本",script:"剧本",storyboard:"分镜",assets:"资产",video:"视频"}[p.stage]} · {projectCode(p)} · {new Date(p.updatedAt).toLocaleDateString("zh-CN",{month:"numeric",day:"numeric"})} 更新</small></span>
          </button>)}
        </div>
      </section>}
      <section aria-labelledby="fh-tools">
        <h2 id="fh-tools">创作工具</h2>
        <div className="fh-tools">
          {tools.map(([id, description]) => {
            const { label, icon: Icon } = pages[id];
            return <button key={id} className={"fh-tool fh-"+id} onClick={() => navigate(id)} aria-label={label}>
              <span className="fh-icon"><Icon size={23} strokeWidth={1.8}/></span>
              <span><strong>{label}</strong><span className="fh-desc">{description}</span></span>
              <ChevronRight size={17}/>
            </button>;
          })}
        </div>
      </section>
      <section aria-labelledby="fh-manage">
        <h2 id="fh-manage">项目与素材</h2>
        <div className="fh-manage">
          {management.map(id => {
            const { label, icon: Icon } = pages[id];
            return <button key={id} onClick={() => navigate(id)}>
              <Icon size={19} strokeWidth={1.8}/>{label}<ChevronRight size={16}/>
            </button>;
          })}
        </div>
      </section>
    </main>
  </div>;
}
