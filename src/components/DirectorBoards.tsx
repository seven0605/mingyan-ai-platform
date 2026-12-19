import { type RefObject, useImperativeHandle, useEffect, useRef, useState } from "react";
import { BookOpen, Check, FolderOpen, Pause, Sparkles, Trash2, Upload } from "lucide-react";
import { LocalApiError, request } from "../lib/api";
import type { Screenplay, Storyboard, StoryboardAspectRatio } from "../types";
import type { BatchEpisode, BoardEpisode } from "../lib/boardEpisodes";
import { BatchEpisodes } from "./BoardEpisodes";
import { DirectorLimit } from "./DirectorLimit";
import { DirectorRecovery } from "./DirectorRecovery";
import { requestCost, retryNotice, uncertainCharge, verifiedStop, describeLimit, type GroupLimit } from "../lib/directorLimit";
import { DirectorBrief, BoundBrief } from "./DirectorBrief";
import { DirectorCorrection } from "./DirectorCorrection";
import { FocusedTake } from "./FocusedTake";
import type { TakeData, TakeChange, TakeTools } from "./DirectorTakes";
import { PromptExport } from "./PromptExport";
import { DirectorReview } from "./DirectorReview";
import "./directorBoards.css";

import { orderedFiles, readSkillFiles, skillPath as library, type Skill, type SkillDraft as Draft } from "../lib/directorSkills";
import {checkTakeReceipt} from "../lib/takeReceipt";
import { useDirectorCheckpoint } from "../hooks/useDirectorCheckpoint";
import { batchProgress, checkAdvance, checkApplied, checkReopened, checkPublished, checkQuote, checkStart, nextEpisode, type Quote, type Review, type Run } from "../lib/directorCheckpoint";
export type BoardSetup="skill"|"brief"|"quote"|undefined;
type Props = {
  onSetup:(setup:BoardSetup)=>void;
  directorNote?:string;
  reopen:RefObject<((source:Storyboard,index:number)=>void)|null>;
  onUncertain:(stale:boolean)=>void;
  episodes:BoardEpisode[]; batchChanged:(items:BatchEpisode[])=>void; selectEpisode:(n:number)=>void;
  director:RefObject<HTMLElement|null>; candidate:RefObject<((n:number)=>void)|null>; showEpisodes:()=>void;
  openSkills:()=>void; projectId:string; script:Screenplay; episode:number; boards:Storyboard[]; model:string; ratio:string;
  setModel:(model:string)=>void; setRatio:(ratio:StoryboardAspectRatio)=>void;
  disabled:boolean; busy:(value:boolean)=>void; changed:(boards:Storyboard[])=>void;
};
const descriptions:Record<string,string> = {
  v8:"电影叙事 · 光影、空间与表演",
  h8:"HappyWan · 真人镜头调度",
  a8:"真人电影 · 动作与实景特效",
};
const readSkills=()=>request<Skill[]>(library,{cache:"no-store",signal:AbortSignal.timeout(12000)});
const post = <T,>(path:string, body:unknown) => request<T>(path, {method:"POST",body:JSON.stringify(body),signal:AbortSignal.timeout(300000)});
const range = (nums:number[]) => {
  if(!nums.length)return "无";
  if(nums.length>3 && nums.every((n,i)=>n===nums[0]+i))return "第 "+nums[0]+"–"+nums.at(-1)+" 集";
  return "第 "+nums.join("、")+" 集";
};
const cursor = (run:Run) => ({id:run.id, revision:run.revision});

function advanceCursor(state:Run){
  const next=nextEpisode(state,state.done);
  if(!next)throw Error("批次已结束，请重新读取进度。");
  return {...cursor(state),expectedPosition:{done:state.done,episode:next.n,group:next.first}};
}

function position(state:Run){
  const next=nextEpisode(state,state.done);
  return next?"第 "+next.n+" 集第 "+next.first+" 组":"当前批次";
}

function readMessage(state:Run|null){
  if(!state)return "当前没有候选任务，请核对已保存分镜。";
  if(state.screenplayChanged)return "剧本版本已变化，请核对原候选。";
  if(state.screenplayUnverified)return "旧任务尚未核实，已保留原候选。";
  if(state.running)return "只跟踪本次请求，不会自动续做。";
  if(state.retakeGroup)return "已保留第 "+state.plan.episodes[0]+" 集第 "+state.retakeGroup+" 组对比。";
  if(state.done===state.total)return "候选版已完成，请先预览。";
  return "请从"+position(state)+"核对后再继续。";
}

