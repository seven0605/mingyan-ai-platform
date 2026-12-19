import { useEffect, useState } from "react";
import { titleOnly } from "../lib/boardEpisodes";
import { History, X } from "lucide-react";
import type { Storyboard } from "../types";
import { listStoryboardRevisions, restoreStoryboardRevision, readStoryboardRevision } from "../lib/api";
import { Modal } from "./Modal";
import { BoardComparison } from "./BoardComparison";
import "./storyboardHistory.css";

export interface StoryboardRevision {
  id:string; label:string; createdAt:string; groupCount:number; episodes:number[];
  emptyEpisodes:number[]; incompatibleEpisodes:number[]; unreadable?:boolean;
  revisionVersion:string; screenplayUpdatedAt:string;
}
type Props = {
  boards:Storyboard[]; reserved:number[]; projectId:string; selectedEpisode:number;
  screenplayUpdatedAt:string; storyboardUpdatedAt:string; disabled:boolean;
  busy:(active:boolean)=>void; changed:(boards:Storyboard[], episode?:number)=>void;
};

type Preview = {revision:StoryboardRevision; episode:number};
type Snapshot = Awaited<ReturnType<typeof readStoryboardRevision>>;

const numbers=(list:number[])=>"第 "+list.join("、")+" 集";

export function StoryboardHistory({boards,reserved,projectId,selectedEpisode,screenplayUpdatedAt,storyboardUpdatedAt,disabled,busy,changed}:Props) {
  const [entries,setEntries] = useState<StoryboardRevision[]>();
  const [working,setWorking] = useState(false);
  const [message,setMessage] = useState("");
  const [filter,setFilter] = useState(0);
  const [view,setView] = useState<Preview>();
  const [detail,setDetail] = useState<Snapshot>();
  const [loading,setLoading] = useState(false);
  const open=!!entries;
  useEffect(()=>{
    if(!open)return;
    let active=true;
    setLoading(true);
    listStoryboardRevisions(projectId).then(next=>{if(active)setEntries(next)})
      .catch(()=>{if(active){setEntries(undefined);setMessage("读取分镜历史失败，请重试。")}})
      .finally(()=>{if(active)setLoading(false)});
    return ()=>{active=false};
  },[open,projectId,boards]);

  useEffect(()=>{
    if(!view)return;
    const controller=new AbortController();
    const {revision,episode}=view;
    readStoryboardRevision(projectId,revision.id,episode,controller.signal).then(result=>{
      if(controller.signal.aborted)return;
      if(result.episodeNumber!==episode || result.revisionVersion!==revision.revisionVersion ||
         (result.board && (result.board.projectId!==projectId || result.board.episodeNumber!==episode))){
        throw Error("历史分镜已变化，请关闭后重新读取。");
      }
      setDetail(result);
    }).catch(e=>{if(!controller.signal.aborted)setMessage(e instanceof Error?e.message:"历史预览读取失败。")});
    return ()=>controller.abort();
  },[projectId,view]);

  function preview(next?:Preview){
    if(working)return;
    setDetail(undefined);
    setMessage("");
    setView(next);
  }

  function reason(r:StoryboardRevision,scope:number[]){
    if(r.unreadable)return "历史记录不完整，原记录已保留";
    if(r.screenplayUpdatedAt!==screenplayUpdatedAt || scope.some(n=>r.incompatibleEpisodes.includes(n)))
      return "涉及另一版剧本，只可查看";
    if(scope.some(n=>reserved.includes(n)))return "含待处理候选集，暂不可恢复";
    if(scope.every(n=>r.emptyEpisodes.includes(n)&&!boards.some(b=>b.episodeNumber===n)))return "当前与历史均无分镜";
    return "";
  }

  async function restore(r:StoryboardRevision,episodeNumber?:number) {
    const scope=episodeNumber?[episodeNumber]:r.episodes;
    if(working||disabled||reason(r,scope))return;
    const empty=scope.filter(n=>r.emptyEpisodes.includes(n));
    const edited=boards.filter(b=>scope.includes(b.episodeNumber)&&b.manuallyEdited).map(b=>b.episodeNumber);
    const decision=[(episodeNumber?"仅恢复":"恢复")+numbers(scope)+"的整集分镜？",
      r.label+" · "+new Date(r.createdAt).toLocaleString(),
      empty.length?"历史中"+numbers(empty)+"没有分镜，恢复后将清空这些集的分镜。":"",
      edited.length?numbers(edited)+"有手动修改。":"",
      "会先备份这些集的当前分镜，其他集保持不变。"].filter(Boolean).join("\n");
    if(!window.confirm(decision))return;
    busy(true);setWorking(true);setMessage("");
    try {
      const expectedBoardVersions=Object.fromEntries(boards.map(b=>[b.episodeNumber,b.contentVersion]));
      const result=await restoreStoryboardRevision(projectId,r.id,{
        screenplayUpdatedAt,storyboardUpdatedAt,expectedBoardVersions,episodeNumber,
        expectedRevisionVersion:r.revisionVersion,
      });
      setView(undefined);setDetail(undefined);
      changed(result.boards,episodeNumber);
      setMessage("已恢复历史版本 · "+numbers(scope)+"。切换前的分镜已备份。");
    } catch(e){setMessage(e instanceof Error?e.message:"恢复未完成，请重新核对。")}
    finally{setWorking(false);busy(false)}
  }

  const options=Array.from(new Set(entries?.flatMap(r=>r.episodes))).sort((a,b)=>a-b);
  const rows=entries?.filter(r=>!filter||r.episodes.includes(filter))??[];
  const current=view && boards.find(b=>b.episodeNumber===view.episode);
  const blocked=view && reason(view.revision,[view.episode]);
  return <>
    <button className="button secondary compact" disabled={disabled||working} onClick={()=>{
      setEntries(entries?undefined:[]);setMessage("");setFilter(0);
    }}><History size={14}/>{entries?"收起历史":"分镜历史与恢复"}</button>
    {message&&!view&&<p role="status">{message}</p>}
    {entries&&<section className="bh-list" aria-label="分镜历史">
      {!!entries.length&&<header>
        <strong>历史记录 · {rows.length} 条</strong>
        <select aria-label="按集筛选历史" value={filter} disabled={working} onChange={e=>setFilter(+e.target.value)}>
          <option value={0}>全部剧集</option>
          {options.map(n=><option key={n} value={n}>第 {n} 集</option>)}
        </select>
        <span>{filter?"当前只恢复第 "+filter+" 集，其余集不变。":"多集版本可先对比，再单独恢复一集。"}</span>
      </header>}
      <div className="bd-versions" aria-busy={loading}>{rows.length?rows.map(r=>{
        const scope=filter?[filter]:r.episodes;
        const block=reason(r,scope);
        const empty=scope.filter(n=>r.emptyEpisodes.includes(n));
        const first=filter||(r.episodes.includes(selectedEpisode)?selectedEpisode:r.episodes[0]);
        return <div key={r.id}>
          <span><strong>{r.label}</strong> · {new Date(r.createdAt).toLocaleString()}
            {!r.unreadable&&<small>{numbers(r.episodes)} · 共 {r.groupCount} 组</small>}
            {!!empty.length&&<small className="bh-warning">恢复将清空{numbers(empty)}的分镜</small>}
            {block&&<small>{block}</small>}
          </span>
          {!r.unreadable&&<button className="button secondary compact" disabled={disabled||working||loading}
            onClick={()=>preview({revision:r,episode:first})}>对比当前版</button>}
          {!block&&<button className="button secondary compact" disabled={disabled||working||loading}
            onClick={()=>void restore(r,filter||undefined)}>{filter?"仅恢复第 "+filter+" 集":"恢复此版本"}</button>}
        </div>
      }):loading?"正在读取…":"暂无分镜历史"}</div>
    </section>}
    {view&&<Modal className="bh-dialog" aria-labelledby="bh-title" initialFocus=".bh-close"
      onDismiss={()=>preview()} dismissOutside={!working}>
      <header>
        <div><h2 id="bh-title">对比历史分镜</h2><p>{view.revision.label} · {new Date(view.revision.createdAt).toLocaleString()}</p></div>
        <button className="button secondary compact bh-close" aria-label="关闭历史对比" disabled={working}
          onClick={()=>preview()}><X size={16}/></button>
      </header>
      <div className="bh-controls">
        <select aria-label="对比剧集" value={view.episode} disabled={working} onChange={e=>preview({...view,episode:+e.target.value})}>
          {view.revision.episodes.map(n=><option key={n} value={n}>第 {n} 集{view.revision.emptyEpisodes.includes(n)?" · 无分镜":""}</option>)}
        </select>
        <span>{titleOnly(view.episode, current?.episodeTitle || detail?.board?.episodeTitle)}</span>
        {current?.manuallyEdited&&<span className="bh-warning">当前版有手动修改</span>}
      </div>
      {detail?<BoardComparison key={view.episode} current={current} archived={detail.board}/>:
        !message&&<p role="status">正在读取第 {view.episode} 集分镜…</p>}
      {message&&<p role="alert" className="bh-warning">{message}</p>}
      <footer>
        <span className={blocked||detail?.board===null?"bh-warning":""}>
          {blocked || (detail?.board===null?"该版本没有本集分镜，恢复后将清空本集。":"恢复涉及本集全部镜头，切换前会自动备份。")}
        </span>
        <button className="button primary compact" disabled={!detail||!!blocked||working||disabled}
          onClick={()=>void restore(view.revision,view.episode)}>{working?"正在恢复…":"仅恢复第 "+view.episode+" 集"}</button>
      </footer>
    </Modal>}
  </>;
}
