import { useEffect, useRef, useState } from "react";
import { Check, Download, RefreshCw, X } from "lucide-react";
import type { StoryboardGroup } from "../types";
import {request} from "../lib/api";
import {skillPath, type Skill} from "../lib/directorSkills";
import { BoundBrief } from "./DirectorBrief";
import { DirectorCorrection } from "./DirectorCorrection";
import "./directorTakes.css";

type Version={group:StoryboardGroup; note:string};
type Slot={active:number;versions:Version[]};
type Failure={skill?:Skill;error:string;text?:string;note?:string};
export type TakeData={
  takes?:Record<string,Slot>;
  takeFailures?:Record<string,Failure>;
  taking?:string; takingSkill?:Skill;
};
export type TakeChange=
  |{action:"retake";note:string;confirmOneRequest:true;skill?:Skill}
  |{action:"select-take";version:number}
  |{action:"repair-take";correction:string};
export type TakeTools=TakeData & {
  directorBrief?:string; retakeGroup?:number; openFocused?:()=>void;
  skillId:string; missingSkill?:boolean;
  updateTake:(episodeNumber:number,groupIndex:number,change:TakeChange)=>Promise<TakeData>;
};
type Props={
  skill:string; episode:number; group:StoryboardGroup; tools:TakeTools;
  disabled:boolean; close:()=>void;
};

function downloadTakes(versions:Version[],active:number,title:string,base:string) {
  const lines=versions.map(({note,group},i)=>
    "版本 "+(i+1)+(active===i+1?"（当前）":"")+" · "+(group.takeSkill?.name??base)+"  "+note+"\n"+group.videoPrompt);
  const href=URL.createObjectURL(new Blob(["\uFEFF",title+"\n\n",lines.join("\n\n")],{type:"text/plain;charset=utf-8"}));
  const a=document.createElement("a");
  a.href=href;
  a.download=title+"-拍法对比.txt";
  a.click();
  window.setTimeout(()=>URL.revokeObjectURL(href),30000);
}

function TakeCard({version,current,fields,base}:{base:string;version:Version;current:boolean;fields:boolean}) {
  const {group,note}=version;
  return <article className={current?"bdt-current":""}>
    <div><b>{current?"当前候选":"对比版本"}</b><span>{group.segments.length} 镜 · {group.durationSeconds} 秒</span></div>
    <p className="bdt-origin">{group.takeSkill?.name??base}</p>
    {note&&<p>{note}</p>}
    <section tabIndex={0}>
      {!fields?group.videoPrompt:<>
        <h4>首帧</h4>{group.firstFrameLock}
        <h4>空间</h4>{group.spatialRelations}
        {group.segments.map((seg,i)=><div key={i}>
          <h4>{seg.startSeconds}–{seg.endSeconds} 秒 · 镜头 {i+1}</h4>
          {seg.camera} · {seg.motionVisual}<br/>{seg.action} {seg.expression}<br/>{seg.sound}
        </div>)}
      </>}
    </section>
  </article>
}

