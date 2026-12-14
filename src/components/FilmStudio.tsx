import {PreparedFilm} from "./PreparedFilm";
import { EpisodeDownloads } from "./EpisodeDownloads";
import {useEffect, useState} from "react";
import type {PageId, Project, VideoModelSettings} from "../types";
import {filmCatalog,getFilm,getProduction,resumeProduction,type ProductionStatus,getVideoProductionPlan,getFilmCut,finishFilm,saveVideoModelSettings,type FilmCut,getSourceSummary,getScreenplay,getAssetLibrary,getStoryboards,getProjectTasks,getLocalExports,startFilm,type FilmState} from "../lib/api";

import "./film.css";

type Props={onVideoChange:(settings:VideoModelSettings)=>void;project:Project|null;projects:Project[];select:(id:string)=>void;navigate:(page:PageId)=>void;create:()=>void;video:VideoModelSettings|null};
const steps=["剧本","资产图","分镜提示词","视频","粗剪"];
const pages:PageId[]=["source","assets","storyboard","video","export"];
type Clip=FilmCut["clips"][number];
async function readProject(id:string){
  const [source,script,library,boards,tasks,exports,catalog,state,production]=await Promise.all([
    getSourceSummary(id),getScreenplay(id),getAssetLibrary(id),getStoryboards(id),
    getProjectTasks(id),getLocalExports(id),filmCatalog(),getFilm(id),getProduction(id)]);
  const [plan,cut] = boards.length && library ? await Promise.all([
    getVideoProductionPlan(id).catch(()=>null),
    catalog.models.length?getFilmCut(id).catch(()=>null):null
  ]) : [null,null];
  return {source,script,library,boards,tasks,exports,catalog,state,plan,cut,production};
}
type Data=Awaited<ReturnType<typeof readProject>>;

type Take = {prompt:string;seconds:number;references:{assetId:string;imageId:string;name:string;role:string}[]};
const statuses = {queued:"排队中",running:"生成中",completed:"已生成",failed:"失败",interrupted:"已中断"};

