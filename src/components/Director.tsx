import type {DirectorHold} from "../lib/directorReturn";
import { useEffect, useRef, useState, type RefObject } from "react";
import { ArrowLeft, ArrowRight, Check, FolderOpen, Plus, NotebookPen, LockKeyhole } from "lucide-react";
import type { OpenEpisode, PageId, Project, ProjectStage } from "../types";
import type { Capabilities } from "../lib/api";
import { useEditorGuard } from "./EditorGuard";
import type { LeaveGuard } from "../hooks/useNavigation";
import { SourceEditor } from "./SourceEditor";
import { StoryboardWorkspace, type BoardNext } from "./StoryboardWorkspace";
import { AssetWorkspace } from "./AssetWorkspace";
import { VideoWorkspace } from "./VideoWorkspace";
import { DirectorAudio, TrackList } from "./DirectorAudio";
import { readReview, saveReview, stages, type Review, type Change } from "./directorData";

type Props = {
  openEpisode:OpenEpisode; initialEpisode?:number;
  guard:RefObject<LeaveGuard|null>; refreshProjects:()=>Promise<void>;
  project: Project; models?:Capabilities | null; choose:()=>void; onCreate:()=>void;
  navigate:(page:PageId)=>void; updateStage:(stage:ProjectStage)=>Promise<void>;
};
export default function Director({openEpisode,initialEpisode,guard,project,models,choose,onCreate,navigate,updateStage,refreshProjects}:Props) {
  const [review,setReview]=useState<Review>();
  const [step,setStep]=useState(0);
  const [heldVideo,setHeldVideo]=useState<DirectorHold>();
  const [boardNext,setBoardNext]=useState<BoardNext>();
  const partial=step===2 && boardNext && (boardNext.setup || boardNext.pending || boardNext.missing>0) ? boardNext : undefined;
  const setup=partial?.setup;
  const setupLabel=setup==="brief"?"查看本批要求":setup==="quote"?"核对生成预估":"查看导入内容";
  const setupHint=setup==="brief"?"选好剧集后可预估本批请求数。":setup==="quote"?"请先核对范围和费用，尚未开始生成。":"请核对并保存自用 Skill。";
  function continueBoards(){
    if(setup){
      const target=host.current?.querySelector<HTMLElement>('[data-board-setup="'+setup+'"]');
      if(target instanceof HTMLDetailsElement)target.open=true;
      target?.scrollIntoView({block:"center"});
      return;
    }
    if(partial?.saved)openEpisode("assets",partial.saved);
    else host.current?.querySelector(".board-ai")?.scrollIntoView({block:"start"});
  }
  const [note,setNote]=useState("");
  const [error,setError]=useState("");
  const [busy,setBusy]=useState(false);
  const [previewOpen,setPreviewOpen]=useState(false);
  const lock=useRef(false);
  const host=useRef<HTMLDivElement>(null);
  const {id}=project;
  const backend=models?.backend.activeBackend ?? "api";
  const dirty=note !== (review?.steps[step]?.note ?? "");
  function pending(){return !!host.current?.querySelector('[data-director-pending="true"]')}
  function show(next:Review, index:number) {
    if(index!==2)setBoardNext(undefined);
    if(index===5)setHeldVideo(undefined);
    setReview(next);setStep(index);setNote(next.steps[index]?.note??"");
  }
  useEffect(()=>{
    let live=true;
    readReview(id).then(next=>{if(live)show(next,next.current)}).catch(e=>{if(live)setError(e.message)});
    return ()=>{live=false};
  },[id]);
  useEffect(()=>{window.scrollTo(0,0)},[step]);
  const {leave,dialog}=useEditorGuard({guard,host,section:stages[step].title,noteDirty:dirty,heldVideo:!!heldVideo,lock});
  function move(target:number) {
    if (target !== step) leave(()=>void openStep(target),target>=0);
  }
  async function openStep(target:number) {
    setError("");
    if(target<0){choose();return}
    try {
      lock.current=true;setBusy(true);
      const next=await readReview(id);
      show(next,Math.min(next.current,target));
      if(next.current<target)setError("上游内容已变更，请重新核对这一步。");
    }catch(e){setError((e as Error).message)}
    finally{lock.current=false;setBusy(false)}
  }
  function reviewNote() {
    const panel = host.current?.querySelector<HTMLDetailsElement>("details.dr-notes");
    if (!panel) return;
    panel.open = true;
    const field = panel.querySelector("textarea");
    field?.focus({preventScroll:true});
    field?.setSelectionRange(note.length, note.length);
    panel.scrollIntoView({block:"center"});
  }
  function addNote(snippet:string) {
    if (lock.current || note.includes(snippet)) return;
    const next = note ? note + "\n" + snippet : snippet;
    if (next.length > 3000) {
      setError("导演备注最多 3000 字。请先精简备注，再加入这条线索。");
      return;
    }
    setError("");
    setNote(next);
  }
  async function submit(edit:Change, approvedVersion?:string) {
    if(!review||lock.current)return;
    if((edit.action==="confirm" || edit.action==="original") && pending()){
      if (host.current?.querySelector('[data-director-scope-dirty="true"]')) {
        setError("预览起始章节已修改，请重新解析小说或恢复原范围后再确认。");return;
      }
      setError("请先保存或撤销当前修改，并等待处理中的任务完成。");return;
    }
    setError("");lock.current=true;setBusy(true);
    try {
      const current=await readReview(id);
      if(current.revision!==review.revision)throw Error("另一窗口已更新导演进度。请复制未保存的内容，再刷新核对。");
      if(current.current<step)throw Error("上游内容已改变，请返回「"+stages[current.current].title+"」核对。");
      if(edit.action==="confirm" && !current.steps[step].ready)throw Error(current.steps[step].reason);
      if(edit.action==="confirm" && step<4){
        const displayed=host.current?.querySelector<HTMLElement>("[data-director-view]")?.dataset;
        const viewed=approvedVersion ?? displayed?.directorView;
        if(step===3 && !displayed?.directorImages)throw Error("请等待图片核对完成，或点击「重新核对图片」。");
        if(step===3 && current.steps[3].version!==displayed?.directorImages)throw Error("参考图或身份母版已变化，请点击「重新核对图片」，查看新图后再确认。");
        if(current.steps[step].viewed!==viewed)throw Error("当前页面和已保存版本不同，请刷新核对后再确认。");
      }
      const result=await saveReview(id,current,step,note,edit);
      show(result,edit.action==="confirm"?step+1:step);
    }catch(e){setError((e as Error).message)}
    finally{lock.current=false;setBusy(false)}
  }
  const confirmStep=()=>submit({action:"confirm"});
  const home=()=>leave(()=>navigate("workspace"));
  if(!review)return <div className="dr-load">{error||"正在读取导演进度…"} <button className="button secondary" onClick={choose}>选择项目</button></div>;
  const tracks=review.original?[]:review.tracks.filter(t=>t.key);
  return <div ref={host} className="dr-shell">
    <header className="dr-head">
      <div className="dr-actions">
        <h1>导演模式</h1><strong title={project.name}>{project.name}</strong>
        <button className="button secondary" onClick={()=>move(-1)}><FolderOpen size={16}/>切换项目</button>
        <button className="button secondary" onClick={()=>leave(onCreate)}><Plus size={16}/>新建项目</button>
      </div>
      <nav aria-label="制作步骤">{stages.map(({title,Icon},i)=>{
        const done=review.steps[i]?.done;
        const Symbol=done?Check:i>review.current?LockKeyhole:Icon;
        return <button key={title} aria-current={i===step?"step":undefined} className={done?"done":""}
          disabled={busy||i>review.current} onClick={()=>move(i)}>
          <Symbol size={17}/><span>{i+1} · {title}</span>
        </button>
      })}</nav>
      <p>{stages[step].hint}</p>
      {heldVideo&&<section className="dr-held-video" aria-label="视频选择已暂存">
        <strong>视频已选 {heldVideo.selected} 组 · 第 {heldVideo.target.episodeNumber} 集第 {heldVideo.target.groupIndex} 组 · {heldVideo.target.name}</strong>
        <p>请从「{stages[review.current].title}」继续核对。回到视频工作台时会重新检查原选择，不会自动生成。
          {heldVideo.choice&&"本次单组选图也会核对。"}{heldVideo.audio&&"配音版本变化时需重新勾选。"}
          暂存仅限本页，刷新或离开项目将丢失。</p>
      </section>}
      {step<5 && <details className="dr-notes" key={step}>
        <summary><NotebookPen size={16}/>导演备注{dirty?" · 未保存":note?" · 已保存":""}</summary>
        {review.steps.slice(0,step).map((s,i)=>s.note && <p key={i}>{stages[i].title} · {s.note}</p>)}
        {step===2&&<p>导演备注用于本机记录。要让模型参考某几行，请在下方「本批导演要求」中选取。</p>}
        <textarea aria-label="导演备注" placeholder="记录改编取舍、镜头要求或修改意见，后续步骤可查看。" maxLength={3000} value={note} disabled={busy} onChange={e=>{setNote(e.target.value);if(error.startsWith("导演备注最多"))setError("")}}/>
        <div className="dr-actions"><button className="button secondary" disabled={busy||!dirty} onClick={()=>submit({action:"note"})}>保存备注</button>
          {dirty && <button className="button secondary" disabled={busy} onClick={()=>setNote(review.steps[step].note)}>撤销</button>}</div>
      </details>}
      {step===5 && <details className="dr-notes" onToggle={event=>setPreviewOpen(event.currentTarget.open)}>
        <summary>导演备注与配音 · {tracks.length} 条本地录音</summary>
        {review.steps.map((s,i)=>s.note && <p key={i}>{stages[i].title} · {s.note}</p>)}
        {previewOpen && tracks.length>0 && <TrackList id={id} tracks={tracks}/>}
      </details>}
    </header>
    {step!==5&&<div className="dr-content" key={step} inert={busy}>
      {(step===0||step===1) && <SourceEditor directorStep={step} directorNote={note} onAddNote={addNote}
        onScopeEdit={()=>{if(error.startsWith("预览起始章节"))setError("")}} project={project} onBack={home} onCreateProject={onCreate}
        onAdvanceToStoryboard={async version=>{await updateStage("storyboard");await submit({action:"confirm"},version)}}/>}
      {step===2 && <StoryboardWorkspace directorNote={note} onBoardNext={setBoardNext} openEpisode={openEpisode} initialEpisode={initialEpisode} project={project} onBack={home} onOpenScreenplay={()=>move(1)} onOpenAssets={confirmStep} onOpenSkills={()=>leave(()=>navigate("skills"))}
        defaultTargetModel={(backend==="comfyui"?models?.comfy.model:models?.video.model)??""}/>}
      {step===3 && <AssetWorkspace director recall={heldVideo} project={project} onBack={home} onOpenScreenplay={()=>move(1)}
        onAssetsReady={()=>updateStage("assets")} imageModelConfigured={!!models?.image.configured}/>}
      {step===4 && <DirectorAudio id={id} state={review} busy={busy} submit={submit}/>}
    </div>}
    {/* Keep the video state in memory across upstream confirmations. No
        interactive video controls or automatic previews while suspended. */}
    {(step===5||heldVideo)&&<div key="video" className="dr-content" hidden={step!==5} inert={busy||step!==5}>
      <VideoWorkspace directorVisit={{
          review,backend,paused:step!==5,refresh:setReview,
          suspend:(next,hold)=>{
            setError("");
            setHeldVideo(hold);
            show(next,next.current);
          },
        }} assetTools={{imageModelConfigured:!!models?.image.configured,refreshProjects}} directorRevision={review.revision} voiceCount={tracks.length} project={project} onBack={home} onOpenAssets={()=>move(3)}
        onOpenBoards={()=>move(2)} onOpenTasks={()=>leave(()=>navigate("tasks"))} onQueued={()=>navigate("tasks")} onPlanReady={()=>updateStage("video")}
        videoModelConfigured={!!models?.backend.configured} activeVideoBackend={backend}/>
    </div>}
    <footer className="dr-foot">
      <button className="button secondary" disabled={busy} onClick={()=>move(step-1)}><ArrowLeft size={16}/>{step?"上一步":"项目列表"}</button>
      {error ? <span role="alert">{error}</span> : <span role="status">{busy?"处理中…":dirty && step<5 ? <>
        备注未保存，确认时一并保存。<button className="text-action" onClick={reviewNote}>查看备注</button>
      </>:partial?(partial.uncertain?"进度待核实，请先读取最新记录。":setup?setupHint:partial.saved?"可先核对本集资产，其他集进度保留。":partial.pending?"请先核对候选版，已采用集可单独制作。":"请选用导演 Skill 制作分镜。"):
      step<5?"确认仅保存当前进度，下一步由你操作。":"视频提交后可在任务中心跟踪进度。"}</span>}
      {partial ? <button className="button primary" disabled={busy||partial.busy} onClick={continueBoards}>
        {partial.uncertain?"查看核对提示":setup?setupLabel:partial.saved?"核对第 "+partial.saved.episodeNumber+" 集资产":partial.pending?"查看候选进度":"选择导演 Skill"}<ArrowRight size={16}/>
      </button> : step<5 ? <button className="button primary" disabled={busy || (step===2 && (!boardNext || boardNext.busy))} onClick={confirmStep}>确认并进入{stages[step+1].title}<ArrowRight size={16}/></button>
        : <button className="button primary" onClick={()=>leave(()=>navigate("tasks"))}>任务中心<ArrowRight size={16}/></button>}
    </footer>
    {dialog}
  </div>
}
