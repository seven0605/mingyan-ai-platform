import {CanvasConnection,type Projects} from "./CanvasConnection";
import {useEffect, useRef, useState} from "react";
import {ExternalLink, Maximize2, Minimize2} from "lucide-react";

const editions = {studio:"新版", classic:"经典版"};
type Edition = keyof typeof editions;

function Editor({edition,...projects}:{edition:Edition}&Projects) {
  const frame=useRef<HTMLIFrameElement>(null);
  const panel = useRef<HTMLElement>(null);
  const [full,setFull] = useState(false);
  const [url,setUrl] = useState("");
  const [error,setError] = useState("");
  useEffect(()=>{
    const controller = new AbortController();
    void fetch("/api/creative-canvas/"+edition,{signal:controller.signal}).then(async res=>{
      const result = await res.json();
      if(!res.ok) throw new Error(result.detail);
      setUrl(result.url);
    }).catch(reason=>{if(!controller.signal.aborted)setError(reason.message)});
    return ()=>controller.abort();
  },[edition]);
  useEffect(()=>{
    const change=()=>setFull(document.fullscreenElement===panel.current);
    document.addEventListener("fullscreenchange",change);
    return ()=>document.removeEventListener("fullscreenchange",change);
  },[]);
  return <main className="creative-editor" ref={panel}>
    {url && <>
      <div className="editor-actions">
        {edition==="studio"&&<CanvasConnection frame={frame} url={url} {...projects}/>}
        <a className="button secondary" href={url} target="_blank" rel="noreferrer"><ExternalLink size={15}/>独立打开</a>
        {document.fullscreenEnabled&&<button className="button secondary" onClick={()=>full?document.exitFullscreen():panel.current?.requestFullscreen()}>
          {full?<Minimize2 size={15}/>:<Maximize2 size={15}/>}{full?"退出全屏":"全屏"}</button>}
      </div>
      <iframe ref={frame} title={"无限画布 · "+editions[edition]} src={url} allow="clipboard-read; clipboard-write; fullscreen; autoplay; microphone; camera" referrerPolicy="no-referrer"/>
    </>}
    {!url&&<p role="status">{error||"正在打开画布…"}</p>}
    {error&&<button className="button secondary" onClick={()=>location.reload()}>重试</button>}
  </main>;
}

export function CreativeCanvas(projects:Projects){
  const [edition,select]=useState<Edition>(()=>localStorage.getItem("mingyan.canvas.edition")==="classic"?"classic":"studio");
  return <div className="creative-shell">
    <div className="editor-tabs">
      <strong>无限画布</strong>
      {(Object.keys(editions) as Edition[]).map(key=><button key={key} aria-pressed={edition===key}
        onClick={()=>{localStorage.setItem("mingyan.canvas.edition",key);select(key)}}>{editions[key]}</button>)}
      <small>文本、图片、视频节点可选「明琰生成」 · 沿用 API 设置，画布独立保存</small>
    </div>
    <Editor {...projects} key={edition} edition={edition}/>
  </div>;
}
