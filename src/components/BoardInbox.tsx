import { useEffect, useState } from "react";
import { ChevronRight, Clapperboard, RefreshCw } from "lucide-react";
import type { PageId, Project } from "../types";
import { request } from "../lib/api";
import { projectCode, projectMatches } from "../lib/projectLabel";
import "./boardInbox.css";

const labels = {
  compare:"单组对比", paused:"已暂停", running:"生成中", retaking:"重拍中", ready:"待采用",
  review:"回复待核对", check:"需要核对", interrupted:"回执未知", changed:"版本已变化",
  locked:"待确认剧本", take:"重拍待核对", unavailable:"进度读取异常",
};
type Checkpoint = {
  state: Exclude<keyof typeof labels,"unavailable">;
  done: number; total: number; episode: number | null; group: number | null;
  adopted: number; skill:"v8"|"h8"|"a8"|"custom";
} | { state:"unavailable" };
type Inbox = Record<string, Checkpoint>;
type Props = {
  projects:Project[]; query?:string; onOpen:(id:string, page:PageId)=>void;
};

function checkpointLabel(item: Checkpoint) {
  if (item.state==="unavailable") return "请打开项目核对";
  if (item.state==="locked") return "候选进度已保留";
  if (item.state==="interrupted") return "请先核对用量";
  if (item.state==="changed") return "请核对当前版本";
  if (!item.episode) return "全部保存，可审片";
  const prefix=item.state==="take"?"续做位置 · ":item.state==="paused"?"下次从":"";
  return prefix+"第 "+item.episode+" 集第 "+item.group+" 组"+(item.state==="paused"?"继续":"");
}

export function BoardInbox({projects,query="",onOpen}:Props) {
  const [data,setData]=useState<Inbox>({});
  const [expanded,expand]=useState(false);
  const [failed,fail]=useState(false);
  const [refresh,reload]=useState(0);
  const [busy,setBusy]=useState(false);
  useEffect(()=>{
    if (!projects.length) return;
    const controller=new AbortController();
    let live=true;
    const timeout=window.setTimeout(()=>controller.abort(),12000);
    setBusy(true);
    void request<Inbox>("/api/director/board-inbox",{cache:"no-store",signal:controller.signal})
      .then(next=>{if(live){setData(next);fail(false)}})
      .catch(()=>{if(live){setData({});fail(true)}})
      .finally(()=>{window.clearTimeout(timeout);if(live)setBusy(false)});
    return ()=>{live=false;controller.abort();window.clearTimeout(timeout)};
  },[projects,refresh]);

  const matching=projects.filter(p=>data[p.id] && projectMatches(p,query));
  if (!projects.length || (!matching.length&&!failed)) return null;
  const visible=expanded?matching:matching.slice(0,3);
  return <section className="bi-panel" aria-label="分镜候选进度">
    <header>
      <h2><Clapperboard size={17}/>分镜候选版{matching.length>1 && " · "+matching.length}</h2>
      <span>{failed?"暂时无法读取进度":"查看不消耗额度"}</span>
      <button aria-label="刷新分镜进度" title="刷新分镜进度" disabled={busy}
        onClick={()=>reload(n=>n+1)}><RefreshCw size={15}/></button>
    </header>
    {visible.map(p=>{
      const item=data[p.id];
      const available=item.state!=="unavailable";
      const action=item.state==="locked"?"查看剧本":item.state==="ready"?"进入审片":"查看分镜";
      return <button key={p.id} className="bi-item" data-state={item.state}
          onClick={()=>onOpen(p.id,item.state==="locked"?"source":"storyboard")}>
        <span className="bi-name"><strong title={p.name}>{p.name}</strong><small>{projectCode(p)}</small></span>
        <span className="bi-progress">
          {available && <>
            <span>{item.skill==="custom"?"自用 Skill":item.skill.toUpperCase()} · {item.done}/{item.total} 组
              {item.adopted>0&&" · 已采用 "+item.adopted+" 集"}</span>
            <progress max={item.total} value={item.done} aria-label="已保存组数"/>
          </>}
        </span>
        <span className="bi-state"><b>{labels[item.state]}</b><span>{checkpointLabel(item)}</span></span>
        <span className="bi-open">{action}<ChevronRight size={16}/></span>
      </button>;
    })}
    {matching.length>3 && <button className="bi-expand" aria-expanded={expanded}
      onClick={()=>expand(!expanded)}>{expanded?"收起":"查看全部 "+matching.length+" 个候选版"}</button>}
  </section>;
}