function EpisodeReview({data,navigate,previews}:{data:Data;navigate:Props["navigate"];previews:Clip[]}){
  const episodes = Array.from(new Set([...data.script?.episodes.map(e=>e.episodeNumber)??[], ...data.boards.map(b=>b.episodeNumber)])).sort((a,b)=>a-b);
  const [selected,setSelected]=useState<number>();
  const [group,setGroup]=useState<number>();
  const [version,setVersion]=useState("");
  const [snapshot,setSnapshot]=useState<{id:string;take?:Take}>();
  const videos=data.tasks.filter(t=>t.type==="video").map(t=>{
    if(t.status!=="completed"||t.resultUrl||!previews.some(c=>c.takeId===t.id))return t;
    return {...t,resultUrl:`/api/projects/${t.projectId}/videos/${t.id}/content`};
  });
  const latest=videos.find(t=>t.resultUrl&&t.status==="completed");
  const recent=data.plan?.items.find(item=>latest?.assetId.split("+").includes(item.id));
  const number=selected??recent?.episodeNumber??episodes[0];
  const episode=data.script?.episodes.find(e=>e.episodeNumber===number);
  const board=data.boards.find(b=>b.episodeNumber===number);
  const groups=board?.groups.map(g=>{
    const item=data.plan?.items.find(i=>i.episodeNumber===number&&i.groupIndex===g.index);
    const history=videos.filter(t=>item&&t.assetId.split("+").includes(item.id));
    const linked=previews.find(c=>item&&c.ids.includes(item.id))?.takeId;
    const best=history.find(t=>t.id===linked)??history.find(t=>t.status==="completed"&&t.resultUrl)??history[0];
    return {g,item,history,best};
  })??[];
  const active=groups.find(row=>row.g.index===(group??recent?.groupIndex))??groups[0];
  const task=active?.history.find(t=>t.id===version)??active?.best;
  const taskId=task?.id;
  const projectId=task?.projectId;
  useEffect(()=>{
    if(!projectId||!taskId)return;
    const controller=new AbortController();
    void fetch('/api/projects/'+encodeURIComponent(projectId)+'/video-takes/'+encodeURIComponent(taskId),{signal:controller.signal})
      .then(res=>res.ok?res.json():Promise.reject()).then(take=>setSnapshot({id:taskId,take}))
      .catch(()=>{if(!controller.signal.aborted)setSnapshot({id:taskId})});
    return ()=>controller.abort();
  },[projectId,taskId,task?.updatedAt]);
  if(!episodes.length)return null;
  const take=snapshot?.id===taskId?snapshot?.take:undefined;
  const cut=task&&data.exports.find(e=>e.batchId===task.batchId&&e.status==="completed"&&e.downloadUrl);
  const preview=previews.find(c=>active?.item&&c.ids.includes(active.item.id));
  const refs=task?take?.references.map(r=>{
    const a=data.library?.items.find(i=>i.id===r.assetId);
    const image=(r.role==="identity"?a?.identityMasters:a?.referenceImages)?.find(i=>i.id===r.imageId);
    return {name:r.name,url:image?.url};
  }):active?.item?.assetReferences.map(r=>({name:r.name,url:r.imageUrl}));
  return <section className="film-box episode-review">
    <div className="episode-tabs">{episodes.map(n=><button key={n} aria-pressed={n===number} onClick={()=>{setSelected(n);setGroup(undefined);setVersion("")}}>第 {n} 集</button>)}</div>
    <div className="film-tools"><h2>{episode?.title||board?.episodeTitle||"分集制作"}</h2>
      {groups.length>0&&<small>分镜 {board?.totalSeconds} 秒 · 有视频记录 {groups.filter(x=>x.best?.resultUrl).length}/{groups.length} 段</small>}</div>
    {!active?<p>{episode?.objective||"分镜待制作"}</p>:<div className="review-grid">
      <div className="segment-list">{groups.map(row=><button key={row.g.index} aria-pressed={active===row} onClick={()=>{setGroup(row.g.index);setVersion("")}}>
        <b>第 {row.g.index} 段 · {row.g.durationSeconds} 秒</b>
        <span className={row.best?.resultUrl?"take-ok":""}>{row.best?statuses[row.best.status]:"待生成"}</span>
        <small>{row.g.purpose||row.g.keyDialogue||row.g.sceneDescription}</small>
      </button>)}</div>
      <div className="take-preview">
        {task?.resultUrl?<video controls playsInline preload="metadata" src={task.resultUrl}/>:<p>{task?.error||active.item?.blockingReasons[0]||active.g.keyDialogue||active.g.purpose||"待生成视频"}</p>}
        <div className="film-tools">
          {task?.resultUrl&&<a href={task.resultUrl} download>下载原片</a>}
          {cut?.downloadUrl&&<a href={cut.downloadUrl} download>下载本批粗剪（{cut.clipCount} 条）</a>}
          <button className="button secondary" onClick={()=>navigate("video")}>视频工作台</button>
        </div>
      </div>
      <div className="take-inputs">
        {task&&<select aria-label="生成记录" value={task.id} onChange={e=>setVersion(e.target.value)}>
          {active.history.map(t=><option key={t.id} value={t.id}>{statuses[t.status]} · {t.model} · {new Date(t.createdAt).toLocaleString()}</option>)}
        </select>}
        {refs&&refs.length>0&&<><p>{task?"任务参考图":"当前参考图"} · {refs.length} 张</p>
        <div className="take-refs">{refs.map((r,i)=><a key={i} href={r.url} target="_blank" rel="noreferrer" title={r.name}>
          {r.url?<img loading="lazy" src={r.url} alt={r.name}/>:<small>原图不可用</small>}<span>{i+1} {r.name}</span></a>)}</div></>}
        <details key={taskId||active.g.index}><summary>{task?"任务提示词":preview?"本批提示词预览":"分镜提示词"} · {take?.seconds||preview?.seconds||active.g.durationSeconds} 秒</summary>
          <pre>{task?take?.prompt||(snapshot?.id===taskId?"历史提示词无法读取":"读取中…"):preview?.prompt||active.g.videoPrompt}</pre>
        </details>
      </div>
    </div>}
  </section>
}

