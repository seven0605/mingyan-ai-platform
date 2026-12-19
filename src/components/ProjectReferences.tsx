import {useEffect, useState} from "react"
import {CheckCircle2, LoaderCircle} from "lucide-react"
import "./project-references.css"

type Summary={enabled:boolean;version:string;total:number;missing:number;available:number;voices:number;automatic?:boolean}
type Props={pid:string;revision:string;source:"plan"|"production";onReady?:()=>void}

async function checked(url:string,options?:RequestInit){
  const r=await fetch(url,{...options,cache:"no-store",redirect:"error"})
  if(!r.ok){
    const body=await r.json().catch(()=>null)
    throw Error(typeof body?.detail==="string"?body.detail:"请检查素材和清单后再试。")
  }
  return r
}

export function ProjectReferences(props:Props){
  return <ReferencePanel key={props.pid+props.revision+props.source} {...props}/>
}

function ReferencePanel({pid,revision,source,onReady}:Props){
  const [info,setInfo]=useState<Summary>()
  const [busy,setBusy]=useState("")
  const [error,setError]=useState("")
  const [refresh,reload]=useState(0)
  const route="/api/projects/"+encodeURIComponent(pid)+"/reference-preparation"
  const query="?"+new URLSearchParams({source,revision})
  useEffect(()=>{
    const cancel=new AbortController()
    checked(route+query,{signal:cancel.signal}).then(r=>r.json()).then(value=>{
      if(!cancel.signal.aborted){setInfo(value);setError("")}
    }).catch(e=>{if(!cancel.signal.aborted)setError(e.message)})
    return ()=>cancel.abort()
  },[route,query,refresh])

  const disabled=!!busy
  async function act(action:"prepare"){
    if(!info||busy)return
    setError("");setBusy(action)
    try{
      await checked(route+"/prepare"+query+"&version="+encodeURIComponent(info.version),{method:"POST"})
      const next:Summary=await (await checked(route+query)).json()
      setInfo(next)
      if(next.enabled && !next.missing)onReady?.()
      else setError("当前视频服务无法读取所选素材，请检查本地原件。")
    }catch(e){setError(e instanceof Error?e.message:"操作失败，请刷新后重试。")}
    finally{setBusy("")}
  }
  if(info&&!info.enabled)return null
  if(!info&&!error)return <p role="status">正在核对本项目素材…</p>
  if(info&&!info.total)return null
  if(info?.automatic)return <p role="status">生成时自动临时传递 {info.total} 份素材并按编号核对，持链接者可读。</p>
  if(info&&!info.missing)return <p role="status" className="pr-ready"><CheckCircle2 size={16}/> 本批 {info.total} 项素材已就绪</p>
  return <section className="pr-panel" aria-label="准备项目素材">
    {info&&<>
      <div className="pr-main"><div>
        <strong>还需准备 {info.missing} 项素材</strong>
        <p>{info.available?"优先复用明琰生成的原图，不会重新生图或提交视频。":"只需补齐当前清单缺少的图片和样音。"}</p>
      </div>
      {info.available>0&&<button type="button" className="button primary" disabled={disabled} onClick={()=>void act("prepare")}>
        {busy==="prepare"?<><LoaderCircle size={16} className="spinning"/>正在核对原图…</>:"准备素材"}</button>}
      </div>
    </>}
    {error&&<div role="alert">{error} <button className="button secondary compact" disabled={disabled} onClick={()=>reload(n=>n+1)}>刷新清单</button></div>}
  </section>
}
