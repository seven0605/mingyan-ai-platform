import {useEffect,useState,useRef} from "react";
import {readImageBlob as readMediaBlob} from "@workbench/services/image-storage";

import {readMediaBlob as readAudio} from "@workbench/services/file-storage";
const actions=new Map();
const canvasBatches=new Map<string,string>();
const nodePreferences=new Map<string,{ratio:string,seconds:number}>();
function currentBatch(){
    const scope=location.pathname+location.search+location.hash;
    if(!canvasBatches.has(scope))canvasBatches.set(scope,crypto.randomUUID().replaceAll("-",""));
    return canvasBatches.get(scope);
}
const prefix="mingyan-action-"+crypto.randomUUID()+"-";

async function call(action,data,signal?) {
    const res=await fetch("/bridge/models/"+action,{method:"POST",cache:"no-store",credentials:"omit",
        headers:{"Content-Type":"application/json","X-Mingyan-Canvas":"1"},
        body:JSON.stringify(data),signal,redirect:"error"});
    if(!res.ok)throw new Error((await res.json().catch(()=>({}))).detail||"明琰请求失败，请核对设置");
    return action==="result"?res.blob():res.json();
}

export function takeAction(id,mode,text){
    if(typeof text!=="string"||!text.startsWith(prefix))return null;
    const item=actions.get(text);
    actions.delete(text);
    if(!item||item.id!==id||item.kind!==mode)throw new Error("本次明琰操作已失效");
    return item;
}

function asData(blob){
    return new Promise<string>((resolve,reject)=>{
        const reader=new FileReader();
        reader.onload=()=>resolve(String(reader.result));
        reader.onerror=()=>reject(new Error("无法读取图片"));
        reader.readAsDataURL(blob);
    });
}

export async function sharedResult(action,prompt,refs,signal,videos=[],audios=[]){
    try{
        if(videos?.length)throw new Error("请断开视频参考");
        const {kind,ratio,seconds,expectedFen,model}=action;
        if(refs.length>model.maxImages)throw new Error("超出模型参考图上限");
        const audioData=[];
        if(audios.length>10)throw new Error("最多 10 条 MP3 参考");
        for(const ref of audios){
            if(!ref.storageKey)throw new Error("请使用已上传的本地 MP3");
            const blob=await readAudio(ref.storageKey,undefined,{signal});
            if(!blob || blob.size>12*1024*1024 || !["audio/mpeg","audio/mp3"].includes(blob.type))
                throw new Error("请使用 12 MB 以内的 MP3");
            audioData.push(await asData(blob.slice(0,blob.size,"audio/mpeg")));
        }
        const images=[];
        for(const ref of refs){
            const url=ref.url||ref.dataUrl;
            if(!ref.storageKey&&!/^(data:image\/|blob:)/i.test(url||""))
                throw new Error("请上传本地参考图后再生成");
            const blob=await readMediaBlob(ref.storageKey,url,{signal});
            if(blob.size>12*1024*1024)throw new Error("参考图最大 12 MB");
            images.push(await asData(blob));
        }
        const id=crypto.randomUUID();
        await call("submit",{id,kind,prompt,images,audios:audioData,batch:kind==="video"?action.batch:undefined,version:model.version,ratio,seconds,expectedFen},signal);
        for(;;){
            signal.throwIfAborted();
            const state=await call("status",{id},signal);
            if(state.state==="failed")throw new Error(state.message);
            if(state.state==="done")break;
            action.notify(state.message);
            await new Promise(r=>setTimeout(r,1500));
        }
        const blob=await call("result",{id},signal);
        action.notify("");
        if(kind==="text")return blob.text();
        if(kind==="image")return {dataUrl:await asData(blob)};
        return {blob,mimeType:"video/mp4"};
    }catch(e){
        action.notify(signal.aborted?"已停止本地等待，已提交的任务可能计费，请核对订单":e.message||"明琰请求中断，请先核对订单");
        throw e;
    }finally{action.unlock()}
}