function ProductionPanel({status:p,resume,disabled}:{status:ProductionStatus;resume:()=>void;disabled:boolean}){
  const eta=p.etaSeconds;
  const wait=eta===null?"估时中":eta<60?"预计不足 1 分钟":`预计还需 ${Math.ceil(eta/60)} 分钟`;
  const costs=(fen:number)=>`¥${(fen/100).toFixed(2)}`;
  return <section className="production-status" aria-label="最近一批视频进度">
    <div><strong>最近一批视频 · 已完成 {p.done}/{p.total} 条</strong>
      {p.active>0&&<small>处理中 {p.running} · 排队 {p.queued}{!p.message&&" · "+wait}</small>}
      {p.active===0&&p.done!==p.total&&<small>失败 {p.failed} · 中断 {p.interrupted}</small>}
    </div>
    <progress aria-label="视频生成进度" max={p.total} value={p.done}/>
    <small>视频预估费用 {costs(p.estimateFen)} · 已完成部分约 {costs(p.completedFen)} · 实扣以服务商账单为准</small>
    {p.message&&<p role="status">{p.message.split("，")[0]}，{p.retrySeconds? `${p.retrySeconds} 秒后自动重连`:"正在重连"}</p>}
    {p.unknown>0?<p role="alert">{p.unknown} 条未收到订单号，已禁止重复提交。请先核对服务商账单。</p>:
      p.interrupted>0&&<div>
        <p>{p.interrupted>p.unsent&&`沿用 ${p.interrupted-p.unsent} 个原订单。`}{p.unsent>0&&`还有 ${p.unsent} 条尚未提交，继续后将使用视频额度。`}</p>
        <button className="button primary" disabled={disabled} onClick={resume}>{p.unsent>0?
          `继续本批 · 待提交预计 ${costs(p.unsentFen)}`:"恢复原单查询"}</button>
      </div>}
  </section>
}

