import {Modal} from "./Modal";
import type {LeaveGuard} from "../hooks/useNavigation";
import {useEffect, useRef, useState, useCallback, type RefObject} from "react";
import {ArrowLeft, Maximize2, Minimize2} from "lucide-react";

const editions = {studio:"新版", classic:"经典版"};
type Edition = keyof typeof editions;

function Editor({edition,frame}:{edition:Edition,frame:RefObject<HTMLIFrameElement|null>}) {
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
        {document.fullscreenEnabled&&<button className="button secondary" onClick={()=>full?document.exitFullscreen():panel.current?.requestFullscreen()}>
          {full?<Minimize2 size={15}/>:<Maximize2 size={15}/>}{full?"退出全屏":"全屏"}</button>}
      </div>
      <iframe ref={frame} sandbox="allow-scripts allow-same-origin allow-downloads allow-modals" title={"无限画布 · "+editions[edition]} src={url} allow="clipboard-read; clipboard-write; fullscreen; autoplay" referrerPolicy="no-referrer"/>
    </>}
    {!url&&<p role="status">{error||"正在打开画布…"}</p>}
    {error&&<button className="button secondary" onClick={()=>location.reload()}>重试</button>}
  </main>;
}

// MessageChannel keeps the response private to this iframe and this request.
// Wait for a real IndexedDB commit before unmounting either editor.
function saveEditor(frame:HTMLIFrameElement) {
  return new Promise<boolean>((resolve)=>{
    const channel=new MessageChannel();
    const finish=(saved:boolean)=>{
      window.clearTimeout(timer);
      channel.port1.close();
      resolve(saved);
    };
    const timer=window.setTimeout(()=>finish(false),8000);
    channel.port1.onmessage=e=>finish(e.data==="saved");
    channel.port1.onmessageerror=()=>finish(false);
    try {
      frame.contentWindow!.postMessage("mingyan:save-before-leave",new URL(frame.src).origin,[channel.port2]);
    } catch {finish(false)}
  });
}

export function CreativeCanvas({onBack,guard}:{onBack:()=>void,guard:RefObject<LeaveGuard|null>}){
  const [edition,select]=useState<Edition>(()=>localStorage.getItem("mingyan.canvas.edition")==="classic"?"classic":"studio");
  const frame=useRef<HTMLIFrameElement>(null);
  const saving=useRef(false);
  const [busy,setBusy]=useState(false);
  const [failed,setFailed]=useState<{resume:()=>void}|null>(null);
  const ensureSaved=useCallback<LeaveGuard>((resume)=>{
    if(saving.current||failed)return true;
    const editor=frame.current;
    if(!editor?.contentWindow)return false;
    saving.current=true;
    editor.inert=true;
    setBusy(true);
    void saveEditor(editor).then(ok=>{
      saving.current=false;
      if(frame.current!==editor)return;
      editor.inert=false;
      setBusy(false);
      if(ok)resume();
      else setFailed({resume});
    });
    return true;
  },[failed]);
  useEffect(()=>{
    guard.current=ensureSaved;
    return ()=>{if(guard.current===ensureSaved)guard.current=null};
  },[ensureSaved,guard]);
  function leave(action:()=>void) {
    if(!ensureSaved(action))action();
  }
  function back(){
    // leaveCanvas may itself call history.back after this check.
    guard.current=null;
    onBack();
  }
  return <div className="creative-shell">
    <div className="editor-tabs" role="toolbar" aria-label="画布工具" tabIndex={-1}>
      <button type="button" disabled={busy} className="canvas-back" title="返回上一页，移到顶栏可展开画布工具" onClick={()=>leave(back)}><ArrowLeft size={17}/>返回</button>
      {(Object.keys(editions) as Edition[]).map(key=><button key={key} disabled={busy} aria-pressed={edition===key}
        onClick={()=>{if(edition!==key)leave(()=>{localStorage.setItem("mingyan.canvas.edition",key);select(key)})}}>{editions[key]}</button>)}
      {busy&&<span className="canvas-saving" role="status">正在保存画布…</span>}
    </div>
    <Editor key={edition} frame={frame} edition={edition}/>
    {failed&&<Modal className="canvas-leave" aria-labelledby="canvas-save-title" initialFocus=".secondary" onDismiss={()=>setFailed(null)}>
      <h2 id="canvas-save-title">画布尚未确认保存</h2>
      <p>离开可能丢失最近的修改。请先留在画布中，等导入完成或检查保存提示，必要时导出备份。</p>
      <div>
        <button className="button secondary" onClick={()=>setFailed(null)}>留在画布</button>
        <button className="button" onClick={()=>{setFailed(null);failed.resume()}}>仍然离开</button>
      </div>
    </Modal>}
  </div>;
}
