import {useEffect,useState,type RefObject} from "react";
import type {Project} from "../types";
import {Plug} from "lucide-react";

export type Projects = {projects:Project[];project:Project|null};
type Props = Projects & {frame:RefObject<HTMLIFrameElement|null>;url:string};
type Summary={name:string;episodes:number;assets:number;groups:number};

export function CanvasConnection({projects,project,frame,url}:Props){
  const [open,setOpen]=useState(false);
  const [target,setTarget]=useState({canvasId:"",title:""});
  const [projectId,setProjectId]=useState("");
  const [edit,setEdit]=useState(false);
  const [summary,setSummary]=useState<Summary|null>(null);
  const [pending,setPending]=useState(false);
  const [error,setError]=useState("");
  const origin=new URL(url).origin;
  const selected=projectId||project?.id||"";
  function send(type:string,options={}){
    frame.current?.contentWindow?.postMessage({from:"mingyan-shell",type,...options},origin);
  }
  useEffect(()=>{
    const editor=frame.current;
    const hello=()=>editor?.contentWindow?.postMessage({from:"mingyan-shell",type:"hello"},origin);
    const receive=(e:MessageEvent)=>{
      if(e.source!==editor?.contentWindow||e.origin!==origin||e.data?.from!=="mingyan-editor")return;
      const {type,canvasId,title,ready,summary}=e.data;
      if(type==="hello")hello();
      if(type==="canvas"){setTarget({canvasId,title});setError("")}
      if(type==="status"){
        setSummary(ready?summary:null);
        if(ready)setPending(false);
      }
      if(type==="error"){setError("会话已断开，请重新连接");setPending(false)}
    };
    window.addEventListener("message",receive);
    editor?.addEventListener("load",hello);
    hello();
    return ()=>{
      window.removeEventListener("message",receive);
      editor?.removeEventListener("load",hello);
      editor?.contentWindow?.postMessage({from:"mingyan-shell",type:"disconnect"},origin);
    };
  },[frame,origin]);
  useEffect(()=>{
    if(!pending)return;
    const t=setTimeout(()=>{setError("连接超时，请重新连接");setPending(false)},15000);
    return ()=>clearTimeout(t);
  },[pending]);
  async function connect(){
    setPending(true);setError("");
    try{
      const res=await fetch("/__canvas__/connect",{method:"POST",headers:{"Content-Type":"application/json"},
        body:JSON.stringify({projectId:selected,canvasId:target.canvasId,edit})});
      const reply=await res.json();
      if(!res.ok)throw new Error(reply.detail||"连接失败");
      send("connect",{token:reply.token,canvasId:target.canvasId,edit});
    }catch(e){setPending(false);setError(e instanceof Error?e.message:"连接失败")}
  }
  return <div className="mcp-menu">
    <button className="button secondary" aria-expanded={open} onClick={()=>setOpen(!open)}>
      <Plug size={15}/>{summary?"MCP 已连接":"MCP"}
    </button>
    {open&&<section aria-label="连接画布" onKeyDown={e=>{if(e.key==="Escape")setOpen(false)}}>
      <div><strong>连接当前画布</strong><button aria-label="关闭连接面板" onClick={()=>setOpen(false)}>×</button></div>
      {!target.canvasId?<p>先新建或打开一张画布，再选择明琰项目。</p>:<>
        <p>画布 · {target.title}</p>
        {summary?<><strong>{summary.name}</strong><p role="status">剧本 {summary.episodes} 集 · 资产 {summary.assets} 项 · 分镜 {summary.groups} 组</p>
        <p>Codex {edit?"可编辑文字、排版并导入本集素材":"只读"}。在右侧 Agent → MCP 可导入本集图片、视频和文字卡。</p>
        <button className="button secondary" onClick={()=>{send("disconnect");setPending(false)}}>断开连接</button></>
        :<>
          <label>允许画布 AI 读取的项目
            <select value={selected} onChange={e=>setProjectId(e.target.value)} disabled={pending}>
              {!selected&&<option value="">{projects.length?"请选择明琰项目":"请先创建明琰项目"}</option>}
              {projects.map(p=><option key={p.id} value={p.id}>{p.name}</option>)}
            </select>
          </label>
          <p>Codex 可读取此画布的节点。画布 AI 可查所选项目的剧本、资产说明和分镜。聊天时资料可能发给你配置的文本模型并计费。</p>
          <label><input type="checkbox" checked={edit} disabled={pending} onChange={e=>setEdit(e.target.checked)}/> 允许 Codex 编辑文字、移动节点并导入本集素材连线</label>
          <p>仅本次连接有效。切换画布会断开，同一时间只连接一张。</p>
          <button className="button primary" disabled={!selected||pending} onClick={connect}>{pending?"正在连接…":"开启双向连接"}</button>
        </>}
      </>}
      {error&&<p role="alert">{error}</p>}
    </section>}
  </div>;
}