export function DirectorTakes({skill,episode,group,tools,disabled,close}:Props) {
  const dialog=useRef<HTMLDialogElement>(null);
  const pending=useRef(false);
  const slot=episode+"/"+group.index;
  const failure=tools.takeFailures?.[slot];
  const saved=tools.takes?.[slot];
  const versions=saved?.versions??[{group,note:tools.retakeGroup?"已采用的原版":"初版"}];
  const active=saved?.active??1;
  const [pick,select]=useState<number>();
  const [note,write]=useState("");
  const [fix,correct]=useState<string>();
  const [message,report]=useState("");
  const [error,warn]=useState("");
  const [fields,showFields]=useState(false);
  const [processing,process]=useState(false);
  const [catalog,setCatalog]=useState<Skill[]>();
  const [selected,setSelected]=useState<Skill>();
  const [reading,read]=useState(false);
  const locked=disabled||processing||reading;
  async function options(){
    if(locked)return;
    read(true);warn("");
    try{
      const items=await request<Skill[]>(skillPath,{cache:"no-store",signal:AbortSignal.timeout(12000)});
      if(!Array.isArray(items)||!items.length||new Set(items.map(s=>s.id)).size!==items.length||
        !items.every(s=>s&&typeof s.name==="string"&&s.name.trim()&&typeof s.builtin==="boolean"
          &&/^(v8|h8|a8|user-[a-f0-9]{32})$/.test(s.id)&&/^[a-f0-9]{64}$/.test(s.version)))throw Error();
      setCatalog(items.filter(s=>s.id!==tools.skillId).map(({id,name,version,builtin})=>({id,name,version,builtin})));
    }catch{warn("无法读取可选 Skill，未提交任何生成请求。")}
    finally{read(false)}
  }
  const alternative=pick&&pick!==active&&versions[pick-1]?pick:active===versions.length?active-1:versions.length;
  const title="第 "+episode+" 集第 "+group.index+" 组";
  useEffect(()=>{
    const el=dialog.current!;
    el.showModal();
    return ()=>el.close();
  },[]);
  function leave(){
    if(pending.current)return;
    if((note.trim()||fix!==undefined)&&!confirm("放弃未提交的修改？已保存的版本会保留。"))return;
    close();
  }
  async function submit(change:TakeChange){
    if(pending.current||locked)return;
    if(change.action==="retake"){
      const name=change.skill?.name??skill;
      if(!confirm("为"+title+"使用「"+name+"」生成另一版？仅消耗 1 次文本请求。"+
        "所选规则、相关剧本和修改方向会发送给文本模型。新版本只供对比，不会替换当前候选或继续批次。"+
        (tools.directorBrief?"本批导演要求也会一并发送。":"")+
        (change.skill?"后续组仍使用「"+skill+"」。":"")+(failure?"上次请求可能已计费。":"")))return;
    }
    pending.current=true;process(true);report("");warn("");
    try{
      const updated=await tools.updateTake(episode,group.index,change);
      if(change.action==="select-take"){
        select(active);
        report("已切换本组候选，仍可切回。其他组和已采用分镜未改动。");
      }else if(!updated.takeFailures?.[slot]){
        select(updated.takes?.[slot]?.versions.length);
        correct(undefined);write("");setSelected(undefined);
        report("已保存新拍法，当前候选未改变。可对比后再切换。");
      }
    }catch(err){warn(err instanceof Error?err.message:"操作未完成，请重新读取进度")}
    finally{pending.current=false;process(false)}
  }
  return <dialog ref={dialog} className="bdt" aria-labelledby="bdt-title"
    data-edit-label={title+"拍法对比"} data-director-edit={!!note.trim()||fix!==undefined} onCancel={e=>{e.preventDefault();leave()}}>
    <div className="bdt-bar">
      <h3 id="bdt-title">{title} · 拍法对比</h3>
      <button aria-label="关闭拍法对比" className="button compact secondary" disabled={processing} onClick={leave}><X size={15}/></button>
    </div>
    <p>{tools.retakeGroup?"本集导演":"批次导演"} · {skill}。沿用原剧本、画幅和时长。{tools.retakeGroup?
      "版本 1 是已采用的原版。切换后请关闭对比，确认采用才会替换这一组。":"切换只影响本组候选，采用整集前可反复对比。"}采用或放弃后仅保留已采用结果。</p>
    <BoundBrief value={tools.directorBrief}/>
    {versions.length>1&&<div className="bdt-bar">
      <span>当前为版本 {active}</span>
      <select aria-label="选择对比版本" value={alternative} disabled={locked} onChange={e=>select(+e.target.value)}>
        {versions.map((v,i)=>i+1!==active&&<option key={i} value={i+1}>版本 {i+1} · {v.group.takeSkill?.name??skill} · {v.note.slice(0,24)||"重新生成"}</option>)}
      </select>
      <button className="button secondary compact" onClick={()=>showFields(!fields)}>{fields?"对比提示词":"对比逐镜调度"}</button>
      <button className="button secondary compact" onClick={()=>downloadTakes(versions,active,title,skill)}><Download size={14}/>导出全部版本</button>
    </div>}
    <div className="bdt-grid">
      <TakeCard base={skill} key={"a"+active} version={versions[active-1]} current fields={fields}/>
      {alternative>0&&<TakeCard base={skill} key={"b"+alternative} version={versions[alternative-1]} current={false} fields={fields}/>}
    </div>
    {error&&<p role="alert">{error}</p>}
    {message&&<p role="status">{message}</p>}
    {failure&&<p role="alert">上一版重拍未通过。{failure.error} {failure.text&&"暂存回复使用「"+(failure.skill?.name??skill)+"」。"}已保留当前候选，重试可能重复计费。</p>}
    {fix!==undefined&&failure?.text?<fieldset className="bd-review" disabled={locked}>
      <DirectorCorrection value={fix} original={failure.text} update={correct} error={failure.error}/>
      <div className="bdt-bar">
        <button className="button primary" disabled={!fix.trim()} onClick={()=>void submit({action:"repair-take",correction:fix})}>校验重拍回复 · 免费</button>
        <button className="button secondary" onClick={()=>correct(undefined)}>取消修正</button>
      </div>
    </fieldset>:<>
      <div className="bdt-rule">
        {catalog?<label>本次重拍 Skill
          <select value={selected?.id??""} disabled={locked} onChange={e=>{
            setSelected(catalog.find(s=>s.id===e.target.value));report("");warn("");
          }}>
            <option value="">沿用批次 · {skill}</option>
            {catalog.map(s=><option key={s.id} value={s.id}>{s.builtin?"内置":"自用"} · {s.name}</option>)}
          </select>
        </label>:<>
          <strong>本次重拍 · {skill}</strong>
          <button type="button" className="button secondary compact" disabled={locked||tools.missingSkill}
            onClick={()=>void options()}>{reading?"读取中…":"换用其他 Skill"}</button>
        </>}
        {catalog&&<p>{selected?"仅本次使用「"+selected.name+"」。后续组仍使用「"+skill+"」。":"沿用原导演。"}选择后点击重拍，确认费用才会生成。</p>}
      </div>
      <label>修改方向（可选）
        <textarea maxLength={600} rows={2} value={note} readOnly={locked} placeholder="例如，镜头停在听者脸上，最后一秒再切回说话人" onChange={e=>write(e.target.value)}/>
      </label>
      <div className="bdt-bar">
        {failure?.text&&<button className="button secondary" disabled={locked} onClick={()=>correct(failure.text)}>核对重拍回复 · 免费</button>}
        <button className={"button "+(alternative>0?"secondary":"primary")} disabled={locked||tools.missingSkill}
          onClick={()=>void submit({action:"retake",note:note.trim(),confirmOneRequest:true,skill:selected})}>
          <RefreshCw size={14}/>{processing?"正在处理…":"重拍本组 · 1 次文本请求"}
        </button>
        {alternative>0&&<button className="button primary" disabled={locked} onClick={()=>void submit({action:"select-take",version:alternative})}>
          <Check size={15}/>切换到版本 {alternative} · 免费
        </button>}
      </div>
    </>}
  </dialog>
}
