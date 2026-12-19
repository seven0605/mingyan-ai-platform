import { useEffect, useRef, useState } from "react";
import { ArrowLeft, ArrowUpRight, BookOpen, FileText, FolderOpen, LockKeyhole, Pencil, RefreshCw, Search, Trash2, Upload } from "lucide-react";
import { request } from "../lib/api";
import { orderedFiles, readSkillFiles, skillPath, type Skill, type SkillDraft } from "../lib/directorSkills";
import "./skillLibrary.css";

type Link = {id:string; name:string; done:number; total:number; trash:boolean};
type Entry = Skill & {projects:Link[]; missing:boolean; conflict?:boolean};
type Inventory = {items:Entry[]; incomplete:boolean};
type Draft = SkillDraft & {restore?:Entry; paste?:boolean};
type Props = {projectId:string; back:()=>void; open:(id:string)=>void};

const inventory=()=>request<Inventory>(skillPath+"/manage",{cache:"no-store",signal:AbortSignal.timeout(12000)});

export default function SkillLibrary({projectId,back,open}:Props){
  const [library,update]=useState<Inventory>();
  const [selected,select]=useState("");
  const [search,filter]=useState("");
  const [preview,show]=useState("");
  const [draft,edit]=useState<Draft>();
  const [busy,work]=useState(false);
  const [failure,fail]=useState("");
  const [notice,report]=useState("");
  const [scope,limit]=useState("all");
  const lock=useRef(false);
  const file=useRef<HTMLInputElement>(null);
  const folder=useRef<HTMLInputElement>(null);
  const target=useRef<Entry|undefined>(undefined);
  const detail=useRef<HTMLElement>(null);

  useEffect(()=>{
    let active=true;
    folder.current?.setAttribute("webkitdirectory","");
    void inventory().then(data=>{
      if(!active)return;
      update(data);
      select(data.items.find(s=>s.projects.some(p=>p.id===projectId))?.id??"");
    }).catch(()=>{if(active)fail("未能读取自用 Skill 库。请刷新后重试。")});
    return ()=>{active=false};
  },[projectId]);

  const all=library?.items??[];
  const visible=all.filter(s=>(scope==="all" || (scope==="used"?s.projects.length:s.missing))
    && [s.name,...s.projects.map(p=>p.name)].some(t=>t.toLowerCase().includes(search.trim().toLowerCase())));
  const current=visible.find(s=>s.id===selected)??visible.find(s=>s.missing)??visible[0];
  const missing=all.filter(s=>s.missing).length;
  const locked=busy||!!draft;
  const files=draft?orderedFiles(draft.files):[];
  const bytes=files.reduce((n,[,text])=>n+new TextEncoder().encode(text).length,0);

  function focusPanel(){
    requestAnimationFrame(()=>{
      detail.current?.focus({preventScroll:true});
      if(window.matchMedia("(max-width:850px)").matches)detail.current?.scrollIntoView({block:"start"});
    });
  }
  async function perform(action:()=>Promise<void>){
    if(lock.current)return;
    lock.current=true;work(true);fail("");report("");
    try{await action()}
    catch(e){fail(e instanceof Error?e.message:"操作未完成，请刷新核对。")}
    finally{lock.current=false;work(false)}
  }
  function reset(){show("");fail("");report("")}
  function chooseFiles(el:HTMLInputElement|null,entry?:Entry){
    target.current=entry;
    el?.click();
  }
  function read(el:HTMLInputElement){
    const list=Array.from(el.files??[]), restore=target.current;
    el.value="";
    if(!list.length)return;
    void perform(async()=>{
      const data=await readSkillFiles(list);
      show("");
      edit({...data,name:restore?.name??data.name,restore});
      focusPanel();
    });
  }
  async function refresh(){
    const next=await inventory();
    update(next);show("");
  }
  async function save(){
    if(!draft)return;
    const {restore,name,files}=draft;
    const saved=await request<Skill>(skillPath+(restore?"/"+restore.id+"/restore":""),{
      method:"POST",body:JSON.stringify({name,files}),
    });
    edit(undefined);select(saved.id);filter("");limit("all");
    report(restore?"已恢复原规则。进度未改变，未发起续做。":"已保存到本机，可在分镜工作台选用。");
    await refresh();
  }
  async function remove(item:Entry){
    if(!confirm("删除本机的「"+item.name+"」？已采用的分镜会保留。"))return;
    await request(skillPath+"/"+item.id,{method:"DELETE"});
    show("");select("");report("已删除本机规则。");
    await refresh();
  }
  return <main className="sl-page" data-director-edit={!!draft} data-edit-label="自用 Skill 导入" data-director-busy={busy}>
    <button className="text-action sl-back" onClick={back}><ArrowLeft size={15}/>分镜工作台</button>
    <header className="sl-head">
      <h1>自用 Skill 库</h1>
      <div className="sl-row">
        <button className="button secondary compact" disabled={locked||!library} onClick={()=>{
          reset();edit({name:"",files:{"SKILL.md":""},paste:true});focusPanel();
        }}><Pencil size={15}/>粘贴规则</button>
        <button className="button secondary compact" disabled={locked||!library} onClick={()=>chooseFiles(folder.current)}>
          <FolderOpen size={15}/>导入文件夹</button>
        <button className="button primary compact" disabled={locked||!library} onClick={()=>chooseFiles(file.current)}>
          <Upload size={15}/>导入文件</button>
        <input type="file" ref={file} hidden multiple accept=".md,.txt" onChange={e=>read(e.target)}/>
        <input type="file" ref={folder} hidden multiple onChange={e=>read(e.target)}/>
      </div>
    </header>
    <p className="sl-info"><LockKeyhole size={16}/>自用规则仅在本机保存。确认生成时，所选规则和相关剧本会发送给文本模型。请勿导入密钥。</p>
    <p>支持 UTF-8 的 .md、.txt，最多 32 个文件，共 48 KiB。根目录的 SKILL.md 排在首位，其余按文件路径排序。</p>
    {library?.incomplete&&<p role="alert">部分项目的候选信息暂时无法读取。为保留进度，已暂停删除。</p>}
    <div className="sl-layout">
      <aside className="sl-list" aria-label="本机规则">
        <div className="sl-bar">
          <label><Search size={16}/><input aria-label="搜索规则或项目" placeholder="搜索规则或项目" value={search}
            disabled={locked} onChange={e=>{reset();filter(e.target.value)}}/></label>
          <button className="button secondary compact" disabled={locked} aria-label="刷新规则库" onClick={()=>void perform(refresh)}><RefreshCw size={15}/></button>
        </div>
        <div className="sl-tabs">
          {[["all","全部 "+all.length],["used","使用中 "+all.filter(s=>s.projects.length).length],["missing","待恢复 "+missing]].map(([id,title])=>
            <button key={id} aria-pressed={scope===id} disabled={locked} onClick={()=>{reset();limit(id)}}>{title}</button>)}
        </div>
        {!library?<p>{failure?"读取失败":"读取本机规则…"}</p>:!visible.length?<p>{all.length?"没有匹配的规则":"还没有自用规则"}</p>:null}
        <div className="sl-cards">{visible.map(item=><button key={item.id} className="sl-card" disabled={locked}
          aria-pressed={!draft&&item.id===current?.id} onClick={()=>{reset();select(item.id);focusPanel()}}>
          <strong>{item.name}</strong><small>{item.projects.length?item.projects.length+" 个候选版":"尚未关联候选版"}</small>
          {item.missing&&<b>待恢复</b>}
        </button>)}</div>
      </aside>
      <section className="sl-detail" ref={detail} tabIndex={-1} aria-label="规则详情">
        {failure&&<p role="alert">{failure}</p>}
        {notice&&<p role="status">{notice}</p>}
        {draft?<fieldset disabled={busy}>
          <h2>{draft.restore?"核对原规则":draft.paste?"粘贴导演规则":"核对导入内容"}</h2>
          <label>自用名称<input value={draft.name} maxLength={60} readOnly={!!draft.restore}
            onChange={e=>edit({...draft,name:e.target.value})} placeholder="为这套规则起个名字"/></label>
          {draft.paste?<label>规则正文<textarea rows={10} value={draft.files["SKILL.md"]} placeholder="粘贴你自己的分镜规则"
            onChange={e=>edit({...draft,files:{"SKILL.md":e.target.value}})}/></label>:
            <div className="sl-files">{files.map(([path,text])=><div key={path}><strong>{path}</strong><pre>{text}</pre></div>)}</div>}
          <p>{files.length} 个文件 · {(bytes/1024).toFixed(1)} / 48 KiB{draft.restore?" · 仅在内容与原版本完全一致时恢复":""}</p>
          <div className="sl-row">
            <button className="button primary" disabled={!draft.name.trim()||!files.every(([,t])=>t.trim())||bytes>48*1024}
              onClick={()=>void perform(save)}>{draft.restore?"核对并恢复":"保存到本机"}</button>
            <button className="button secondary" onClick={()=>{reset();edit(undefined)}}>取消导入</button>
          </div>
        </fieldset>:current?<>
          <div className="sl-row"><h2>{current.name}</h2><span className="sl-version">版本 {current.version.slice(0,10)}</span></div>
          {current.conflict?<p role="alert">项目记录的版本与本机规则不一致，未替换任何内容。请核对备份。</p>:
            current.missing?<><p role="alert">原规则不在本机。请重新导入原文件，恢复后仍需手动确认续做。</p>
              <div className="sl-row">
                <button className="button primary compact" disabled={busy} onClick={()=>chooseFiles(file.current,current)}>恢复原规则</button>
                <button className="button secondary compact" disabled={busy} onClick={()=>chooseFiles(folder.current,current)}>从原文件夹恢复</button>
                <button className="button secondary compact" disabled={busy} onClick={()=>{
                  reset();edit({restore:current,paste:true,name:current.name,files:{"SKILL.md":""}});focusPanel();
                }}>粘贴原文恢复</button>
              </div></>:<>
              <div className="sl-row">
                <button className="button secondary compact" disabled={busy} onClick={()=>void perform(async()=>{
                  show(preview?"":(await request<{text:string}>(skillPath+"/"+current.id,{cache:"no-store"})).text);
                })}><BookOpen size={15}/>{preview?"收起正文":"预览正文"}</button>
                <button className="button secondary compact" disabled={busy||!!current.projects.length||library?.incomplete}
                  onClick={()=>void perform(()=>remove(current))}><Trash2 size={15}/>删除规则</button>
              </div>
              {preview&&<pre className="sl-preview">{preview}</pre>}
            </>}
          <h3>关联候选版 · {current.projects.length}</h3>
          <p>{current.projects.length?"候选版正在使用这份规则，暂时不能删除。回收站里的项目也保留续做能力。":"暂无候选版使用。删除规则不会改变已采用的分镜。"}</p>
          {current.projects.map(p=><div key={p.id} className="sl-project">
            <div><strong>{p.name}</strong><small>#{p.id.slice(0,8)} · 已保存 {p.done}/{p.total} 组</small></div>
            {p.trash?<span>回收站</span>:<button className="button secondary compact" disabled={busy} onClick={()=>open(p.id)}>查看项目<ArrowUpRight size={14}/></button>}
          </div>)}
        </>:<div className="sl-empty"><FileText size={32}/><h2>{all.length?"没有匹配的规则":"添加你的导演规则"}</h2>
          <p>导入后，在分镜工作台选用一套规则，按集生成分镜头提示词。</p>
        </div>}
      </section>
    </div>
  </main>
}
