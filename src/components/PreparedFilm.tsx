import {ProjectReferences} from './ProjectReferences'
import {useEffect,useRef,useState} from 'react'
import {getLocalExports,getProduction,resumeProduction,type ProductionStatus} from '../lib/api'
import './prepared.css'

type Clip={title:string,seconds:number,prompt:string,images:string[],speakers:string[],hold:boolean,video:string|null}
type Data={libraryOnly:boolean,revision:string,batch:string|null,model:string,expectedFen:number,count:number,seconds:number,
  pack:{clips:Clip[],ratio:string,voices:{name:string,file:string,image:string|null}[]},
  media:Record<string,{kind:string,key:string}>,jobs:Record<string,{status:string,url:string,error:string,receipt:boolean,pending:boolean,estimateFen:number,attempts:number,receiptHash:string}>}
type Props={pid:string,empty:boolean,show:(yes:boolean)=>void}
const money=(fen:number)=>'¥'+(fen/100).toFixed(2)
const labels:Record<string,string>={queued:'排队中',running:'生成中',failed:'失败',completed:'已完成',interrupted:'中断'}

export function PreparedFilm({pid,empty,show}:Props){
  const [data,setData]=useState<Data|null>(null)
  const [refunds,setRefunds]=useState<string[]>([])
  const [index,select]=useState(0)
  const [draft,edit]=useState('')
  const [error,warn]=useState('')
  const [busy,setBusy]=useState(false)
  const [progress,setProgress]=useState<ProductionStatus|null>(null)
  const [output,setOutput]=useState('')
  const [exportSeconds,setExportSeconds]=useState<number>()
  const [exportNote,setNote]=useState('')
  const picker=useRef<HTMLInputElement>(null)
  const root='/api/projects/'+pid+'/film/prepared'
  const batch=data?.batch
  const clip=data?.pack.clips[index]
  useEffect(()=>{edit(clip?.prompt||'')},[index,clip?.prompt])
  async function request(path='',options?:RequestInit):Promise<Data|null>{
    const r=await fetch(root+path,options)
    if(!r.ok){const e=await r.json().catch(()=>null);throw Error(typeof e?.detail==='string'?e.detail:'读取分镜包失败，请检查文件和版本')}
    return r.json()
  }
  useEffect(()=>{
    let live=true,timer=0
    async function read(){
      try{
        const result=await request()
        if(!live)return
        setData(result);show(!!result)
        if(result?.batch){
          const [p,all]=await Promise.all([getProduction(pid),getLocalExports(pid)])
          if(!live)return
          setProgress(p)
          const cut=all.find(t=>t.batchId===result.batch)
          setOutput(cut?.downloadUrl||'')
          setExportSeconds(cut?.result?.durationSeconds)
          setNote(cut?.error||((cut?.status==='running'||cut?.status==='queued')?'正在本地拼接原片…':''))
          if(cut?.status==='completed')return
        }
      }catch(e){if(live)warn(String(e))}
      if(live&&batch)timer=window.setTimeout(read,4000)
    }
    void read()
    return ()=>{live=false;clearTimeout(timer)}
  },[pid,batch])
  async function action(path:string,fields?:object,file?:File){
    if(busy)return
    setBusy(true);warn('')
    try{
      const next=await request(path,{method:path?'POST':'PATCH',headers:{'Content-Type':file?(path==='/import'?'application/zip':'application/octet-stream'):'application/json'},
        body:file||JSON.stringify({revision:data?.revision,...fields})})
      if(!data&&next)select(Math.max(0,next.pack.clips.findIndex(c=>!c.video)))
      setData(next);show(!!next)
    }catch(e){warn(e instanceof Error?e.message:'操作失败')}
    finally{setBusy(false)}
  }
  if(!data)return empty?<section className="film-box ownintro">
    <div><h2>使用自备分镜</h2><small>导入含 film.json、参考图、角色声音和已有原片的 ZIP。保留原稿，只生成缺少的视频。</small></div>
    <input type="file" ref={picker} hidden accept=".zip" onChange={e=>{const f=e.target.files?.[0];e.target.value='';if(f)void action('/import',{},f)}}/>
    <button className="button primary" disabled={busy} onClick={()=>picker.current?.click()}>{busy?'正在校验素材…':'导入自备分镜包'}</button>
    {error&&<p role="alert">{error}</p>}</section>:error?<p role="alert">{error}</p>:null
  if(!clip)return null
  const {clips,voices,ratio}=data.pack
  const plannedSeconds=clips.reduce((total,c)=>total+c.seconds,0)
  const media=(name:string)=>root+'/media/'+data.media[name].key
  const holds=clips.filter(c=>c.hold).length
  const ready=clips.filter((c,i)=>c.video||data.jobs['e1-g'+(i+1)]?.status==='completed').length
  const job=data.jobs['e1-g'+(index+1)]
  const movie=job?.url||(clip.video?media(clip.video):'')
  const dirty=draft!==clip.prompt
  const locked=busy||!!batch||!!clip.video
  const choices=(type:string)=>Object.keys(data.media).filter(k=>data.media[k].kind===type).map(k=><option key={k}>{k}</option>)
  const retryable=Object.entries(data.jobs).filter(([,j])=>j.status==='failed'&&j.receipt&&!j.pending&&j.attempts===1&&j.estimateFen)
  const checked=retryable.filter(([,j])=>refunds.includes(j.receiptHash))
  const price=checked.reduce((sum,[,j])=>sum+j.estimateFen,0)
  return <section className="film-box owned">
    <div className="film-tools"><h2>自备分镜 · {clips.length} 段</h2><span>{ratio}　720p　{data.model||'需配置视频模型'}</span></div>
    <p>保留原片 {clips.filter(c=>c.video).length} 条 · 角色声线 {voices.length} 条 · 计划 {plannedSeconds} 秒</p>
    <ProjectReferences source="production" pid={pid} revision={data.revision}/>
    {!batch?<><div className="film-tools"><button className="button primary" disabled={busy||dirty||!!holds||!data.model} onClick={()=>action('/start',{expectedFen:data.expectedFen,acceptCharges:true})}>
      {busy?'处理中…':holds?'核对旧单后可制作':data.count?'一键补齐并粗剪 · '+money(data.expectedFen):'仅粗剪原片'}</button>
      <span>待生成 {data.count} 条 · {data.seconds} 秒 · 预计 {money(data.expectedFen)}{holds?'　另有 '+holds+' 条待核对':''}</span></div>
      <small>跳过剧本和生图。只发送各段的提示词、图片及对应声音，沿用已配置的视频 API。启动后锁定本批。</small></>:
      <><progress max={clips.length} value={ready}/><p>视频就绪 {ready}/{clips.length} · 本批预计 {money(data.expectedFen)}　{progress?.message.replace(/\d+ 秒后自动重连/,progress.retrySeconds+' 秒后自动重连')}</p>
        {progress?.unknown?<p role="alert">有 {progress.unknown} 条回执未确认，请先查单，系统不会重复提交。</p>:null}
        {progress&&!progress.active&&progress.interrupted>0&&!progress.unknown&&<button className="button secondary" disabled={busy} onClick={async()=>{setBusy(true);try{await resumeProduction(pid,progress);setProgress(await getProduction(pid))}catch(e){warn(String(e))}finally{setBusy(false)}}}>恢复原单和未提交片段 · 新增预计 {money(progress.unsentFen)}</button>}
        {progress&&!progress.active&&!progress.unknown&&retryable.length>0&&data.libraryOnly&&<div className="film-reissue">
          <strong>补交已全额退款的失败段</strong>
          <p>请在服务商使用日志中核对每笔退款后再勾选。按原模型和原时长再次扣费，每段限补一次。</p>
          {retryable.map(([id,j])=><label key={id}><input type="checkbox" disabled={busy} checked={refunds.includes(j.receiptHash)}
            onChange={e=>setRefunds(e.target.checked?[...refunds,j.receiptHash]:refunds.filter(x=>x!==j.receiptHash))}/> 已核实退款 · {clips[Number(id.split('-g')[1])-1]?.title} · {money(j.estimateFen)}</label>)}
          <button className="button primary" disabled={busy||!price} onClick={async()=>{
            await action('/reissue',{batch,confirmedRefunds:Object.fromEntries(checked.map(([id,j])=>[id,j.receiptHash])),expectedFen:price,acceptCharges:true})
            setRefunds([])
          }}>补交所选 {checked.length} 段 · 本次 {money(price)}</button>
        </div>}
        {exportNote&&<p>{exportNote}</p>}
        {output&&exportSeconds!=null&&<p role={Math.abs(exportSeconds-plannedSeconds)>=0.5?'alert':'status'}>
          粗剪实长 {Number(exportSeconds.toFixed(2))} 秒 · 计划 {plannedSeconds} 秒
          {Math.abs(exportSeconds-plannedSeconds)>=0.5&&'。时长与计划不符，请核对各段原片。'}
        </p>}
        {output&&<><video controls src={output}/><a className="button primary" href={output} download>下载整集 MP4</a></>}</>}
    {error&&<p role="alert">{error}</p>}
    <div className="owned-grid">
      <nav>{clips.map((c,i)=>{const task=data.jobs['e1-g'+(i+1)]
        return <button key={i} disabled={busy||dirty} className={i===index?'chosen':''} onClick={()=>{select(i);warn('')}}>
          {c.title}<small>{c.seconds} 秒 · {c.video?'保留原片':c.hold?'旧单待核对':task?task.status==='running'?(task.receipt?'已取号':task.pending?'等待回执':'准备素材'):labels[task.status]:'待生成'}</small></button>})}</nav>
      <div className="shotdetail"><h2>{clip.title} · {clip.seconds} 秒</h2>
        {clip.hold&&<button className="button secondary" disabled={busy||dirty} onClick={()=>action('/check',{index})}>核对原画布订单（不生成）</button>}
        {movie&&<video controls preload="metadata" src={movie}/>}
        {job?.error&&<p role="alert">{job.error}</p>}
        {clip.speakers.length>0?<><h3>角色声音</h3><small>按发声顺序引用。更换声音会同步到该角色所有待制作片段，原片不变。</small>
        {clip.speakers.map((name,k)=>{const v=voices.find(v=>v.name===name)!
          return <div className="voicepair" key={name}>{v.image&&<img src={media(v.image)} alt={name}/>}
          <div><b>@音频{k+1}　{name}</b><select aria-label={name+'声线'} disabled={locked||dirty} value={v.file} onChange={e=>action('',{index,speaker:name,audio:e.target.value})}>{choices('audio')}</select>
          <audio preload="none" controls src={media(v.file)}/></div></div>})}</>:<p>本段不挂角色样音，声音按原稿生成。</p>}
        <h3>本段参考图</h3>
        <div className="shotrefs">{clip.images.map((name,slot)=><label key={slot}>@图片{slot+1}<img loading="lazy" src={media(name)} alt={name}/>
          <select aria-label={'图片'+(slot+1)} disabled={locked||dirty} value={name} onChange={e=>action('',{index,slot,image:e.target.value})}>{choices('image')}</select></label>)}</div>
        {!locked&&<label>添加可选素材　<input disabled={dirty} type="file" accept=".png,.webp,.jpg,.jpeg,.mp3,.wav" onChange={e=>{const f=e.target.files?.[0];if(f)void action('/media?revision='+data.revision+'&name='+encodeURIComponent(f.name),{},f);e.target.value=''}}/></label>}
        <h3>分镜原稿</h3><textarea aria-label="本段原稿" value={draft} readOnly={locked} onChange={e=>edit(e.target.value)}/>
        {!!clip.speakers.length&&!/@音频\s*\d/.test(draft)&&<p>发送时另附音色对应关系　{clip.speakers.map((s,k)=>'@音频'+(k+1)+' '+s).join(' · ')}</p>}
        {dirty&&<div className="film-tools"><button className="button primary" disabled={busy} onClick={()=>action('',{index,prompt:draft})}>保存本段</button><button className="button secondary" onClick={()=>edit(clip.prompt)}>撤回修改</button></div>}
      </div></div>
  </section>
}
