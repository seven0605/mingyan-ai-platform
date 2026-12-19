import {useEffect,useState,useRef,useLayoutEffect} from "react";
import {readImageBlob as readMediaBlob} from "@workbench/services/image-storage";

import {readMediaBlob as readAudio} from "@workbench/services/file-storage";
const actions=new Map();
const canvasBatches=new Map<string,string>();
const nodePreferences=new Map<string,{ratio:string,seconds:number}>();
const preferenceStore="mingyan.canvas.video-options.v1";
function readPreferences(){
    try{
        const entries=JSON.parse(localStorage.getItem(preferenceStore)||"[]");
        if(Array.isArray(entries))for(const [key,value] of entries.slice(-512)){
            if(typeof key==="string"&&key.length<=512&&Number.isInteger(value?.seconds)
              && value.seconds>0&&value.seconds<=45&&["16:9","9:16"].includes(value.ratio))
                remember(nodePreferences,key,value,512);
        }
    }catch{/* Disabled storage must not prevent local creation. */}
}
readPreferences();
function savePreferences(key,value){
    readPreferences();
    remember(nodePreferences,key,value,512);
    try{localStorage.setItem(preferenceStore,JSON.stringify([...nodePreferences]));}catch{}
}
function remember(map,key,value,limit){
    map.delete(key);
    map.set(key,value);
    if(map.size>limit)map.delete(map.keys().next().value);
}
function currentBatch(){
    const scope=location.pathname+location.search+location.hash;
    if(!canvasBatches.has(scope))remember(canvasBatches,scope,crypto.randomUUID().replaceAll("-",""),128);
    return canvasBatches.get(scope);
}
const prefix="mingyan-action-"+crypto.randomUUID()+"-";

async function call(action,data,signal?) {
    const res=await fetch("/bridge/models/"+action,{method:"POST",cache:"no-store",credentials:"omit",
        headers:{"Content-Type":"application/json","X-Mingyan-Canvas":"1"},
        body:JSON.stringify(data),signal,redirect:"error"});
    if(!res.ok)throw Object.assign(new Error((await res.json().catch(()=>({}))).detail||"明琰请求失败，请核对设置"),{status:res.status});
    return action==="result" && data.offset===undefined?res.blob():res.json();
}

async function nodeScope(id:string) {
    const data=new TextEncoder().encode(location.pathname+"|"+id);
    return Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256",data)),
        b=>b.toString(16).padStart(2,"0")).join("");
}

async function receiveMovie(action,data,signal,notify) {
    let offset=0,total=0;
    const parts:Uint8Array[]=[];
    do {
        signal?.throwIfAborted();
        const part=await retryRead(action,{...data,offset},signal,notify);
        if(!Number.isSafeInteger(part.total)||part.total<=0||part.total>2**31||
           part.offset!==offset||(total&&part.total!==total))throw Error("视频接收不完整，请重新打开画布");
        total=part.total;
        const raw=atob(part.chunk);
        if(!raw.length||raw.length+offset>total)throw Error("本机视频分段不完整");
        const bytes=new Uint8Array(raw.length);
        for(let i=0;i<raw.length;i++)bytes[i]=raw.charCodeAt(i);
        parts.push(bytes);
        offset+=raw.length;
        notify("正在接收视频 "+Math.floor(offset*100/total)+"%");
    } while(offset<total);
    const blob=new Blob(parts,{type:"video/mp4"});
    if(blob.size!==total)throw Error("视频写入不完整");
    notify("视频已接收，正在写入画布…");
    return blob;
}

// The only operation retried here is reading a specific, existing job.
async function retryRead(route:"status"|"result",data,signal,notify){
    let retries=0;
    for(;;){
        signal.throwIfAborted();
        try{return await call(route,data,signal)}
        catch(e){
            signal.throwIfAborted();
            if(!(e instanceof TypeError || e.status>=500 || e.status===408 || e.status===429 ||
                (e.status===404 && retries<3)))throw e;
            notify("连接中断，正在自动恢复…");
            await new Promise(r=>setTimeout(r, Math.min(10000,500*2**retries++)));
        }
    }
}

