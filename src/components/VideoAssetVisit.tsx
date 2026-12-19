import {checkDirectorReturn,directorStamp,validateReview,type DirectorVisit} from "../lib/directorReturn";
import {readReview} from "./directorData";
import {lazy,Suspense,useEffect,useRef,useState} from "react";
import {getAssetTunnelStatus,getProjectTasks,getVideoProductionPlan} from "../lib/api";
import {episodePlan} from "../lib/episodePlan";
import {chooseForShot,reviewAssetReturn,selectionSummary,type AssetVisit,type AssetReview,type PhotoChoice} from "../lib/videoAssetReturn";
import type {ImageIds} from "../lib/videoInspection";
import type {Project,ProjectTask,VideoProductionPlan,AssetTunnelStatus} from "../types";
import "./videoAssetVisit.css";

const AssetWorkspace=lazy(()=>import("./AssetWorkspace").then(m=>({default:m.AssetWorkspace})));
export type AssetTools={imageModelConfigured:boolean;refreshProjects:()=>Promise<void>};
type Check = {directorCheck?:ReturnType<typeof checkDirectorReturn>;choice?:PhotoChoice;plan:VideoProductionPlan;tasks:ProjectTask[];tunnel:Pick<AssetTunnelStatus,'installed'|'provider'>;review:AssetReview};
interface Props{
  target:AssetVisit;
  project:Project;
  tools:AssetTools;
  plan:VideoProductionPlan;
  dirty:boolean;
  director?:DirectorVisit;
  audio:boolean;
  ids:string[];
  choices:ImageIds;
  resume:(next:Check)=>void;
  reopen:()=>void;
  openBoards:()=>void;
}