export function FilmStudio({onVideoChange,project,projects,select,navigate,create,video}:Props){
  const [custom,showCustom]=useState(false);
  const [data,setData]=useState<Data|null>(null);
  const [state,setState]=useState<FilmState|null>(null);
  const cut=data?.cut;
  const previews=cut?.clips??[];
  const missing=previews.filter(c=>!c.takeId);
  const reused=previews.length-missing.length;
  const price=missing.reduce((acc,c)=>acc+c.priceFen,0);
  const secondsLeft=missing.reduce((acc,c)=>acc+c.seconds,0);
  const quote=missing.length?`需生成 ${missing.length} 条 · ${secondsLeft} 秒 · 视频预计 ¥${(price/100).toFixed(2)}`:"";
  const output=data?.exports.find(e=>e.id===cut?.exportId);
  const assembling=output?.status==="queued"||output?.status==="running"||(!output&&cut?.pendingExport);
  const watching=Boolean(cut?.active||assembling||data?.production?.active);
  const [submitted,setSubmitted]=useState(false);
  const [error,setError]=useState("");
  const [busy,setBusy]=useState(false);
  const [kind,setKind]=useState("novel");
  const [episodes,setEpisodes]=useState(1);
  const [seconds,setSeconds]=useState(60);
  const [ratio,setRatio]=useState("9:16");
  const [text,setText]=useState("");
  const [image,setImage]=useState("");
  const id=project?.id;
  const running=state?.status==="running"||watching||submitted;
  useEffect(()=>{
    if(!id)return;
    let live=true;
    void readProject(id).then(d=>{
      if(!live)return;
      setData(d);
      const opt=d.state?.options;
      const sameSource=opt&&d.source?.updatedAt===opt.sourceUpdatedAt;
      const stale=d.state?.status==="completed" && (d.state.scriptVersion!==d.script?.updatedAt ||
        d.state.assetVersion!==d.library?.updatedAt || d.state.boardVersion!==d.library?.storyboardUpdatedAt);
      setState(d.state?.status==="running" || (sameSource&&!stale) ? d.state : null);
      if(sameSource && opt){
        setKind(opt.kind);setRatio(opt.ratio);setSeconds(opt.seconds);setEpisodes(opt.episodes);
        setText(opt.textFen?String(opt.textFen/100):"");setImage(opt.imageFen?String(opt.imageFen/100):"");
      }
    }).catch(e=>{if(live)setError(e.message)});
    return ()=>{live=false};
  },[id]);
  useEffect(()=>{
    if(!id||!running)return;
    let live=true;
    let previous="";
    async function poll(projectId:string){
      try{
        const [next,production]=await Promise.all([getFilm(projectId),getProduction(projectId)]);
        if(!live)return;
        const signature=[next?.stage,next?.done,next?.status,production?.batchId,production?.done,production?.active].join("/");
        if(submitted||signature!==previous||(watching&&!production?.active)){
          const updated=await readProject(projectId);
          if(!live)return;
          setData(updated);
          setSubmitted(false);
          previous=signature;
        }else{
          setData(old=>old?{...old,production}:old);
        }
        setState(next);
        setError("");
      }catch(e){if(live)setError(e instanceof Error?e.message:"进度读取失败")}
      if(live)timer=window.setTimeout(()=>poll(projectId),2000);
    }
    let timer=window.setTimeout(()=>poll(id),2000);
    return ()=>{live=false;clearTimeout(timer)};
  },[running,id,watching,submitted]);
  async function resume(){
    if(!id||!data?.production||busy||running)return;
    setBusy(true);setError("");
    try{
      await resumeProduction(id,data.production);
      setSubmitted(true);
    }catch(e){
      setError(e instanceof Error?e.message:"原批次未能恢复");
      try{setData(await readProject(id))}catch{/* Keep the last snapshot. */}
    }finally{setBusy(false)}
  }
  async function finish(){
    if(!id||!cut||busy||running)return;
    setBusy(true);setError("");
    try{
      await finishFilm(id,cut.fingerprint,missing.length>0);
      setSubmitted(true);
    }catch(e){
      setError(e instanceof Error?e.message:"本批未能启动");
      try{setData(await readProject(id))}catch{/* Preserve the original error. */}
    }finally{setBusy(false)}
  }
  if(!project)return <main className="film-page"><h1>请选择项目</h1><button className="button primary" onClick={create}>新建项目</button></main>;
  const profile=data?.catalog.models.find(p=>p.model===video?.model&&p.baseUrl===video.baseUrl);
  async function start(){
    if(!id||!data?.source||busy||running||reused)return;
    if(!data.script&&(!(Number(text)>0)||!(Number(image)>0))){setError("首次制作请先填文本和图片单次费用预留。");return;}
    setBusy(true);setError("");
    try{setState(await startFilm(id,{sourceUpdatedAt:data.source.updatedAt,kind,episodes,seconds,ratio,
      textFen:Math.ceil(Number(text)*100),imageFen:Math.ceil(Number(image)*100),acceptCharges:true}));}
    catch(e){setError(e instanceof Error?e.message:"启动失败");}finally{setBusy(false)}
  }
  const assets=data?.library?.items??[];
  const shots=data?.boards.flatMap(b=>b.groups)??[];
  const ready=new Set(data?.tasks.filter(t=>t.type==="video"&&t.resultUrl&&t.status==="completed").flatMap(t=>t.assetId.split("+")));
  for(const c of previews)if(c.takeId)for(const key of c.ids)ready.add(key);
  const sourceModel=data?.tasks.find(t=>t.type==="video"&&previews.some(c=>c.takeId===t.id))?.model;
  const previousProfile=data?.catalog.models.find(m=>m.model===sourceModel&&m.model!==video?.model&&m.baseUrl===video?.baseUrl);
  async function restoreModel(){
    if(!id||!video||!previousProfile||busy||running)return;
    setBusy(true);setError("");
    try{
      const settings=await saveVideoModelSettings({baseUrl:video.baseUrl,model:previousProfile.model,concurrency:video.concurrency});
      onVideoChange(settings);
      setData(await readProject(id));
    }catch(e){setError(e instanceof Error?e.message:"切换失败，请刷新核对设置")}
    finally{setBusy(false)}
  }
  const done=data?.plan?.items.filter(i=>ready.has(i.id)).length??0;
  const covered=data?.plan?.batchItemIds.filter(i=>ready.has(i)).length??0;
  const cuts=data?.exports.filter(e=>e.status==="completed"&&e.downloadUrl)??[];
  const full=Boolean(output?.downloadUrl);
  const offer=Boolean(cut&&reused);
  const pausedBatch=Boolean(data?.production&&!data.production.active&&
    (data.production.interrupted||data.production.unknown)&&!full&&
    (!cut?.retryBatch||cut.retryBatch===data.production.batchId));
  const retry=Boolean(output&&!full&&!assembling);
  const totalSeconds=previews.reduce((n,c)=>n+c.seconds,0);
  const counts=[data?.source?data.source.charCount.toLocaleString()+" 字":"待导入",
    data?.script?data.script.episodeCount+" 集":"待编写",assets.length?assets.filter(a=>a.primaryReferenceImageId).length+"/"+assets.length+" 项":"待提取",
    shots.length?shots.length+" 段":"待拆分",shots.length?done+"/"+shots.length+" 段有记录":"待生成",full?"可下载 MP4":assembling?"正在拼接":cuts.length?cuts.length+" 个历史版本":"待合成"];
  return <main className="film-page">
    <header><h1>一键成片</h1>
      <div className="film-tools"><select aria-label="切换项目" value={project.id} onChange={e=>select(e.target.value)}>
        {projects.map(p=><option value={p.id} key={p.id}>{p.name}</option>)}</select>
        <button className="button secondary" onClick={create}>新建项目</button></div>
    </header>
    {error&&<p role="alert">{error}</p>}
    <PreparedFilm pid={project.id} empty={!!data&&!data.source&&!data.script&&!data.tasks.length} show={showCustom}/>
    {custom?null:!data?(!error&&<p>读取本项目制作进度…</p>):<>
    <div className="film-stages">{["原文",...steps].map((s,i)=><button key={s} onClick={()=>navigate(i===0?"source":pages[i-1])} className={(full||assembling?5:cut?.active?4:state?.stage)===i?"current":""}><span>0{i+1}　{s}</span>{counts[i]}</button>)}</div>
    {data.production&&data.production.total>0&&
      <ProductionPanel status={data.production} resume={resume} disabled={busy||running}/>}
    {offer&&cut?<section className="film-cut" aria-label="本批粗剪">
      <div className="film-cut-top">
        <div aria-live="polite">
          <strong>{full?"粗剪完成":assembling?output?.stage||"正在准备本地拼接":running?"正在制作本批视频":retry?"视频已齐，可重新粗剪":missing.length?"继续制作本批":"视频已齐，可直接粗剪"}</strong>
          <span>原片就绪 {reused}/{previews.length} · {full&&output?.result?`成片 ${output.result.durationSeconds.toFixed(1)} 秒`:`计划 ${totalSeconds} 秒`}</span>
        </div>
        {full&&output?.downloadUrl?<a className="button primary" href={output.downloadUrl+"?download=true"}>下载粗剪 MP4</a>
          :pausedBatch?null:running?<button className="button secondary" onClick={()=>navigate("tasks")}>查看任务</button>
          :cut.retryBatch?<button className="button secondary" onClick={()=>navigate("tasks")}>恢复原任务</button>
          :missing.length&&(!video?.configured||!profile||profile.model!==cut.model)?
            <button className="button primary" onClick={()=>{window.location.hash="api-video"}}>检查视频 API</button>
          :<button className="button primary" disabled={busy} onClick={finish}>{busy?"正在启动…":missing.length?
            `补齐 ${missing.length} 条并粗剪 · 预计 ¥${(price/100).toFixed(2)}`:retry?"重新粗剪 · 免费":"本地粗剪并导出 · 免费"}</button>}
      </div>
      <div className="cut-strip" aria-label="片段顺序">{previews.map((c,i)=>
        <div key={c.ids.join("+")} className={c.takeId?"ready":""} style={{flexGrow:c.seconds}}>
          <b>{String(i+1).padStart(2,"0")} · {c.seconds} 秒</b><span>{c.takeId?"原片就绪":cut.active?"制作中":"待生成"}</span>
        </div>)}</div>
      {assembling&&output&&<progress aria-label="粗剪进度" max={output.stepCount} value={output.completedSteps}/>}
      {full&&output?.downloadUrl?<video key={output.id} aria-label="本批粗剪成片" controls playsInline preload="metadata" src={output.downloadUrl}/>:
        <small>{retry?output?.error||"成片文件缺失。":pausedBatch?"已保留原片，恢复后自动拼接。":cut.retryBatch?"补拍已有记录，请在任务中心恢复。":
        missing.length?`沿用 ${reused} 条，只生成剩余 ${secondsLeft} 秒。完成后按顺序自动拼接、校验并导出 MP4。`:"仅处理本地原片，无需调用生成模型。"}
        {missing.length>0&&profile&&<span> {profile.model} · {profile.perClipFen?profile.perClipFen/100+" 元/条":profile.perSecondFen/100+" 元/秒"}</span>}</small>}
      {previousProfile&&missing.length>0&&!running&&!cut.busyElsewhere&&<button type="button" className="cut-model" disabled={busy} onClick={restoreModel}>
        全局视频模型切回原片所用的 {previousProfile.model}（{previousProfile.perClipFen?previousProfile.perClipFen/100+" 元/条":previousProfile.perSecondFen/100+" 元/秒"}）
      </button>}
    </section>:!pausedBatch&&data.source&&data.script&&<div className="film-command">
      <div>{running?state?.message||"正在更新视频进度…":state?.status==="completed"?"本批已完成":quote||"沿用本项目的剧本与已有资产"}
        {covered>0&&!running&&state?.status!=="completed"&&<small>已有 {covered} 段视频记录，整批重做可能重复计费</small>}</div>
      {state?.status==="completed"?<button className="button primary" onClick={()=>navigate("export")}>查看粗剪成片</button>
        :profile&&video?.configured&&assets.length>0&&assets.every(a=>a.primaryReferenceImageId)&&!covered?
        <button className="button primary" disabled={busy||running} onClick={start}>{running?"正在制作…":busy?"正在启动…":"一键制作至粗剪（消耗额度）"}</button>
        :<button className="button primary" disabled={running} onClick={()=>document.getElementById("film-settings")?.scrollIntoView({block:"start"})}>{running?"正在制作…":"制作设置与费用"}</button>}
    </div>}
    {output&&<EpisodeDownloads item={output}/>}
    <EpisodeReview data={data} navigate={navigate} previews={previews}/>
    <section className="film-box" id="film-settings">
      {state&&!offer&&<div aria-live="polite"><progress max={5} value={state.status==="completed"?5:state.stage-1+(state.total?(state.done??0)/state.total:0)}/><p>{state.message} {state.total?` · 视频 ${state.done}/${state.total}`:""}</p></div>}
      <h2>{data.source?.title||"从小说或现成剧本开始"}</h2>
      <p>{data.script?`沿用项目中已有的 ${data.script.episodeCount} 集剧本和当前分镜，自动采用当前稿。仅补缺图，按本批范围制作。`:data.source?`已保存 ${data.source.charCount} 字 · 先处理当前约 10 章，保留整本原文。`:"导入 TXT 或粘贴原文并保存，然后回到这里启动制作。"}</p>
      {!data.source?<button className="button primary" onClick={()=>navigate("source")}>导入原文或剧本</button>:<>
      <div className="film-fields">
        {!data.script&&<><label>输入内容<select value={kind} onChange={e=>setKind(e.target.value)}><option value="novel">小说改编</option><option value="script">现成剧本 · 保留原话</option></select></label>
        <label>本批集数<input type="number" min="1" max="100" value={episodes} onChange={e=>setEpisodes(+e.target.value)}/></label>
        <label>每集目标<select value={seconds} onChange={e=>setSeconds(+e.target.value)}>{[60,90,120,180].map(n=><option value={n} key={n}>{n} 秒</option>)}</select></label></>}
        {!data.boards.length&&<label>画幅<select value={ratio} onChange={e=>setRatio(e.target.value)}><option>9:16</option><option>16:9</option></select></label>}
      </div>
      {pausedBatch?<p>本批进度已保存。请先处理上方中断记录，避免重复提交。</p>:offer?<p>已按当前分镜、提示词和参考图版本核对原片。需要更换片段时请使用视频工作台。</p>:<>
      <h2>制作费用</h2>
      <p>{profile?`${profile.model} · 苏沐 H8 · 720p · 4–45 秒 · ${profile.perClipFen?profile.perClipFen/100+" 元/条":profile.perSecondFen/100+" 元/秒"}`:"请在视频 API 中选择 HappyWan 并保存密钥。"}</p>
      {profile&&<>{quote&&<p><strong>{quote}</strong></p>}<div className="film-fields"><label>文本预留（元/次）<input type="number" step=".01" min="0" value={text} placeholder="按账户最高单价填写" onChange={e=>setText(e.target.value)}/></label>
        <label>图片预留（元/张）<input type="number" step=".01" min="0" value={image} placeholder="按账户最高单价填写" onChange={e=>setImage(e.target.value)}/></label></div>
        <p>本机累计预留 ¥{(data.catalog.reservedFen/100).toFixed(2)} / ¥{data.catalog.limitFen/100}。无需使用的通道可留空。按预留和视频目录价控制提交，实际扣费以服务商为准。</p></>}
      <p>启动后先检查视频权限和参考图通道。通过后自动采用剧本，通过临时链接向视频服务提供所需参考图，生成并粗剪为 MP4。</p>
      {covered>0&&state?.status!=="completed"&&<p className="charge-note">本批已有 {covered} 段视频记录。整批制作可能重新生成并计费。只补部分镜头请到视频工作台选择。</p>}
      <div className="film-tools">{state?.status==="completed"?<button className="button primary" onClick={()=>navigate("export")}>查看粗剪成片</button>:profile&&video?.configured?<button className="button primary" disabled={running||busy} onClick={start}>{running?"正在制作…":busy?"正在启动…":state?.status==="paused"?"继续本批（消耗额度）":covered?"整批制作至粗剪（可能重复计费）":"一键制作至粗剪（消耗额度）"}</button>:<button className="button primary" onClick={()=>{window.location.hash="api-video"}}>配置视频 API</button>}
      <button className="button secondary" onClick={()=>navigate("tasks")}>任务中心</button></div></>}</>}
    </section></>}
  </main>
}
