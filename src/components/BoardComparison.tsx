import {useState} from "react";
import type {Storyboard,StoryboardGroup} from "../types";
import {Copy} from "lucide-react";

const tabs=["视频提示词","镜头与声音","本集设定"] as const;
type Tab=typeof tabs[number];
type Board=Storyboard|null|undefined;

function origin(b:Board){
  if(!b)return "无分镜";
  const name=b.directorSkill?.name || (b.model.startsWith("local-screenplay-compiler")?"旧版草稿":"已有分镜");
  return name+(b.manuallyEdited?" · 手动修改":"");
}
function settings(b:Board){
  return !b?"":[origin(b),b.episodeTitle,b.targetModel+" · "+b.aspectRatio+" · "+b.fps+" fps",
    "全长 "+b.totalSeconds+" 秒 · "+b.groups.length+" 组",b.styleBible,...b.continuityNotes].join("\n");
}
function shots(g?:StoryboardGroup){
  if(!g)return "";
  return [g.purpose,g.hookType,g.metadata,g.sceneDescription,
    "出镜 · "+g.subjects.join("、"),"首帧 · "+g.firstFrameLock,"空间 · "+g.spatialRelations,
    "镜头 · "+g.cameraLanguage,"情绪 · "+g.emotionalTurn,"对白 · "+g.keyDialogue,
    ...g.segments.map((s,i)=>["镜头 "+(i+1)+" · "+s.startSeconds+"–"+s.endSeconds+" 秒",
      s.camera,s.motionVisual,s.action,s.expression,s.environment,s.effects,"声音 · "+s.sound].join("\n")),
    g.qualityBase,g.visualStyle,g.actionTimeline,g.negativePrompt,g.generationParams].join("\n\n");
}
function timing(g:StoryboardGroup){return "第 "+g.sceneIndex+" 场 · "+g.startSeconds+"–"+g.endSeconds+" 秒"}
function resolve(b:Board,n:number){return b?.groups.find(g=>g.index===n)}
function diffLabel(a?:StoryboardGroup,b?:StoryboardGroup){
  if(!a)return "仅当前版";
  if(!b)return "仅历史版";
  const labels=[];
  if(timing(a)!==timing(b))labels.push("时间或场次");
  if(a.takeSkill?.id!==b.takeSkill?.id||a.takeSkill?.version!==b.takeSkill?.version)labels.push("本组导演");
  if(a.videoPrompt!==b.videoPrompt)labels.push("提示词");
  if(shots(a)!==shots(b))labels.push("镜头细节");
  if(JSON.stringify(a.authoredAssetIds??[])!==JSON.stringify(b.authoredAssetIds??[]))labels.push("素材绑定");
  return labels.join("、");
}
function highlighted(value:string,other:string){
  if(value===other||!other)return value;
  // Highlight the changed span, preserving complete Unicode characters.
  const here=Array.from(value), there=Array.from(other);
  let begin=0,end=0;
  const length=Math.min(here.length,there.length);
  while(begin<length&&here[begin]===there[begin])begin++;
  while(end<length-begin&&here[here.length-1-end]===there[there.length-1-end])end++;
  const stop=here.length-end;
  return <>{here.slice(0,begin).join("")}<mark>{here.slice(begin,stop).join("")}</mark>{here.slice(stop).join("")}</>;
}
function Side({label,board,group,tab,other}:{label:string;board:Board;group?:StoryboardGroup;tab:Tab;other:string}){
  const [status,setStatus]=useState("");
  async function copy(){
    if(!group)return;
    try{await navigator.clipboard.writeText(group.videoPrompt);setStatus("已复制")}
    catch{setStatus("请手动选择正文复制")}
  }
  const value=tab===tabs[2]?settings(board):tab===tabs[1]?shots(group):group?.videoPrompt;
  return <article aria-label={label}>
    <header><strong>{label}</strong><span>{origin(board)}</span>
      {group&&tab===tabs[0]&&<button className="button secondary compact" onClick={()=>void copy()}
        aria-label={"复制"+label+"提示词"}><Copy size={14}/>{status||"复制"}</button>}</header>
    {tab!==tabs[2]&&group&&<small>{timing(group)}{group.takeSkill&&" · 本组导演 "+group.takeSkill.name} · {group.purpose}</small>}
    <div tabIndex={0} className="bh-body">{!board?"本集没有分镜":!value?"此版没有这一组":highlighted(value,other)}</div>
  </article>
}

export function BoardComparison({current,archived}:{current?:Storyboard;archived:Storyboard|null}){
  const [index,choose]=useState<number>();
  const [onlyChanges,filter]=useState(false);
  const [tab,setTab]=useState<Tab>(tabs[0]);
  const keys=Array.from(new Set([...(current?.groups??[]),...(archived?.groups??[])].map(g=>g.index))).sort((a,b)=>a-b);
  const differences=new Map(keys.map(n=>[n,diffLabel(resolve(archived,n),resolve(current,n))]));
  const changed=keys.filter(n=>differences.get(n));
  const visible=onlyChanges?changed:keys;
  const selected=index&&visible.includes(index)?index:changed[0]??keys[0];
  const a=resolve(archived,selected), b=resolve(current,selected);
  const value=(board:Board,group?:StoryboardGroup)=>tab===tabs[2]?settings(board):tab===tabs[1]?shots(group):group?.videoPrompt??"";
  const differentTiming=a&&b&&timing(a)!==timing(b);
  return <>
    <div className="bh-controls">
      {!!keys.length&&<select disabled={tab===tabs[2]} aria-label="对比分镜组" value={selected} onChange={e=>choose(+e.target.value)}>
        {visible.map(n=><option key={n} value={n}>第 {n} 组 · {differences.get(n)||"一致"}</option>)}
      </select>}
      <span>共 {keys.length} 组 · {changed.length} 组不同</span>
      {!!changed.length&&changed.length!==keys.length&&<label><input type="checkbox" checked={onlyChanges}
        disabled={tab===tabs[2]} onChange={e=>filter(e.target.checked)}/>只看有变化的组</label>}
    </div>
    <div className="bh-tabs">{tabs.map(t=><button key={t} aria-pressed={tab===t} onClick={()=>setTab(t)}>
      {t}{t===tabs[2]&&settings(current)!==settings(archived)?" · 有变化":""}</button>)}</div>
    {differentTiming&&tab!==tabs[2]&&<p className="bh-warning">两版分段或场次不同，以下按组号并排显示。请核对时间范围。</p>}
    <section className="bh-compare" key={selected+tab}>
      <Side board={current} group={b} label="当前版" tab={tab} other={value(archived,a)}/>
      <Side board={archived} group={a} label="历史版" tab={tab} other={value(current,b)}/>
    </section>
  </>
}