export function VideoAssetVisit({target,project,tools,plan,dirty,ids,choices,resume,reopen,openBoards,director,audio}:Props){
  const [origin]=useState(()=>director?directorStamp(director.review,director.backend):undefined);
  const interrupted=useRef(false);
  const paused=!!director?.paused;
  const [editing,setEditing]=useState(true);
  const [loading,setLoading]=useState(false);
  const [error,setError]=useState("");
  const [checked,setChecked]=useState<Check>();
  const [proposed,setProposed]=useState<PhotoChoice>();
  const locked=useRef(false);
  const title=useRef<HTMLDivElement>(null);
  useEffect(()=>{
    title.current?.focus({preventScroll:true});
    title.current?.scrollIntoView({block:"start"});
  },[editing,checked,error,paused]);

  useEffect(()=>{
    if(!paused&&interrupted.current)void recheck();
  },[paused]);

  async function recheck(accept=false,choice:PhotoChoice|null|undefined=proposed,reset=false){
    if(locked.current)return;
    locked.current=true;
    setProposed(choice??undefined);
    setEditing(false);
    setLoading(true);
    setError("");
    try{
      const current=director?await readReview(project.id):undefined;
      if(director){
        validateReview(current);
        if(current.current!==5){
          interrupted.current=true;
          setChecked(undefined);
          director.suspend(current,{target,selected:ids.length,audio,choice:choice??undefined});
          return;
        }
        if(current.revision!==director.review.revision||
            current.steps.some((s,i)=>s.version!==director.review.steps[i].version)){
          director.refresh(current);
          if(reset)throw Error("导演记录已更新。请核对新的进度后再读取清单。");
        }
      }
      if(reset){reopen();return}
      const [raw,tasks,tunnel]=await Promise.all([
        getVideoProductionPlan(project.id),getProjectTasks(project.id),getAssetTunnelStatus(),
      ]);
      const next=episodePlan(raw,plan.episodeFocus);
      const review=reviewAssetReturn(plan,next,choices);
      if(choice)review.choices=chooseForShot(target,choice,next,review.choices);
      const directorCheck=director&&origin&&current
        ? checkDirectorReturn(origin,current,director.backend,next,audio,interrupted.current):undefined;
      if(directorCheck)review.notes.unshift(...directorCheck.notes);
      const result={plan:next,tasks,tunnel,review,choice:choice??undefined,directorCheck};
      // Re-read on acceptance so a second edit cannot slip in while reading
      // the comparison. Queueing and saving still have their own server checks.
      if(!review.notes.length&&!review.changes.length&&!review.removed ||
          (accept&&checked&&JSON.stringify(next)===JSON.stringify(checked.plan)
            &&JSON.stringify(checked.directorCheck)===JSON.stringify(directorCheck))){
        resume(result);
        return;
      }
      if(accept)setError("核对期间资料再次变化，请查看最新差异。");
      setChecked(result);
    }catch(e){
      setChecked(undefined);
      setError(e instanceof Error?e.message:"视频资料读取失败，请稍后重试。");
    }finally{
      locked.current=false;
      setLoading(false);
    }
  }

  if(paused)return null;
  const back=()=>void recheck();
  const review=checked?.review;
  const chosen=new Set(ids);
  const affected=review?.changes.filter(c=>chosen.has(c.itemId)).length??0;
  return <div ref={title} tabIndex={-1} className="av-visit" data-director-edit={dirty||!!proposed||interrupted.current} data-edit-label="镜头与参考素材选择"
    data-director-busy={loading}>
    {editing?<Suspense fallback={<p role="status" className="ph-empty">正在打开关联资产…</p>}>
      <AssetWorkspace project={project} visit={target} onBack={back} onOpenScreenplay={back}
        onChoosePhoto={choice=>void recheck(false,choice)}
        onAssetsReady={tools.refreshProjects} imageModelConfigured={tools.imageModelConfigured}/>
    </Suspense>:<main className="av-review" aria-label="返回视频预检">
      <h2>返回第 {target.episodeNumber} 集第 {target.groupIndex} 组</h2>
      <p>保留原先勾选的 {ids.length} 组及参考图选择。核对期间不会保存清单或提交生成。</p>
      {proposed&&<p>仅替换本组的 {target.name} 参考图为 {proposed.label}。</p>}
      {loading&&<p role="status">正在重新核对分镜、共用资产和生产清单…</p>}
      {error&&<p role="alert" className="av-alert">{error}</p>}
      {review&&<>
        {review.notes.map(note=><p key={note}>{note}</p>)}
        {!!review.removed&&<p className="av-alert">有 {review.removed} 项原选图不再绑定到原镜头，确认后将从本页选择中移除。</p>}
        {!!review.changes.length&&<>
          <h3>影响当前范围内的 {review.changes.length} 组镜头 · 已选 {affected} 组</h3>
          <div className="av-list">
            {[...review.changes].sort((a,b)=>Number(chosen.has(b.itemId))-Number(chosen.has(a.itemId))).map(change=><article key={change.itemId}>
              <strong>{change.group}{chosen.has(change.itemId)?" · 已选":" · 未选"}</strong>
              {change.details.map((detail,i)=><p key={i}>{detail}</p>)}
            </article>)}
          </div>
        </>}
      </>}
      {(error||review)&&<details><summary>查看离开视频页时的选择</summary>
        <div className="av-list">{selectionSummary(plan,ids,choices).map((row,i)=><p key={i}>{row}</p>)}</div>
      </details>}
      <div className="av-footer">
        {checked&&<button type="button" disabled={loading} className="button primary compact" onClick={()=>void recheck(true)}>
          已核对，保留勾选并返回
        </button>}
        <button type="button" disabled={loading} className="button secondary compact" onClick={back}>重新核对</button>
        {proposed&&<button type="button" disabled={loading} className="button secondary compact"
          onClick={()=>{setProposed(undefined);setChecked(undefined);void recheck(false,null)}}>
          撤销本次选图并重新核对
        </button>}
        {!checked&&error&&<button type="button" className="button secondary compact" disabled={loading} onClick={openBoards}>前往分镜工作台</button>}
        <button type="button" disabled={loading} className="button secondary compact" onClick={()=>{
          if(window.confirm("将放弃视频页原有的临时勾选和选图，重新读取生产清单。已保存的资产修改会保留。继续吗？"))
            void recheck(false,proposed,true);
        }}>放弃原选择并重新读取</button>
      </div>
    </main>}
  </div>;
}