export function videoBinding(projectId,node,id){
    return {projectId,nodeId:node.id,id,prior:node.metadata?.storageKey||node.metadata?.content||""};
}
export function ownsVideo(node,job){
    return node?.type==="video" && node.id===job.nodeId && node.metadata?.mingyanMovie?.id===job.id &&
        !node.metadata?.webVideoTask && (node.metadata?.storageKey||node.metadata?.content||"")===job.prior;
}
async function scopeFor(job){
    return nodeScope(JSON.stringify([job.projectId,job.nodeId]));
}
export async function awaitMovie(job,signal,notify){
    const data={id:job.id,nodeScope:await scopeFor(job)};
    for(;;){
        const report=await retryRead("status",data,signal,notify);
        if(report.state==="failed")throw Error(report.message);
        if(report.state==="done")break;
        notify(report.message);
        await new Promise(r=>setTimeout(r,1800));
    }
    const blob=await receiveMovie("result",{id:job.id},signal,notify);
    notify("");
    return {blob,mimeType:"video/mp4"};
}

// On project open, watch the saved output nodes, even if none is selected.
export function resumeMovies(projectId,nodes,commit,fail){
    const controller=new AbortController(), signal=controller.signal;
    for(const node of nodes){
        const job=node.metadata?.mingyanMovie;
        if(!job || job.projectId!==projectId || !ownsVideo(node,job))continue;
        void awaitMovie(job,signal,()=>{}).then(async result=>{
            signal.throwIfAborted();
            await commit(job,result,signal);
        }).catch(error=>{if(!signal.aborted)fail(job,error.message||"视频未能保存，请检查本机空间")});
    }
    return ()=>controller.abort();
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

        const {kind,ratio,seconds,expectedFen,model}=action;
        if(kind==="image" && action.existing){
            action.notify("已使用原图，未重新计费");
            return {dataUrl:action.existing.url};
        }
        if(refs.length>model.maxImages)throw new Error("超出模型参考图上限");
        // Bound base64 expansion before assembling a large in-memory request.
        let bytes=new TextEncoder().encode(prompt).byteLength+8192;
        async function encodeMedia(blob){
            signal.throwIfAborted();
            bytes+=Math.ceil(blob.size/3)*4+128;
            if(bytes>64*1024*1024)throw new Error("参考素材总量过大，请压缩或减少素材后重试");
            return asData(blob);
        }
        const videoData=[];
        if(videos.length>10)throw new Error("最多 10 条参考视频");
        for(const ref of videos){
            if(!ref.storageKey)throw new Error("请使用本地参考视频");
            const blob=await readAudio(ref.storageKey,undefined,{signal});
            if(!blob || blob.size>32*1024*1024 || !["video/mp4","video/webm","video/quicktime"].includes(blob.type))
                throw new Error("请使用 32 MB 以内的 MP4、MOV 或 WebM 参考视频");
            videoData.push(await encodeMedia(blob));
        }
        const audioData=[];
        if(audios.length>10)throw new Error("最多 10 条 MP3 参考");
        for(const ref of audios){
            if(!ref.storageKey)throw new Error("请使用已上传的本地 MP3");
            const blob=await readAudio(ref.storageKey,undefined,{signal});
            if(!blob || blob.size>12*1024*1024 || !["audio/mpeg","audio/mp3"].includes(blob.type))
                throw new Error("请使用 12 MB 以内的 MP3");
            audioData.push(await encodeMedia(blob.slice(0,blob.size,"audio/mpeg")));
        }
        const images=[];
        for(const ref of refs){
            const url=ref.url||ref.dataUrl;
            if(!ref.storageKey&&!/^(data:image\/|blob:)/i.test(url||""))
                throw new Error("请上传本地参考图后再生成");
            const blob=await readMediaBlob(ref.storageKey,url,{signal});
            if(blob.size>12*1024*1024)throw new Error("参考图最大 12 MB");
            images.push(await encodeMedia(blob));
        }
        if(action.checkOnly){
            const report=await call("references",{images,videos:videoData,audios:audioData,version:model.version,
                board:await action.board,prompt},signal);

            action.notify(report.message);
            return report.ready;
        }
        const id=kind==="video"?action.job.id:crypto.randomUUID();
        try{await call("submit",{id,kind,board:await action.board,nodeScope:kind==="video"?await scopeFor(action.job):undefined,prompt,images,videos:videoData,audios:audioData,batch:kind==="video"?action.batch:undefined,version:model.version,ratio,seconds,expectedFen},signal)}
        catch(e){
            // A dropped acknowledgement may still mean the server accepted it.
            if(kind!=="video" || !(e instanceof TypeError || e.status>=500))throw e;
        }
        if(kind==="video")return await awaitMovie(action.job,signal,action.notify);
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
        if(!signal.aborted && action.kind==="video"){
            action.problem=e instanceof TypeError?"本机连接中断，请先核对原任务，避免重复提交。":
                String(e.message||"未能完成视频，请检查节点中的素材和任务状态。").slice(0,500);
        }
        action.notify(signal.aborted?"已停止本地等待，已提交的任务可能计费，请核对订单":e.message||"明琰请求中断，请先核对订单");
        throw e;
    }finally{action.unlock()}
}