export function DirectorBoards({onSetup,directorNote,reopen,onUncertain,episodes,batchChanged,selectEpisode,director,candidate,showEpisodes,openSkills,projectId,script,episode,boards,model,ratio,setModel,setRatio,disabled,busy,changed}:Props) {
  const base = "/api/projects/"+projectId+"/director-boards";
  const [focusDialog,openFocus]=useState<string>();
  const [skills,setSkills] = useState<Skill[]>([]);
  const [selected,select] = useState("v8");
  const [draft,setDraft] = useState<Draft>();
  const [preview,show] = useState("");
  const [checked,check] = useState<number[]>(()=>episodes.filter(e=>e.pending).map(e=>e.number));
  const previousBoards=useRef(boards);
  useEffect(()=>{
    if(previousBoards.current===boards)return;
    // A new adoption, hand edit or restore supersedes any earlier opt-in to replace it.
    const before=new Map(previousBoards.current.map(b=>[b.episodeNumber,b.contentVersion]));
    const after=new Map(boards.map(b=>[b.episodeNumber,b.contentVersion]));
    check(existing=>existing.filter(n=>before.get(n)===after.get(n)));
    previousBoards.current=boards;
  },[boards]);
  const [unit,price] = useState("");
  const [brief,setBrief]=useState("");
  const pendingBrief=brief.trim();
  const [quote,estimate] = useState<Quote>();
  const [correction,editCorrection] = useState<string>();
  const [review,editReview] = useState<Review>();
  const [working,work] = useState(false);
  const [detached,keepDraft]=useState("");
  const {run,uncertain,syncing,freeze,accept,begin,synchronize}=useDirectorCheckpoint({
    base,projectId,working,editing:disabled||!!review||correction!==undefined,boards,changed,
  });
  useEffect(()=>{onUncertain(!!uncertain)},[onUncertain,uncertain]);
  useEffect(()=>{batchChanged(run?batchProgress(run):[])},[batchChanged,run]);
  const configure = run===null && skills.length>0 && !uncertain;
  const setup:BoardSetup=!configure?undefined:draft?"skill":quote?"quote":pendingBrief?"brief":undefined;
  useEffect(()=>{onSetup(setup)},[onSetup,setup]);
  const [looping,loop] = useState(false);
  const [stopPoint,target] = useState<{episode:number;last:number}>();
  const [pausing,pause] = useState(false);
  const [error,fail] = useState("");
  const [notice,notify] = useState("");
  const stop = useRef(false);
  const locked = useRef(false);
  const input = useRef<HTMLInputElement>(null);
  const folder = useRef<HTMLInputElement>(null);
  const skill = skills.find(s=>s.id===selected);
  const savedSettings=boards.find(b=>b.episodeNumber===episode && b.screenplayUpdatedAt===script.updatedAt &&
    !b.model.startsWith("local-screenplay-compiler") && (b.targetModel!==model || b.aspectRatio!==ratio));
  const blocked = working || disabled || !!uncertain;
  const stale=!!run?.screenplayChanged||!!(run?.plan.screenplayUpdatedAt&&run.plan.screenplayUpdatedAt!==script.updatedAt);
  const unverified=stale||!!run?.screenplayUnverified;
  const generationBlocked=blocked||unverified||!!run?.running||!!run?.missingSkill;
  const heldReply=!!(run?.review||run?.repairText);
  const cost = (n:number) => requestCost(unit,n);
  const briefNotice=(run??quote)?.plan.directorBrief?"本批导演要求会随每组发送给文本模型。":"";
  useEffect(()=>{
    // A lost start receipt can be recovered by GET. Only clear the matching draft.
    if(run&&pendingBrief&&run.plan.directorBrief===pendingBrief)setBrief("");
  },[run,pendingBrief]);

  useEffect(()=>{
    stop.current=false;
    folder.current?.setAttribute("webkitdirectory","");
    const onHide=()=>{stop.current=true};
    window.addEventListener("pagehide",onHide);
    return ()=>{onHide();window.removeEventListener("pagehide",onHide)};
  },[base]);
  useEffect(()=>{
    if(run!==null || skills.length)return;
    let live=true;
    void readSkills().then(list=>{if(live)setSkills(list)})
      .catch(()=>{if(live)fail("无法读取导演 Skill 列表，请重新读取。")});
    return ()=>{live=false};
  },[run,skills.length]);
  useEffect(()=>{estimate(undefined)},[episode,model,ratio,boards,checked,selected,unit]);
  async function perform(action:()=>Promise<void>,refresh=false) {
    if(locked.current || disabled || (uncertain&&!refresh))return;
    locked.current=true;begin();work(true);busy(true);fail("");notify("");
    try{await action()}
    catch(e){fail(e instanceof Error ? e.message : "操作未完成，请重新读取进度")}
    finally{locked.current=false;work(false);busy(false)}
  }

  function protectEdits(current:Run|null){
    if(!review&&correction===undefined)return;
    if(run&&current&&run.id===current.id&&run.done===current.done&&run.revision===current.revision)return;
    // A draft belongs to its original group only. Never put it into the next group's editor.
    const content=correction??[review?.videoPrompt,...(review?.sounds??[])].join("\n");
    keepDraft(saved=>[saved,content].filter(Boolean).join("\n\n"));
    editCorrection(undefined);editReview(undefined);
  }

  function refresh(){
    void perform(async()=>{
      estimate(undefined);
      const current=await synchronize(uncertain||"无法读取最新批次，以下仅为上次核实的进度。",true);
      if(current===undefined)return;
      protectEdits(current);
      if(!current)setSkills(await readSkills());
      notify("已重新核对进度，没有提交生成请求。"+readMessage(current));
    },true);
  }

  async function recover(reason:string,error:unknown,paid=false){
    stop.current=true;estimate(undefined);
    const rejected=error instanceof LocalApiError&&error.status>=400&&error.status<500;
    const message=rejected?error.message:reason+"的回执未确认。";
    const current=await synchronize(message,true);
    if(current===undefined)return;
    protectEdits(current);
    notify(message+" 已重新核对进度，未重复提交。"+(paid&&!rejected?"如需重试，请先核对用量。":"")+readMessage(current));
  }

  async function writeBatch(reason:string,action:()=>Promise<void>){
    await perform(async()=>{
      try{await action()}
      catch(err){await recover(reason,err)}
    });
  }

  useImperativeHandle(reopen,()=> (source,index)=>{
    if(locked.current||disabled)return;
    const reveal=()=>director.current?.scrollIntoView({block:"start"});
    if(run!==null||uncertain||draft){
      fail(draft?"请先完成或取消自用 Skill 导入。":"请先核对已有候选进度。");reveal();return;
    }
    const n=source.episodeNumber;
    if(!confirm((pendingBrief?"未提交的本批导演要求会保留在本页，不用于这次对比。":"")+"为第 "+n+" 集第 "+index+" 组打开拍法对比？保留整集原版，仅为本组建立候选。此步骤免费，不调用模型。对比期间可查看其他集，结束后可新建批次。"))return;
    estimate(undefined);reveal();
    void writeBatch("建立单组对比",async()=>{
      const result=await post<Run>(base+"/reopen",{episodeNumber:n,groupIndex:index,
        expectedContentVersion:source.contentVersion,screenplayUpdatedAt:source.screenplayUpdatedAt});
      accept(checkReopened(result,source,index));
      openFocus(result.id);
    });
  });

  function choose(id:string) {select(id);show("");setDraft(undefined);fail("");notify("")}
  async function read(files:File[]) {
    if(!files.length)return;
    const imported=await readSkillFiles(files);
    show("");estimate(undefined);setDraft(imported);
  }
  function importFiles(el:HTMLInputElement) {
    const files=Array.from(el.files??[]);el.value="";
    void perform(()=>read(files));
  }
  async function plan(episodes:number[]) {
    if(!skill)return;
    estimate(undefined);
    const existing=new Map(boards.map(b=>[b.episodeNumber,b]));
    const versions=Object.fromEntries(episodes.map(n=>[n,existing.get(n)?.updatedAt??""]));
    const expectedBoardVersions=Object.fromEntries(episodes.map(n=>[n,existing.get(n)?.contentVersion??""]));
    const selection={episodes,versions,expectedBoardVersions,screenplayUpdatedAt:script.updatedAt,
      ...(pendingBrief?{directorBrief:pendingBrief}:{}),
      skillId:skill.id,skillVersion:skill.version,targetModel:model.trim(),aspectRatio:ratio};
    estimate(checkQuote(await post<Quote>(base+"/estimate",selection),selection));
  }

  async function saveReviewed(body:{correction:string}|{review:Pick<Review,"videoPrompt"|"sounds">}){
    if(!run)return;
    const updated=checkAdvance(await post<Run>(base+"/advance",{...advanceCursor(run),...body}),run);
    accept(updated);
    if(!updated.error){editCorrection(undefined);editReview(undefined)}
    const current=await synchronize(position(run)+"的核对结果暂时无法完整读取。");
    if(current===undefined){
      if(updated.error)protectEdits(null);
      return;
    }
    if(updated.error){
      if(current?.id!==updated.id||current.revision!==updated.revision||
        (!!current.review!==!!review))protectEdits(current);
    }else if(current?.id===updated.id&&current.revision===updated.revision){
      notify("review" in body?"已按原剧本填入台词并保存本组，未调用模型。请核对后再继续。":
        "已存入本组候选版，未调用模型。任务已暂停，请先预览。");
    }
  }

  async function generate(scope:"all"|"group"|"episode"|GroupLimit="all"){
    let state=run;
    stop.current=false;pause(false);loop(true);
    let completed="";
    try{
      if(!state&&quote){
        if((quote.plan.directorBrief??"")!==pendingBrief)throw Error("导演要求已变化，请重新预估。");
        estimate(undefined);
        state=checkStart(await post<Run>(base+"/start",{...quote.plan,quote:quote.quote}),quote);
        accept(state);setBrief("");show("");
      }
      if(!state)return;
      const current=nextEpisode(state,state.done);
      if(!current)return;
      // Freeze both the request budget and the episode boundary before the first POST.
      const limit=typeof scope==="object"?scope:undefined;
      const until=limit?verifiedStop(limit,current,state.done):
        scope==="episode"?current.end:scope==="group"?state.done+1:state.total;
      if(scope!=="all")target({episode:current.n,last:current.first+until-state.done-1});
      while(state.done<until&&!stop.current){
        const response:Run=await post<Run>(base+"/advance",{...advanceCursor(state),retry:!!state.error});
        state=checkAdvance(response,state);
        accept(state);
        if(state.error)break;
      }
      if(limit&&!state.error&&state.done===until){
        completed=describeLimit(limit)+"已保存。"+(until<state.total?"已按指定位置暂停。":"候选版已完成，请先预览。");
      }else if(scope==="group"&&!state.error&&state.done===until){
        completed="第 "+current.n+" 集第 "+current.first+" 组已保存。"+(until<state.total?"本次仅生成一组，已暂停。":"候选版已完成，请先预览。");
      }else if(scope==="episode"&&!state.error&&state.done===until){
        completed="第 "+current.n+" 集 "+current.count+" 组已全部保存"+(until<state.total?"，已自动暂停，可预览或单集采用。":"，候选版已完成。");
      }
    }catch(err){
      loop(false);
      await recover(state?position(state):"建立候选批次",err,true);
      return;
    }finally{
      loop(false);pause(false);target(undefined);
    }
    const fresh=await synchronize("已收到保存进度，暂时无法核实完整候选版。");
    if(fresh===undefined)return;
    if(fresh?.id!==state.id||fresh.revision!==state.revision){
      notify("批次已在其他窗口变更。"+readMessage(fresh));
    }else if(completed)notify(completed);
  }
  const replace = quote?.plan.episodes.filter(n=>quote.plan.versions[n])??[];
  const next = run && nextEpisode(run,run.done);
  const first = quote && nextEpisode(quote,0);
  const pendingAdoption = run?.plan.episodes.filter(n=>!run.adopted?.includes(n))??[];
  async function updateTake(episodeNumber:number,groupIndex:number,change:TakeChange):Promise<TakeData>{
    if(!run||locked.current||blocked)throw Error("请等待当前操作完成");
    const {action,...params}=change;
    locked.current=true;begin();work(true);busy(true);fail("");notify("");
    try{
      const nextState=await post<Run>(base+"/"+action,{...cursor(run),episodeNumber,groupIndex,...params});
      accept(checkTakeReceipt(run,checkAdvance(nextState,run,true),episodeNumber,groupIndex,change));
      return nextState;
    }catch(err){
      if(err instanceof LocalApiError && err.status===422)throw err;
      // The modal can hold an unsaved direction. Keep it mounted and readable until dismissed.
      freeze("第 "+episodeNumber+" 集第 "+groupIndex+" 组拍法操作未核实。");
      throw Error("请先复制未保存的内容，关闭对比后重新读取进度。没有重复提交。");
    }finally{
      locked.current=false;work(false);busy(false);
    }
  }
  function takeWarning(numbers:number[]){
    return Object.keys(run?.takes??{}).some(key=>numbers.includes(+key.split("/")[0]))?
      "重拍对比只在候选阶段保留。如需留存其他版本，请先在拍法对比中导出。":"";
  }
  const tools:TakeTools|undefined=run?{skillId:run.plan.skillId,missingSkill:run.missingSkill,takes:run.takes,
    directorBrief:run.plan.directorBrief,takeFailures:run.takeFailures,updateTake,retakeGroup:run.retakeGroup,openFocused:()=>openFocus(run.id)}:undefined;
  function applyGroup(version:number){
    if(!run?.retakeGroup)return;
    const n=run.plan.episodes[0],index=run.retakeGroup;
    const source=boards.find(b=>b.episodeNumber===n);
    const expected=run.plan.expectedBoardVersions?.[n];
    if(!source||source.contentVersion!==expected){
      freeze("本集已采用版与重拍前的记录不同。请先核对进度。");return;
    }
    const label="第 "+n+" 集第 "+index+" 组";
    if(!confirm("仅替换"+label+"为版本 "+version+"？本组原有手改将随原版存入分镜历史。其他组保持原样。请重新核对本组素材和视频清单。"+takeWarning([n])))return;
    void writeBatch("采用单组重拍",async()=>{
      const saved=await post<Storyboard[]>(base+"/apply-retake",{...cursor(run),episodeNumber:n,groupIndex:index,version,
        expectedContentVersion:expected,screenplayUpdatedAt:run.plan.screenplayUpdatedAt});
      changed(checkApplied(saved,projectId,run));
      accept(null);check([]);openFocus(undefined);
      notify("已替换"+label+"。其余组保持原样，可从分镜历史恢复原版。请核对本组素材和视频清单。");
    });
  }
  function discard(){
    if(!run)return;
    const question=run.retakeGroup?"结束本组对比？未采用的拍法和暂存回复将被移除，已采用的原版保持不变。":
      "放弃所有尚未采用的候选组？此操作无法撤销。已采用的分镜不变。";
    if(!confirm(question+takeWarning(pendingAdoption)))return;
    void writeBatch("放弃候选版",async()=>{
      const response=await post<{discarded:boolean}>(base+"/discard",cursor(run));
      if(response.discarded!==true)throw Error("放弃候选版未确认");
      accept(null);openFocus(undefined);
      if(run.retakeGroup)notify("已结束对比，原版分镜未改动。");
    });
  }
  async function adoptOne(n:number){
    if(!run || !confirm("仅采用第 "+n+" 集？会替换本集原分镜及手动修改，旧版可在历史中恢复。其他集保持原进度，不发起生成。"+takeWarning([n])))return;
    await writeBatch("采用第 "+n+" 集",async()=>{
      const result=await post<Storyboard[]>(base+"/adopt-episode",{...cursor(run),episodeNumber:n});
      changed(checkPublished(result,projectId,[n]));
      const current=await synchronize("第 "+n+" 集已采用，暂时无法核实剩余进度。");
      if(current===undefined)return;
      if(!current)check([]);
      notify("第 "+n+" 集已采用。"+(current?"剩余候选与暂停进度已保留。":"")+"可在分镜历史中恢复。");
    });
  }
  function generateLimited(limit:GroupLimit){
    void perform(()=>generate(limit));
  }
  function confirmEpisode() {
    if(!run||!next)return;
    const groups = next.first===next.count ? "第 "+next.first+" 组" : "第 "+next.first+" 至 "+next.count+" 组";
    const warning = retryNotice(run);
    if(confirm("仅生成第 "+next.n+" 集"+groups+"？将消耗 "+next.left+" 次文本请求，"+cost(next.left)+"。"+warning+briefNotice+
        (next.end<run.total?"本集完成后自动暂停，不会生成下一集。":"本集完成后可预览并采用候选版。"))){
      void perform(()=>generate("episode"));
    }
  }
  return <section ref={director} className="board-ai" aria-label="AI 导演分镜" data-edit-label={draft?"自用 Skill 导入":"候选回复核对"}
    data-director-edit={!!draft||!!review||correction!==undefined||!!detached} data-director-pending={!!draft || !!pendingBrief || working || run!==null || !!uncertain}>
    {pendingBrief&&<div hidden={!run||pendingBrief===run.plan.directorBrief} data-director-edit="true" data-edit-label="本批导演要求">
      <p>本页还保留着未提交的导演要求，未用于当前候选。请在离开前复制。</p>
      {run&&<pre>{pendingBrief}</pre>}
    </div>}
    <header><h2><Sparkles size={18}/> 分镜头提示词</h2>
      <div className="bd-row">
        <button type="button" className="button secondary compact" disabled={working||disabled} onClick={showEpisodes}>分集查看 · 第 {episode} 集</button>
        <button className="button secondary compact" disabled={working||disabled} onClick={openSkills}><BookOpen size={14}/>管理自用 Skill</button>
        {run!==undefined&&(episodes.some(e=>e.status==="已保存")||
          (!!run?.boards?.length&&!stale&&!run.screenplayUnverified))&&
          <PromptExport projectId={projectId} script={script} boards={boards} run={run}
            disabled={blocked||!!run?.running}/>}
        {configure&&!draft&&<>
        <button className="button secondary compact" disabled={blocked} onClick={()=>input.current?.click()}><Upload size={14}/>导入自用 Skill</button>
        <button className="button secondary compact" disabled={blocked} onClick={()=>folder.current?.click()}><FolderOpen size={14}/>导入文件夹</button></>}
      </div>
    </header>
    {uncertain&&<div className="bd-sync" role="alert">
      <div><strong>进度待核实 · 已停止提交</strong>
        <p>{uncertain} 重新读取只核对本机记录，不调用模型。回执不明时，请在重试前核对用量。</p></div>
      <button className="button secondary compact" disabled={working||disabled} onClick={refresh}>
        {syncing?"正在核对…":"重新读取进度"}</button>
    </div>}
    {detached&&<section className="bd-review">
      <p>批次已变化。刚才的核对内容保留在这里，未套用到下一组。请按需复制。</p>
      <textarea aria-label="上次核对内容" rows={5} readOnly value={detached}/>
      <button className="button secondary compact" onClick={()=>keepDraft("")}>关闭上次核对内容</button>
    </section>}
    {!run&&!configure&&!error&&!uncertain&&<p role="status">{run===undefined?"正在读取分镜进度…":"正在读取导演 Skill…"}</p>}
    <fieldset disabled={blocked||!configure} hidden={!configure}>
      <input ref={input} type="file" hidden multiple accept=".md,.txt" onChange={e=>importFiles(e.target)}/>
      <input ref={folder} type="file" hidden multiple onChange={e=>importFiles(e.target)}/>
      <div hidden={!!draft}><div className="bd-skills" role="radiogroup" aria-label="导演 Skill">
        {skills.map(s=><label key={s.id} className={selected===s.id?"bd-skill chosen":"bd-skill"}>
          <input type="radio" name="director-skill" checked={selected===s.id} onChange={()=>choose(s.id)}/>
          <strong>{s.name}</strong>
          <span>{descriptions[s.id]??"自用 Skill · 本机保存"}</span>
          {selected===s.id&&<Check size={15}/>}
        </label>)}
      </div>
      {skill && !skill.builtin && <div className="bd-row">
          <button className="button secondary compact" onClick={()=>void perform(async()=>show(preview?"":(await request<{text:string}>(library+"/"+skill.id,{cache:"no-store"})).text))}><BookOpen size={14}/>{preview?"收起":"预览"}</button>
          <button className="button secondary compact" onClick={()=>{if(confirm("删除本机的「"+skill.name+"」？如有关联的候选版，将保留规则。已采用的分镜不受影响。"))void perform(async()=>{
            await request(library+"/"+skill.id,{method:"DELETE"});setSkills(skills.filter(s=>s.id!==selected));choose("v8");
          })}}><Trash2 size={14}/>删除</button>
      </div>}
      </div>
      <p>支持 UTF-8 的 .md、.txt 或纯文本文件夹，最多 32 个文件，共 48 KiB。自用 Skill 保存在本机，确认生成时才将所选规则和相关剧本发给文本模型。请勿导入密钥。</p>
      {preview&&<pre>{preview}</pre>}
      {draft?<div className="bd-panel" data-board-setup="skill">
        <label>自用名称<input maxLength={60} value={draft.name} onChange={e=>setDraft({...draft,name:e.target.value})}/></label>
        <pre>{orderedFiles(draft.files).map(([name,text])=>name+"\n"+text).join("\n\n")}</pre>
        <div className="bd-row"><button className="button primary" disabled={!draft.name.trim()} onClick={()=>void perform(async()=>{
          const saved=await post<Skill>(library,draft);setSkills([...skills,saved]);choose(saved.id);notify("已保存并选用 "+saved.name)
        })}>保存并选用</button><button className="button secondary" onClick={()=>setDraft(undefined)}>取消导入</button></div>
      </div>:<>
        <BatchEpisodes episodes={episodes} checked={checked} check={check}/>
        <div className="bd-row bd-config">
          <label>目标视频模型<input maxLength={160} placeholder="通用视频" value={model} onChange={e=>setModel(e.target.value)}/></label>
          <label>画幅<select value={ratio} onChange={e=>setRatio(e.target.value as StoryboardAspectRatio)}>
            <option value="16:9">16:9 横屏</option><option value="9:16">9:16 竖屏</option>
          </select></label>
          <label>参考单价（元/请求，可选）<input type="number" placeholder="未知" min="0" step="any" value={unit} onChange={e=>price(e.target.value)}/></label>
        </div>
        {savedSettings&&<div className="bd-row">
          <p>第 {episode} 集已保存的设置为 {savedSettings.targetModel||"通用视频"} · {savedSettings.aspectRatio}。</p>
          <button className="button secondary compact" type="button" onClick={()=>{
            setModel(savedSettings.targetModel);setRatio(savedSettings.aspectRatio);
          }}>沿用本集设置</button>
        </div>}
        {configure&&<DirectorBrief note={directorNote} value={brief} update={value=>{
          setBrief(value);estimate(undefined);fail("");notify("");
        }}/>}
        <div className="bd-row bd-start">
          <button className="button primary" disabled={!checked.length||!skill} onClick={()=>void perform(()=>plan(checked))}><Sparkles size={15}/>批量生成分镜头提示词（{checked.length} 集）</button>
          <div className="be-single">
            <label><span>单集</span>
              <select aria-label="单集生成目标" value={episode} onChange={e=>selectEpisode(+e.target.value)}>
                {episodes.map(e=><option key={e.number} value={e.number}>第 {e.number} 集{e.title?" · "+e.title:""} · {e.status}{e.edited?" · 手改":""}</option>)}
              </select>
            </label>
            <button className="button secondary" disabled={!skill} onClick={()=>void perform(()=>plan([episode]))}>仅生成当前第 {episode} 集</button>
          </div>
          <p>先预估，确认后消耗文本额度。单集与下方查看的集数同步，批量只按勾选范围。</p>
        </div>
      </>}
      {quote&&<div className="bd-panel" data-board-setup="quote" role="status">
        <strong>{quote.skillName} · {range(quote.plan.episodes)} · {quote.plan.targetModel||"通用视频"} · {quote.plan.aspectRatio} · 24 fps</strong>
        <BoundBrief value={quote.plan.directorBrief} preview/>
        <p>预计 {quote.total} 组，{quote.total} 次文本请求 · {cost(quote.total)}。失败重试可能另计。</p>
        <p>先生成候选版。{replace.length?"采用时将替换"+range(replace)+"的现有分镜（含手动编辑），旧版可恢复。":"所选集尚无分镜。"}</p>
        <DirectorLimit key={quote.quote} batch={quote} slot={first} script={script} unit={unit}
          disabled={blocked} onGenerate={generateLimited}>
        {first&&first.count>1&&<button type="button" className="button secondary" onClick={()=>{
          if(confirm("先试第 "+first.n+" 集第 1 组？使用「"+quote.skillName+"」生成正式候选，消耗 1 次文本请求，"+cost(1)+"。保存后自动暂停，续做时不会重做这一组。"+briefNotice))void perform(()=>generate("group"))
        }}>先试第 1 组 · 1 次请求</button>}
        {first&&first.end<quote.total&&<button className="button secondary" onClick={()=>{
          if(confirm("先生成第 "+first.n+" 集，完成后自动暂停。将消耗 "+first.left+" 次文本请求，"+cost(first.left)+"。"+briefNotice+"确认生成？"))void perform(()=>generate("episode"))
        }}>先生成第 {first.n} 集后暂停 · {first.left} 次请求</button>}
        <button className="button primary" onClick={()=>{
          if(!briefNotice||confirm("确认生成"+range(quote.plan.episodes)+"，共 "+quote.total+" 次文本请求？"+briefNotice))void perform(generate)
        }}>确认生成{first&&first.end<quote.total?"全部":""} · 消耗文本额度</button>
        <button className="button secondary" onClick={()=>estimate(undefined)}>取消</button>
        </DirectorLimit>
      </div>}
    </fieldset>
    {run&&<div className="bd-panel bd-run">
      <div className="bd-run-head">
        <strong>{run.skillName}</strong>
        <span>{range(run.plan.episodes)}　·　{run.plan.targetModel||"通用视频"}　·　{run.plan.aspectRatio}</span>
        {!uncertain&&!looping&&!review&&correction===undefined&&<button type="button"
          className="button secondary compact" disabled={blocked} onClick={refresh}>同步进度</button>}
        <b className={run.error||uncertain?"bd-warn":""}>{uncertain?"待核实":run.error?"需要核对":looping||run.running?"生成中":next?"已暂停":run.retakeGroup?"单组对比":"待采用"}</b>
      </div>
      <BoundBrief value={run.plan.directorBrief}/>
      {stale&&<p role="alert">当前剧本与生成时的版本不符，已停止对照、续做和采用。仍可查看或导出候选，请重新打开作品核对剧本。</p>}
      {!stale&&run.screenplayUnverified&&<p role="alert">无法核实旧任务的剧本与文本模型设置。已暂停续做和采用，请核对设置后同步进度。仍可逐集预览和导出候选。</p>}
      {!unverified&&run.missingSkill&&<p role="alert">本机缺少这批分镜绑定的自用规则。请在「管理自用 Skill」恢复原版本。已生成的候选仍可预览和采用。</p>}
      {!uncertain&&run.taking&&<p role="status">正在重拍第 {run.taking.split("/")[0]} 集第 {run.taking.split("/")[1]} 组 · {run.takingSkill?.name??run.skillName}，批次暂停。</p>}
      {run.retakeGroup?<FocusedTake run={run} tools={tools!} disabled={blocked||unverified||run.running} canDiscard={!blocked&&!run.running}
        show={focusDialog===run.id} close={()=>openFocus(undefined)} apply={applyGroup} discard={discard}/>:<>
      <progress value={run.done} max={run.total}/>
      {uncertain?<p role="status">上次核实 · {run.done}/{run.total} 组已保存{next?" · 下一组为"+position(run):""}</p>:!run.taking&&<p role="status">{run.done}/{run.total} 组已保存 · {next?(looping||run.running?"正在生成":"已暂停，下次从")+"第 "+next.n+" 集第 "+next.first+" 组"+(looping||run.running?"":" 继续"):"候选版已完成，等待采用"} · 剩余 {run.total-run.done} 次请求</p>}
      {next&&<p className="bd-episode">第 {next.n} 集已保存 {next.first-1}/{next.count} 组{stopPoint?.episode===next.n&&
        (stopPoint.last<next.count?" · 第 "+stopPoint.last+" 组完成后自动暂停":next.end<run.total?" · 本集完成后自动暂停":"")}</p>}
      {!!run.adopted?.length&&<p>{range(run.adopted)}已采用，本批次不会再次覆盖。</p>}
      {run.error&&!uncertain&&!looping&&<DirectorRecovery run={run} slot={next??undefined}
        script={unverified?undefined:script} canResume={!unverified&&!run.missingSkill&&!run.running}/>}
      {run.repairText&&!run.review&&!looping&&<div className="bd-review">
        {correction===undefined?<button className="button primary" disabled={generationBlocked} onClick={()=>editCorrection(run.repairText)}>查看暂存回复 · 免费核对</button>:
          <fieldset disabled={blocked||run.running||run.missingSkill}>
            <DirectorCorrection original={run.repairText} value={correction} update={editCorrection} error={run.error}/>
            <div className="bd-row">
              <button className="button primary" disabled={unverified||!correction.trim()} onClick={()=>void writeBatch("保存核对内容",()=>saveReviewed({correction}))}>本地校验并保存 · 免费</button>
              <button className="button secondary" onClick={()=>editCorrection(undefined)}>取消修改</button>
            </div>
          </fieldset>}
      </div>}
      {run.review&&!looping&&<div className="bd-review">
        {review?<fieldset disabled={blocked||run.running||run.missingSkill}>
          <strong>剧本原声 · 平台将自动填入</strong>
          <pre>{run.review.lines.join("\n")}</pre>
          <label>视频提示词 · 保留拍法、表演和音效，移除重复的原话和引号
            <textarea rows={7} maxLength={25000} value={review.videoPrompt} onChange={e=>editReview({...review,videoPrompt:e.target.value})}/>
          </label>
          {review.sounds.map((sound,i)=><label key={i}>第 {i+1} 镜声音 · 只保留音效和语气
            <textarea rows={2} value={sound} onChange={e=>editReview({...review,sounds:review.sounds.map((v,j)=>i===j?e.target.value:v)})}/>
          </label>)}
          <div className="bd-row">
            <button className="button primary" disabled={unverified||!review.videoPrompt.trim()||review.sounds.some(s=>!s.trim())} onClick={()=>void writeBatch("保存原声核对",()=>saveReviewed({review:{videoPrompt:review.videoPrompt,sounds:review.sounds}}))}>本地核对并保存本组</button>
            <button className="button secondary" onClick={()=>editReview(undefined)}>取消修改</button>
          </div>
        </fieldset>:<button className="button primary" disabled={generationBlocked} onClick={()=>editReview(run.review)}>核对暂存回复 · 免费</button>}
      </div>}
      {looping?<button className="button secondary" disabled={pausing} onClick={()=>{stop.current=true;pause(true)}}><Pause size={14}/>{pausing?"等待当前组完成…":"本组完成后暂停"}</button>:<>
        {!review&&correction===undefined&&<DirectorLimit key={run.id+":"+run.revision} batch={run}
          slot={next??undefined} script={script} unit={unit} price={price} disabled={generationBlocked}
          onGenerate={generateLimited}>
          {next&&<button className={run.error&&!heldReply&&!uncertainCharge(run)?"button primary":"button secondary"} disabled={generationBlocked} onClick={()=>{
            if(confirm("只请求第 "+next.n+" 集第 "+next.first+" 组，完成后暂停。将消耗一次文本请求，"+cost(1)+"。"+retryNotice(run)+briefNotice))void perform(()=>generate("group"))
          }}>{run.error?"只重试本组":"仅生成下一组"} · 1 次请求</button>}
          {next?<><button className={run.error?"button secondary":"button primary"} disabled={generationBlocked} onClick={confirmEpisode}>仅生成第 {next.n} 集 · {next.left} 次请求</button>
          {next.end<run.total&&<button className="button secondary" disabled={generationBlocked} onClick={()=>{if(confirm("继续全部剩余 "+(run.total-run.done)+" 组，将消耗文本额度，跨集不停。"+cost(run.total-run.done)+"。"+(retryNotice(run)||"若上次回执不明，重试可能重复计费。")+briefNotice+"确认继续？"))void perform(generate)}}>续做全部 · {run.total-run.done} 次请求</button>}</>
          :<button className="button primary" disabled={blocked||unverified||run.running} onClick={()=>{if(confirm("采用"+range(pendingAdoption)+"候选版？仅替换这些集的现有分镜（含手动编辑），旧版保存在分镜历史。"+takeWarning(pendingAdoption)))void writeBatch("采用候选版",async()=>{
            const published=await post<Storyboard[]>(base+"/adopt",cursor(run));
            changed(checkPublished(published,projectId,pendingAdoption));accept(null);check([]);notify("已采用 "+run.skillName+"，旧版可在分镜历史中恢复。")
          })}}>采用候选版</button>}
          <button className="button secondary bd-discard" disabled={blocked||run.running} onClick={discard}>放弃候选版</button>
        </DirectorLimit>}
      </>}
      </>}
    </div>}
    {notice&&!uncertain&&<p role="status">{notice}</p>}
    {run?.boards?.length&&!looping?<DirectorReview candidate={candidate} boards={run.boards}
      episodes={!stale&&!run.screenplayUnverified&&script.updatedAt===run.plan.screenplayUpdatedAt?script.episodes:[]} counts={run.counts} skill={run.skillName}
      tools={tools!} disabled={blocked||unverified||run.running||!!review||correction!==undefined} adopt={n=>void adoptOne(n)}/>:null}
    {error&&!uncertain&&<p role="alert">{error} <button className="button secondary compact" disabled={blocked}
      onClick={refresh}>重新读取进度</button></p>}
  </section>
}
