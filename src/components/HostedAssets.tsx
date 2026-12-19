import {operatorRequest} from "../lib/api";
import {useEffect,useState} from 'react'
import './prepared.css'

type Index = {enabled:false}
  | {enabled:true,message:string}
  | {enabled:true,total:number,missing:string[],workbench:string,voices:number,version:string}
const unavailable:Index={enabled:true,message:'暂时无法读取素材库，请检查本地服务后刷新清单。'}
export function ManagedAssets({pid,revision,savedPlan=false}:{pid:string,revision?:string,savedPlan?:boolean}){
  const [director,setDirector]=useState(savedPlan)
  return <>
    <label><input type="checkbox" checked={director} onChange={e=>setDirector(e.target.checked)}/> 使用「视频生成」或导演模式已保存的生产清单</label>
    {director && <p>只读取已保存清单指定的图片和样音，跳过旧队列。先核对缺项数量，再下载缺项 ZIP。</p>}
    <ManagedSelection key={pid+String(director)} pid={pid} revision={revision} director={director}/>
  </>
}
function ManagedSelection({pid,revision,director}:{pid:string,revision?:string,director:boolean}){
  const [index,setIndex]=useState<Index>()
  const [text,setText]=useState('')
  const [canvas,setCanvas]=useState(false)
  const [busy,setBusy]=useState(false)
  const [note,setNote]=useState('')
  const [version,refresh]=useState(0)
  const path='/api/projects/'+encodeURIComponent(pid)+'/hosted-assets'
  const scope=director?'?director=true':''
  const query=index && 'version' in index
    ? (scope ? scope+'&' : '?')+'version='+encodeURIComponent(index.version)
    : scope
  useEffect(()=>{
    let live=true
    const controller=new AbortController()
    const timer=window.setTimeout(()=>controller.abort(),30000)
    operatorRequest(path+scope,{signal:controller.signal}).then(async r=>{
      const v=await r.json()
      if(!live)return
      if(!r.ok){
        setIndex(typeof v?.detail==='string'?{enabled:true,message:v.detail}:unavailable)
      }else if(v?.enabled===false){
        setIndex({enabled:false})
      }else if(v?.enabled===true && (typeof v.message==='string' ||
        (Number.isInteger(v.total) && Array.isArray(v.missing) && typeof v.workbench==='string' && typeof v.version==='string'))){
        setIndex(v)
      }else setIndex(unavailable)
    }).catch(()=>{if(live)setIndex(unavailable)})
      .finally(()=>window.clearTimeout(timer))
    return ()=>{live=false;window.clearTimeout(timer);controller.abort()}
  },[path,scope,revision,version])
  async function download(){
    try{
      const res=await operatorRequest(path+"/missing"+query)
      if(!res.ok)throw Error((await res.json().catch(()=>null))?.detail || "下载失败，请刷新清单。")
      const url=URL.createObjectURL(await res.blob())
      const a=document.createElement("a");a.href=url;a.download="references.zip";a.click()
      setTimeout(()=>URL.revokeObjectURL(url),3000)
    }catch(e){setNote(e instanceof Error ? e.message : "下载失败，请检查管理会话和素材清单。")}
  }
  if(!index)return <p>正在检查素材库…</p>
  if(!index.enabled)return <p>此项目未启用素材库。</p>
  const urls=Array.from(new Set(text.split(/\s+/).filter(Boolean)))
  async function bind(){
    if(busy||!urls.length)return
    setBusy(true)
    setNote('')
    try{
      const response=await operatorRequest(path+query,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({urls,canvas})})
      const result=await response.json()
      if(!response.ok)throw Error(typeof result.detail==='string'?result.detail:'请核对链接')
      setText('')
      setNote((canvas?'画布':'本项目')+'已核验并绑定 '+result.count+' 项')
      refresh(x=>x+1)
    }catch(e){setNote(e instanceof Error?e.message:'校验失败')}
    finally{setBusy(false)}
  }
  const missing='missing' in index?index.missing:[]
  return <details className="hosted-assets" open={director || undefined}>
    <summary>服务商素材库 · {'message' in index?'清单未就绪 · 展开后可刷新':('已绑定 '+(index.total-missing.length)+'/'+index.total+(missing.length?' · 待入库 '+missing.length+' 项':''))}</summary>
    {'message' in index?<p role="alert">{index.message}</p>:<>
      {director && <p>当前清单含 {index.total-index.voices} 张去重图片、{index.voices} 条样音。</p>}
      <p>只使用当前视频服务商的素材库。素材可能在账号中留存，持有完整链接的人可读取。提交前逐项校验，失效时暂停。</p>
      {missing.length>0&&<><p>{missing.join('、')}</p>
        <button className="button secondary compact" onClick={download}>下载缺项 ZIP</button> </>}
      <a className="button secondary compact" href={index.workbench} target="_blank" rel="noreferrer">打开资产库</a>
      <p>将缺项解压后上传到资产库，复制图片和样音的直链。每行一条，顺序不限。仅绑定核验匹配的文件。</p>
      <textarea aria-label="资产库直链" value={text} autoComplete="off" spellCheck={false} placeholder="在此粘贴素材直链" disabled={busy} onChange={e=>setText(e.target.value)}/>
      {!director && <label><input type="checkbox" checked={canvas} disabled={busy} onChange={e=>setCanvas(e.target.checked)}/> 仅绑定到本机画布，按文件内容复用</label>}
      <button className="button primary compact" disabled={busy||!urls.length||urls.length>100} onClick={bind}>{busy?'正在逐项核对…':'核验并绑定 '+urls.length+' 项'}</button>
    </>}
    <button className="button secondary compact" disabled={busy} onClick={()=>refresh(x=>x+1)}>刷新清单</button>
    {note&&<p role="status">{note}</p>}
  </details>
}
