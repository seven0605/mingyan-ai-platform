import { useEffect, useRef, useState } from "react";
import { ShieldCheck, Copy, Check } from "lucide-react";
import { ApiSettings } from "./components/ApiSettings";
import { SyncSettings } from "./components/SyncSettings";
import { ManagedAssets } from "./components/HostedAssets";
import { authorize, listProjects, operatorEvents, operatorRequest, signOut } from "./lib/api";
import "./admin.css";
import {
  getComfyUIVideoSettings,
  getImageModelSettings,
  getTextModelSettings,
  getVideoBackendSettings,
  getVideoModelSettings,
} from "./lib/api";
import type {
  ComfyUIVideoSettings,
  ImageModelSettings,
  Project,
  TextModelSettings,
  VideoBackendSettings,
  VideoModelSettings,
} from "./types";


function Management({exit,remaining}:{exit:()=>void,remaining:number}){
  const [textModelSettings, setTextModelSettings] = useState<TextModelSettings | null>(null);
  const [imageModelSettings, setImageModelSettings] = useState<ImageModelSettings | null>(null);
  const [videoModelSettings, setVideoModelSettings] = useState<VideoModelSettings | null>(null);
  const [comfyUIVideoSettings, setComfyUIVideoSettings] = useState<ComfyUIVideoSettings | null>(null);
  const [videoBackendSettings, setVideoBackendSettings] = useState<VideoBackendSettings | null>(null);
  const [settingsError, setSettingsError] = useState<string | null>(null);
  useEffect(() => {
    let active = true;
    Promise.allSettled([
      getTextModelSettings(),
      getImageModelSettings(),
      getVideoModelSettings(),
      getComfyUIVideoSettings(),
      getVideoBackendSettings(),
    ])
      .then(([textSettings, imageSettings, videoSettings, comfySettings, backendSettings]) => {
        if (!active) return;
        if(textSettings.status==="fulfilled")setTextModelSettings(textSettings.value);
        if(imageSettings.status==="fulfilled")setImageModelSettings(imageSettings.value);
        if(videoSettings.status==="fulfilled")setVideoModelSettings(videoSettings.value);
        if(comfySettings.status==="fulfilled")setComfyUIVideoSettings(comfySettings.value);
        if(backendSettings.status==="fulfilled")setVideoBackendSettings(backendSettings.value);
        const failed=[textSettings,imageSettings,videoSettings,comfySettings,backendSettings].find(r=>r.status==="rejected");
        if(failed)setSettingsError(failed.reason instanceof Error ? failed.reason.message : "部分模型配置读取失败");
      });
    return () => {
      active = false;
    };
  }, []);


  const requestedPlan = new URLSearchParams(location.hash.slice(1)).get("video-plan");
  const [tab,setTab]=useState(requestedPlan ? "素材入库" : "模型服务");
  const [projects,setProjects]=useState<Project[]>([]);
  const [pid,select]=useState("");
  useEffect(()=>{void listProjects().then(items=>{
    setProjects(items);
    if (requestedPlan && items.some(p=>p.id===requestedPlan)) select(requestedPlan);
  }).catch(()=>setSettingsError("读取项目列表失败"))},[requestedPlan]);
  return <div className="owner">
    <header><strong>明琰 · 管理中心</strong>
      {["模型服务","素材入库","跨设备同步"].map(t=><button key={t} aria-pressed={tab===t} onClick={()=>setTab(t)}>{t}</button>)}
      <span className={remaining<=60?"owner-timer ending":"owner-timer"} role="timer">
        {remaining<=60 ? "即将退出 · " : "剩余 "}{Math.floor(remaining/60)} 分 {String(remaining%60).padStart(2,"0")} 秒
      </span>
      <button onClick={exit}>退出管理</button></header>
    {tab==="跨设备同步"?<SyncSettings/>:tab==="素材入库"?<main className="owner-media">
      <h2>管理参考素材</h2>
      {settingsError && <p role="alert">{settingsError}</p>}
      {requestedPlan && !pid && <p>请核对项目编号，选择已保存视频生产清单的项目。</p>}<select aria-label="选择项目" value={pid} onChange={e=>select(e.target.value)}>
        <option value="">请选择项目</option>
        {projects.map(p=><option key={p.id} value={p.id}>{p.name} · #{p.id.slice(0,8)}</option>)}</select>
      {pid&&<ManagedAssets key={pid} pid={pid} savedPlan={!!requestedPlan}/>}
    </main>:
            <ApiSettings
              textSettings={textModelSettings}
              imageSettings={imageModelSettings}
              videoSettings={videoModelSettings}
              comfyUIVideoSettings={comfyUIVideoSettings}
              videoBackendSettings={videoBackendSettings}
              loadError={settingsError}
              onTextSettingsChange={(settings) => {
                setTextModelSettings(settings);
                setSettingsError(null);
              }}
              onImageSettingsChange={(settings) => {
                setImageModelSettings(settings);
                setSettingsError(null);
              }}
              onVideoSettingsChange={(settings) => {
                setVideoModelSettings(settings);
                setVideoBackendSettings((current) => current ? {
                  ...current,
                  apiConfigured: settings.configured,
                  configured: current.activeBackend === "api" ? settings.configured : current.configured,
                } : current);
                setSettingsError(null);
              }}
              onComfyUIVideoSettingsChange={(settings) => {
                setComfyUIVideoSettings(settings);
                setVideoBackendSettings((current) => current ? {
                  ...current,
                  comfyuiConfigured: settings.configured,
                  configured: current.activeBackend === "comfyui" ? settings.configured : current.configured,
                } : current);
                setSettingsError(null);
              }}
              onVideoBackendSettingsChange={(settings) => {
                setVideoBackendSettings(settings);
                setSettingsError(null);
              }}
            />
    }
  </div>;
}

const ownerFolder = "~/Library/Application Support/MingyanAI/OwnerAccess/";
function KeyGuide(){
  const [copyState, setCopyState] = useState<"ready"|"copied"|"manual">("ready");
  async function copyFolder(){
    try {
      await navigator.clipboard.writeText(ownerFolder);
      setCopyState("copied");
    } catch { setCopyState("manual"); }
  }
  if (!/Mac/i.test(navigator.platform)) return <p>请选择安装时保存的管理员文件（.key）。如果找不到文件，请联系安装此版本的管理员。</p>;
  return <div className="key-guide">
    <h2>在 Mac 上找到明琰管理.key</h2>
    <ol>
      <li>复制下面的文件夹路径。
        <div className="key-location">
          <code>{ownerFolder}</code>
          <button type="button" onClick={copyFolder}>
            {copyState==="copied"?<Check size={15}/>:<Copy size={15}/>}
            {copyState==="copied"?"已复制":"复制路径"}
          </button>
        </div>
        <span role="status">{copyState==="manual"?"请选中上方路径，按 ⌘C 复制。":""}</span>
      </li>
      <li>点下方「选择管理密钥」，在弹窗按 <kbd>⌘ ⇧ G</kbd>，粘贴路径后按回车。</li>
      <li>选中 <strong>明琰管理.key</strong>，点「打开」。图片显示为灰色是正常的。</li>
    </ol>
    <details><summary>找不到文件或验证失败？</summary>
      <p>如果窗口停在上次打开的目录，请重新按 ⌘⇧G 前往上面的文件夹。若文件已移动，请选择这台电脑安装时生成的 .key 文件。请勿把内容粘贴到 API 密钥栏或发给他人。</p>
    </details>
  </div>;
}

export default function Admin(){
  const [until,grant]=useState(0);
  const [remaining,setRemaining]=useState(0);
  const [error,warn]=useState("");
  const [busy,wait]=useState(false);
  const verification=useRef<AbortController|null>(null);
  function exit(){verification.current?.abort();signOut();grant(0);wait(false)}
  useEffect(()=>{
    const expired=()=>{grant(0);warn("管理会话已结束，请重新验证。")};
    const close=()=>{exit();warn("")};
    operatorEvents.addEventListener("expired",expired);
    window.addEventListener("pagehide",close);
    return ()=>{
      operatorEvents.removeEventListener("expired",expired);
      window.removeEventListener("pagehide",close);
    };
  },[]);
  useEffect(()=>{
    if(!until)return;
    function tick(){
      const seconds=Math.ceil((until-Date.now())/1000);
      if(seconds<=0){exit();warn("管理会话已结束，请重新验证。");return false}
      setRemaining(seconds);
      return true;
    }
    // Check again on resume and after local service restarts. Reads do not
    // extend the deadline. Temporary network failure cannot renew access.
    let active=true;
    const check=async()=>{
      if(document.hidden || !tick())return;
      const start=Date.now();
      try{
        const response=await operatorRequest("/api/operator/session",{signal:AbortSignal.timeout(5000)});
        if(!response.ok)return;
        const data=await response.json();
        if(active&&Number.isInteger(data.seconds))grant(Math.min(until,start+data.seconds*1000));
      }catch{/* An expired session is handled by operatorEvents. */}
    };
    const timer=window.setInterval(tick,1000);
    const refresh=window.setInterval(check,60000);
    window.addEventListener("focus",check);
    document.addEventListener("visibilitychange",check);
    return ()=>{
      active=false;
      window.clearInterval(timer);
      window.clearInterval(refresh);
      window.removeEventListener("focus",check);
      document.removeEventListener("visibilitychange",check);
    };
  },[until]);
  if(until)return <Management exit={exit} remaining={remaining}/>;
  async function verify(file:File){
    verification.current?.abort();
    const controller=new AbortController();
    verification.current=controller;
    wait(true);warn("");
    try{
      if(file.size>128)throw Error("请选择明琰管理密钥文件");
      const key=(await file.text()).trim();
      if(!/^[a-f0-9]{64}$/.test(key))throw Error("请选择本机的明琰管理.key 文件。图片和服务商 API 密钥无法解锁。");
      const expires=await authorize(key,controller.signal);
      setRemaining(Math.ceil((expires-Date.now())/1000));
      grant(expires);
    }catch(e){if(!controller.signal.aborted)warn(e instanceof Error?e.message:"验证失败")}
    finally{if(verification.current===controller)wait(false)}
  }
  return <main className="owner-gate"><section>
    <ShieldCheck size={32} color="#b2a8ff"/>
    <h1>明琰管理中心</h1>
    <p>用本机管理员文件解锁模型服务、素材入库和跨设备同步。仅当前页面有效，30 分钟后自动退出。</p>
    <KeyGuide/>
    <label className="button primary">{busy?"正在验证…":"选择管理密钥"}
      <input aria-label="管理密钥文件" disabled={busy} type="file" accept=".key" onChange={e=>{
        const file=e.target.files?.[0];e.target.value="";if(file)void verify(file)
      }}/></label>
    {error&&<p role="alert">{error}</p>}
    <a href="/">返回明琰首页</a>
  </section></main>;
}
