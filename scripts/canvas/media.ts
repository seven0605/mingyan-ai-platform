// Compiled alongside the browser bridge. All media bytes stay local to the
// editor origin. No project URLs or session capabilities are stored on nodes.
import {prepareImage} from "@workbench/lib/canvas/canvas-session-media";
import {uploadMediaFile} from "@workbench/services/file-storage";
import {imageMetadata,videoMetadata} from "@workbench/lib/canvas/canvas-node-factory";

const importUpdates=new EventTarget();
let importStatus="";
function progress(message){
    importStatus=message;
    importUpdates.dispatchEvent(new Event("change"));
}
function observeImport(cb){
    importUpdates.addEventListener("change",cb);
    return ()=>importUpdates.removeEventListener("change",cb);
}
async function localMedia(s,record){
    const signal=s.stop.signal;
    const res=await fetch("/bridge/blob",{method:"POST",signal,headers:{
        "Content-Type":"application/json","X-Canvas-Session":s.token
    },body:JSON.stringify({key:record.key})});
    if(!res.ok)throw new Error("素材有变化，请重新导入");
    const file=await res.blob();
    if(file.size!==record.size||!file.type.startsWith(record.type+"/"))throw new Error("文件不完整");
    const meta=record.type==="image"?imageMetadata(await prepareImage(file,signal)):
        videoMetadata(await uploadMediaFile(file,"media",signal));
    if(!meta.storageKey)throw new Error("画布存储不可用");
    return meta;
}