export function SharedModels({node,mode,prompt,isRunning,submit,config,open,linkedText=false}){
    const [model,setModel]=useState(null);
    const [pending,setPending]=useState<any[]>([]);
    useEffect(()=>{
        setPending([]);
        if(!open || mode!=="image" || isRunning || node.metadata?.storageKey || node.metadata?.status!=="error")return;
        const controller=new AbortController();
        call("image-interruptions",{},controller.signal).then(items=>{
            if(!controller.signal.aborted)setPending(items);
        }).catch(()=>{});
        return ()=>controller.abort();
    },[mode,node.id,open,isRunning,node.metadata?.storageKey,node.metadata?.status]);
    const [info,setInfo]=useState("");
    const [checking,setChecking]=useState(false);
    const preferenceKey=JSON.stringify([location.pathname,node.id,mode]);
    const last=nodePreferences.get(preferenceKey);
    const [seconds,setSeconds]=useState(last?.seconds||Number(config.videoSeconds)||5);
    const [ratio,setRatio]=useState(last?.ratio||(/^(9:16|720x1280|1080x1920)$/.test(config.size)?"9:16":"16:9"));
    useEffect(()=>{if(open&&mode==="video"&&Number.isInteger(seconds)&&seconds>0&&seconds<=45)savePreferences(preferenceKey,{ratio,seconds});},[preferenceKey,open,mode,seconds,ratio]);
    const busy=useRef(false);
    useEffect(()=>{
        if(!isRunning)busy.current=false;
    },[isRunning]);
    useEffect(()=>{
        if(!open||!["text","image","video"].includes(mode))return;
        setModel(null);
        if(!busy.current)setInfo("");
        const controller=new AbortController();
        call("config",{kind:mode},controller.signal).then(data=>{
            if(controller.signal.aborted)return;
            setModel(data);
            if(mode==="video")setSeconds(s=>Math.max(data.minSeconds,Math.min(data.maxSeconds,s)));
        }).catch(error=>{if(!controller.signal.aborted)setInfo(error.message)});
        return ()=>controller.abort();
    },[mode,open]);
    if(!["text","image","video"].includes(mode))return <small>当前节点仅支持本地编辑</small>;
    const video=mode==="video";
    isRunning=isRunning||Boolean(video&&node.metadata?.mingyanMovie?.nodeId===node.id && ownsVideo(node,node.metadata.mingyanMovie));
    const expectedFen=model&&video?model.perClipFen+model.perSecondFen*seconds:0;
    const valid=Boolean(model&&(!video||Number.isInteger(seconds)&&seconds>=model.minSeconds&&seconds<=model.maxSeconds));
    function send(e,checkOnly=false,existing=null){
        e.stopPropagation();
        if(!e.nativeEvent.isTrusted||busy.current||!valid||isRunning||(!checkOnly&&!linkedText&&!prompt.trim()))return;
        busy.current=true;
        const ticket=prefix+crypto.randomUUID();
        const unlock=()=>{busy.current=false;setChecking(false);};
        setChecking(checkOnly);
        actions.set(ticket,{checkOnly,existing,board:video?nodeScope("materials-v1"):undefined,id:node.id,kind:mode,batch:currentBatch(),ratio,seconds:video?seconds:0,expectedFen,model,prompt,notify:setInfo,unlock});
        setInfo(checkOnly?"正在传递并核对素材，不生成视频…":"准备中");
        try{submit(ticket)}catch{
            actions.delete(ticket);
            unlock();
            setInfo("任务未启动，请检查节点");
            return;
        }
        setTimeout(()=>{if(actions.delete(ticket)){unlock();setInfo("任务未启动，请检查节点")}},10000);
    }
    const button={borderRadius:8,border:"1px solid #8176d9",padding:"6px 10px",background:"#39345c",color:"#f4f2ff",cursor:"pointer"};
    const field={padding:"4px 5px",background:"#26263a",color:"white",border:"1px solid #5c5c73",borderRadius:6};
    return <div data-mingyan-shared={mode} style={{fontSize:12,marginBottom:9,lineHeight:1.5}} onKeyDown={e=>e.stopPropagation()}>
        <div style={{display:"flex",alignItems:"center",gap:8,flexWrap:"wrap"}}>
            {mode==="image" && !isRunning && pending.length>0 &&
             <div style={{width:"100%"}}>本机有未保存的图片，核对后可直接使用
              {pending.map(item=><button type="button" style={button} key={item.key}
                disabled={!valid||!prompt.trim()} onClick={e=>send(e,false,item)}>
                <img src={item.url} style={{width:90,verticalAlign:"middle",marginRight:6}}/>使用这张图 · 免费
              </button>)}
             </div>}
            <strong>明琰生成</strong>
            <span style={{opacity:.8}}>{model?"平台统一提供":!info?"准备中…":""}</span>
        </div>
        {open&&model&&<div style={{display:"flex",gap:8,flexWrap:"wrap",alignItems:"center",marginTop:8}}>
            {mode!=="text"&&<select style={field} aria-label="明琰画幅" disabled={isRunning} value={ratio} onChange={e=>setRatio(e.target.value)}>
                <option>16:9</option><option>9:16</option>{!video&&<option>1:1</option>}
            </select>}
            {video&&<label><input aria-label="明琰时长" style={{...field,width:55}} type="number" min={model.minSeconds} max={model.maxSeconds} value={seconds||""}
                disabled={isRunning} onChange={e=>setSeconds(Number(e.target.value))}/> 秒 · 720p</label>}
            <button type="button" style={{...button,background:"#6451d8",opacity:valid&&!isRunning&&(linkedText||prompt.trim())?1:.55}} onClick={send} disabled={checking||isRunning||!valid||(!linkedText&&!prompt.trim())}>
                {isRunning?"正在生成…":video?"生成视频 · 预计 ¥"+(expectedFen/100).toFixed(2):mode==="text"?"生成文本（计费）":"生成图片（计费）"}
            </button>
            {video&&<button type="button" style={button} disabled={isRunning||checking||!valid}
                title="自动传递并逐份核对，不创建视频任务" onClick={e=>send(e,true)}>
                {checking?"核对中…":"检查素材（免费）"}
            </button>}
            <div style={{width:"100%",opacity:.8}}>{video?"参考图模式 · "+model.minSeconds+"–"+model.maxSeconds+" 秒 · 生成或检查时自动临时传递所选素材，持链接者可读":"一次生成一份 · 提示词与参考图会发给所选服务"}。</div>
        </div>}
        {info&&<div role="status" style={{marginTop:5}}>{info}</div>}
    </div>;
}