export function SharedModels({node,mode,prompt,isRunning,submit,config,open,setOpen}){
    const [model,setModel]=useState(null);
    const [info,setInfo]=useState("");
    const preferenceKey=currentBatch()+"|"+node.id+"|"+mode;
    const last=nodePreferences.get(preferenceKey);
    const [seconds,setSeconds]=useState(last?.seconds||Number(config.videoSeconds)||5);
    const [ratio,setRatio]=useState(last?.ratio||(/^(9:16|720x1280|1080x1920)$/.test(config.size)?"9:16":"16:9"));
    useEffect(()=>{if(open&&mode==="video"&&seconds)nodePreferences.set(preferenceKey,{ratio,seconds});},[preferenceKey,open,mode,seconds,ratio]);
    const busy=useRef(false);
    useEffect(()=>{
        if(!isRunning)busy.current=false;
    },[isRunning]);
    useEffect(()=>{
        if(!open)return;
        const controller=new AbortController();
        call("config",{kind:mode},controller.signal).then(data=>{
            if(controller.signal.aborted)return;
            setModel(data);
            if(mode==="video")setSeconds(s=>Math.max(data.minSeconds,Math.min(data.maxSeconds,s)));
        }).catch(error=>{if(!controller.signal.aborted)setInfo(error.message)});
        return ()=>controller.abort();
    },[mode,open]);
    if(!["text","image","video"].includes(mode)||!["text","image","video","config"].includes(node.type))return null;
    const video=mode==="video";
    const expectedFen=model&&video?model.perClipFen+model.perSecondFen*seconds:0;
    const valid=Boolean(model&&(!video||Number.isInteger(seconds)&&seconds>=model.minSeconds&&seconds<=model.maxSeconds));
    function send(e){
        e.stopPropagation();
        if(!e.nativeEvent.isTrusted||busy.current||!valid||isRunning||!prompt.trim())return;
        busy.current=true;
        const ticket=prefix+crypto.randomUUID();
        const unlock=()=>{busy.current=false};
        actions.set(ticket,{id:node.id,kind:mode,batch:currentBatch(),ratio,seconds:video?seconds:0,expectedFen,model,prompt,notify:setInfo,unlock});
        setInfo("准备中");
        submit(ticket);
        setTimeout(()=>{if(actions.delete(ticket)){unlock();setInfo("任务未启动，请检查节点")}},10000);
    }
    const button={borderRadius:8,border:"1px solid #8176d9",padding:"6px 10px",background:"#39345c",color:"#f4f2ff",cursor:"pointer"};
    const field={padding:"4px 5px",background:"#26263a",color:"white",border:"1px solid #5c5c73",borderRadius:6};
    return <div data-mingyan-shared={mode} style={{fontSize:12,marginBottom:9,lineHeight:1.5}} onKeyDown={e=>e.stopPropagation()}>
        <div style={{display:"flex",alignItems:"center",gap:8,flexWrap:"wrap"}}>
            <button type="button" style={button} aria-expanded={open} onClick={()=>{if(!open){setModel(null);setInfo("")}setOpen(!open)}}>明琰生成 {open?"▴":"▾"}</button>
            <span style={{opacity:.8,overflowWrap:"anywhere"}}>{open?model?.model||(!info?"读取配置中…":""):"使用平台 API 设置"}</span>
        </div>
        {open&&model&&<div style={{display:"flex",gap:8,flexWrap:"wrap",alignItems:"center",marginTop:8}}>
            {mode!=="text"&&<select style={field} aria-label="明琰画幅" disabled={isRunning} value={ratio} onChange={e=>setRatio(e.target.value)}>
                <option>16:9</option><option>9:16</option>{!video&&<option>1:1</option>}
            </select>}
            {video&&<label><input aria-label="明琰时长" style={{...field,width:55}} type="number" min={model.minSeconds} max={model.maxSeconds} value={seconds||""}
                disabled={isRunning} onChange={e=>setSeconds(Number(e.target.value))}/> 秒 · 720p</label>}
            <button type="button" style={{...button,background:"#6451d8",opacity:valid&&!isRunning&&prompt.trim()?1:.55}} onClick={send} disabled={isRunning||!valid||!prompt.trim()}>
                {isRunning?"正在生成…":video?"生成视频 · 预计 ¥"+(expectedFen/100).toFixed(2):mode==="text"?"生成文本（计费）":"生成图片（计费）"}
            </button>
            <div style={{width:"100%",opacity:.8}}>{video?"参考图模式 · "+model.minSeconds+"–"+model.maxSeconds+" 秒 · 已连线的图片和 MP3 将通过临时链接发给视频服务":"一次生成一份 · 提示词与参考图会发给所选服务"}。收起可切回画布原通道。</div>
        </div>}
        {info&&<div role="status" style={{marginTop:5}}>{info}</div>}
    </div>;
}