async function importEpisode(s,episode){
    if(!s || s!==session || s.importing || s.canvasId!==current()?.projectId)throw new Error("画布不可用或正在导入");
    s.importing=true;
    try{
        progress("正在核对本集素材…");
        const data=await send(s,"media",{episode});
        const snapshot=current();
        if(s!==session||s.canvasId!==snapshot?.projectId)throw new Error();
        const originals=snapshot.nodes.filter(n=>n.metadata?.mingyanKey);
        if(originals.some(n=>n.metadata.mingyanProject!==data.project))throw new Error("请为不同项目另建画布，避免混用素材");
        const existing=new Map(originals.map(n=>[n.metadata.mingyanKey,n]));
        const ids=new Map();
        const ops=[];
        const graph=[];
        const edges=new Set(snapshot.connections.map(c=>c.fromNodeId+"|"+c.toNodeId));
        function place(row,x,y,width,height,metadata){
            let node=existing.get(row.key);
            if(!node){
                const id=crypto.randomUUID();
                node={id,position:{x,y},width,height};
                ops.push({type:"add_node",id,nodeType:row.type,title:row.title,...node,metadata:{
                    ...metadata,mingyanProject:data.project,mingyanKey:row.key
                }});
            }
            ids.set(row.key,node.id);
            graph.push(node);
        }
        function link(from,to){
            const source=ids.get(from),target=ids.get(to);
            const k=source+"|"+target;
            if(source&&target&&!edges.has(k)){
                ops.push({type:"connect_nodes",fromNodeId:source,toNodeId:target});
                edges.add(k);
            }
        }
        const x0=snapshot.nodes.reduce((x,n)=>Math.max(x,n.position.x+n.width+180),0);
        const images=data.media.filter(m=>m.type==="image");
        const movies=data.media.filter(m=>m.type==="video");
        const columns=Math.max(1,Math.ceil(Math.sqrt(images.length*.85)));
        const shotX=x0+columns*208+150;
        const height=Math.max(Math.ceil(images.length/columns)*210,data.shots.length*330);
        const shotStep=height/data.shots.length;
        const files=data.media.filter(m=>!existing.has(m.key));
        const required=files.reduce((v,f)=>v+f.size,0);
        const space=await navigator.storage?.estimate?.();
        if(space&&space.quota-space.usage<required)throw new Error("本机画布存储空间不足");
        const ready=new Map();
        let loaded=0;
        for(const file of files){
            progress("正在导入本地素材 "+(loaded+1)+" / "+files.length+" · "+file.title);
            ready.set(file.key,await localMedia(s,file));
            loaded++;
        }
        if(session!==s||current()?.projectId!==s.canvasId)throw new Error();
        if(snapshot.nodes!==current().nodes||snapshot.connections!==current().connections)
            throw new Error("画布已变化，请待编辑完成再导入");
        images.forEach((m,i)=>{
            const meta=ready.get(m.key)??existing.get(m.key).metadata;
            const ratio=(meta.naturalWidth||1)/(meta.naturalHeight||1);
            const w=Math.round(180*Math.min(1,ratio)),h=Math.round(180*Math.min(1,1/ratio));
            place(m,x0+i%columns*208+Math.floor((180-w)/2),Math.floor(i/columns)*210+Math.floor((180-h)/2),w,h,meta);
        });
        data.shots.forEach((shot,i)=>{
            const y=Math.round(shotStep*(i+.5)-138);
            const label="第 "+episode+" 集 · 组 "+shot.groups.join("、")+" · "+shot.seconds+" 秒";
            const refList=shot.refs.map(r=>r.index+" "+r.name+(r.key?"":"（缺图）")).join("　");
            const content=label+"\n"+(shot.recorded?"已生成 · 实际参考图":"待生成 · 计划参考图")+"\n\n"+refList+"\n\n"+shot.prompt;
            place({key:shot.key,title:label,type:"text"},shotX,y,372,276,{content,status:"success",fontSize:14});
            for(const r of shot.refs)link(r.key,shot.key);
            if(shot.video){
                const m=movies.find(v=>v.key===shot.video);
                const meta=ready.get(m.key)??existing.get(m.key).metadata;
                const ratio=(meta.naturalWidth||16)/(meta.naturalHeight||9);
                const w=Math.round(Math.min(432,290*ratio)),h=Math.round(w/ratio);
                place(m,shotX+495,y+Math.round((276-h)/2),w,h,meta);
                link(shot.key,m.key);
            }
        });
        const connections=ops.filter(o=>o.type==="connect_nodes").length;
        const nodes=ops.length-connections;
        const left=Math.min(...graph.map(n=>n.position.x)),top=Math.min(...graph.map(n=>n.position.y));
        const width=Math.max(...graph.map(n=>n.position.x+n.width))-left;
        const totalHeight=Math.max(...graph.map(n=>n.position.y+n.height))-top;
        const agent=useAgentStore.getState();
        const available=Math.max(300,innerWidth-(agent.panelOpen?agent.width:0));
        const k=Math.max(.1,Math.min(1,(available-78)/width,(innerHeight-190)/totalHeight));
        ops.push({type:"select_nodes",ids:[]},{type:"set_viewport",viewport:{
            k,x:(available-width*k)/2-left*k,y:(innerHeight-totalHeight*k)/2-top*k-10
        }});
        // Only host-authored add/connect/view operations are allowed here.
        // Commit one undoable transaction even when there are many references.
        const ctx=useAgentStore.getState().canvasContext;
        if(!ctx||ctx.snapshot.projectId!==s.canvasId||s!==session)throw new Error();
        const result=await ctx.applyOps(ops);
        if(useAgentStore.getState().canvasContext?.applyOps!==ctx.applyOps||s!==session)throw new Error();
        useAgentStore.getState().setCanvasContext({...ctx,snapshot:result});
        const note=data.missing.length?" · 未找到 "+data.missing.join("、"):"";
        progress("本集 "+images.length+" 张图 · "+movies.length+" 条视频 · "+data.shots.length+" 张分镜卡。新增 "+nodes+" 个节点、"+connections+" 条连线"+note);
        return {images:images.length,videos:movies.length,shots:data.shots.length,nodes,connections,missing:data.missing};
    }catch(error){
        if(session===s)progress(error instanceof Error&&/^(画布已变化|请为不同项目|本机画布存储)/.test(error.message)?error.message:"未完成导入，请核对本集分镜、素材文件与连接状态");
        throw error;
    }finally{s.importing=false}
}