// Keep the selected node's controls readable at low zoom and inside the editor.
export function CanvasPanel({id,scale,children}){
    const ref=useRef<HTMLDivElement>(null);
    useLayoutEffect(()=>{
        const panel=ref.current;
        const node=panel?.closest<HTMLElement>("[data-node-id]");
        if(!node||!panel)return;
        let frame=0;
        const align=()=>{
            frame=0;
            const bounds=node.getBoundingClientRect();
            const center=bounds.left+bounds.width/2;
            const half=panel.offsetWidth/2+12;
            const shift=center<0||center>innerWidth?0:Math.max(half,Math.min(innerWidth-half,center))-center;
            panel.style.setProperty("--panel-shift",shift+"px");
        };
        const update=()=>{if(!frame)frame=requestAnimationFrame(align)};
        const observer=new MutationObserver(update);
        for(let parent:HTMLElement|null=node;parent&&parent!==document.body;parent=parent.parentElement){
            observer.observe(parent,{attributes:true,attributeFilter:["style"]});
        }
        window.addEventListener("resize",update);
        align();
        return ()=>{observer.disconnect();window.removeEventListener("resize",update);cancelAnimationFrame(frame)};
    },[id]);
    return <div ref={ref} data-node-panel={id} className="absolute left-1/2 top-full z-[70] pt-4"
        style={{width:"min(600px, calc(100vw - 24px))",transformOrigin:"top center",
            transform:"translateX(-50%) scale("+(1/scale)+") translateX(var(--panel-shift,0px))"}}>
        {children}
    </div>;
}
