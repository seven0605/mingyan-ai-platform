import {archiveTransform} from "./archive-build.mjs";
import {managedClassic} from "./managed-controls.mjs";
import {readFileSync} from "node:fs";
import {resolve} from "node:path";

export function sharedPlugin(edition){
  const studio=edition==="studio", seen=new Set(), archives=new Set();
  const virtual=resolve("src/__mingyan_shared.tsx");
  return {
    name:"mingyan-models",enforce:"pre",
    resolveId(name){if(name==="virtual:mingyan-shared")return virtual},
    load(id){
      if(id!==virtual)return;
      let source=readFileSync(new URL("./shared.tsx",import.meta.url),"utf8");
      if(!studio)source=source.replace('import {readImageBlob as readMediaBlob} from "@workbench/services/image-storage";',
        'import {getImageBlob} from "@/services/image-storage"; async function readMediaBlob(key,url,{signal}) {return key?getImageBlob(key):(await fetch(url,{signal})).blob()}');
      if(!studio)source=source.replace('import {readMediaBlob as readAudio} from "@workbench/services/file-storage";',
        'import {getMediaBlob as readAudio} from "@/services/file-storage";');
      return source;
    },
    transform(code,id){
      if(id.endsWith("/shared/src/plugins.ts") || id.endsWith("/plugins.ts")){
        code=code.replaceAll("插件操作未完成，请重试或联系插件作者。","生成未完成，请查看节点下方的任务状态。");
      }
      const packed=archiveTransform(code,id,studio,archives);
      if(packed!==undefined){
        if(!id.endsWith("/lib/canvas/canvas-generation-helpers.ts"))return packed;
        code=packed;
      }
      if(!studio){
        const next=managedClassic(code,id,seen);
        if(next!==code&&!id.endsWith("/pages/canvas/project.tsx"))return next;
        code=next;
      }
      if(id.endsWith("/lib/canvas/canvas-generation-helpers.ts")){
        const before=studio?'activeNodes.has(node.id)) return node;':'? hasResumableVideoTask(node)';
        const bound='(node.type==="video" && node.metadata?.mingyanMovie?.nodeId===node.id'+
          (studio?' && node.metadata.mingyanMovie.projectId===projectId':'')+
          ' && (node.metadata.storageKey||node.metadata.content||"")===node.metadata.mingyanMovie.prior)';
        if(!code.includes(before))throw Error("Missing interrupted video guard");
        seen.add("resume");
        return code.replace(before,studio?'activeNodes.has(node.id) || '+bound+') return node;':'? '+bound+' || hasResumableVideoTask(node)');
      }
      if(studio && id.endsWith("/components/canvas/nodes/media.tsx")){
        // Old desktop nodes may carry a generic plugin error in the saved document.
        const anchor='if (node.metadata?.status === "error") return (';
        if(!code.includes(anchor))throw Error("Missing media warning surface");
        seen.add("mediaError");
        return code.replace(anchor,`if(node.type===CanvasNodeType.Image && node.metadata?.status==="error" &&
          (!node.metadata.errorDetails||node.metadata.errorDetails.includes("插件作者"))){
            return <div role="alert" className="px-4 text-center text-xs text-red-300">
              图片尚未保存，请选中节点查看任务状态。
            </div>;
          }
          if(node.type===CanvasNodeType.Video && node.metadata?.status==="error" &&
          !node.metadata.webVideoTask && !node.metadata.tasks?.length){
          const reason=node.metadata.errorDetails;
          const legacy=!reason||reason.includes("插件作者");
          return <div className="flex max-w-[280px] flex-col items-center gap-2 px-4 text-center">
            <div role="alert" className="text-xs leading-5 text-red-300">
              {legacy?"视频尚未生成，旧版未保存具体原因。":reason}
            </div>
            {(legacy||reason.includes("素材库"))&&<div className="text-xs leading-5">
              生成时自动传递参考素材，也可先免费检查。
            </div>}
          </div>;
        }
        `+anchor);
      }
      if(id.endsWith("/components/canvas/canvas-node-generation.ts")){
        // Bind chips to resource IDs, including individual children of a group.
        // A removed reference must never collapse all later prompt slots.
        const marker="const inputByNodeId = new Map(inputs.map((input) => [input.nodeId, input]));";
        if(!code.includes(marker)||!code.includes("if (input) {"))throw Error("Missing canvas mention resolver");
        seen.add("mentions");
        code=code.replace(marker,marker+
          " for(const item of flattenGenerationInputs(inputs))inputByNodeId.set(item.nodeId,item);")
          .replace("if (input) {",'if(!input)throw Error("提示词中的 @ 素材已断开，请重新连接后生成。"); if (input) {')
          .replace('label = generationLabel(resource.type, counts[resource.type]++);',
            'label = resource.type==="text" ? generationLabel("text",counts.text++) : ({image:"@图片",audio:"@音频",video:"@视频"}[resource.type]+(++counts[resource.type]));');
        if(!studio)code=code.replace('if (sourceNode?.type === CanvasNodeType.Config && Boolean(sourceNode.metadata?.composerContent?.trim())) {',
          'if (prompt.includes("@[node:") || (sourceNode?.type === CanvasNodeType.Config && Boolean(sourceNode.metadata?.composerContent?.trim()))) {');
        return code;
      }
      const panel=id.endsWith("/components/canvas/canvas-node-prompt-panel.tsx");
      const generation=id.endsWith(studio?"/pages/canvas/hooks/use-node-generation.ts":"/pages/canvas/project.tsx");
      if(!panel&&!generation)return;
      function patch(old,next){
        if(!code.includes(old))throw new Error("Canvas hook missing: "+old);
        code=code.replace(old,next);
      }
      if(panel){
        seen.add("panel");
        patch("const submit = () => {", "const submit = (ticket:string) => { if(typeof ticket!=='string')return;");
        patch('onSubmit={submit}', 'onSubmit={()=>{}}');
        // Keep the prompt editor, photography controls, references and Stop.
        // Remove the fallback channel picker and unmediated generation button.
        const start=code.indexOf('{mode === "image" ? (',code.indexOf('<CanvasPromptLibrary '));
        const stop=code.indexOf('</div>\n                <Button',start);
        const end=code.indexOf('</Button>',stop);
        if(start<0||stop<0||end<0)throw Error("Missing canvas model controls");
        code=code.slice(0,start)+code.slice(stop,end).replace("<Button","{isRunning && <Button")+"</Button>}"+code.slice(end+9);
        patch('<CanvasPromptLibrary onSelect={updatePrompt} />','');
        patch(studio?"const text = prompt;":"const text = prompt.trim();",
              "const text = typeof ticket==='string'?ticket:prompt"+(studio?"":".trim()")+";");
        patch("<CanvasNodeReferenceBar ", '<SharedModels key={node.id+mode} node={node} mode={mode} prompt={prompt} config={config} open={true} submit={submit} isRunning={isRunning}/><CanvasNodeReferenceBar ');
        return 'import {SharedModels} from "virtual:mingyan-shared";\n'+code;
      }
      seen.add("generation");
      if(!studio){
        const end="}, [projectId, projectLoaded, updateProject, viewport]);";
        patch(end,end+`
          useEffect(()=>{
            function flushViewport(){
              if(!projectLoaded || !viewportSaveTimerRef.current)return;
              clearTimeout(viewportSaveTimerRef.current);
              viewportSaveTimerRef.current=null;
              updateProject(projectId,{viewport:viewportRef.current});
            }
            window.addEventListener("mingyan:save-viewport",flushViewport);
            return ()=>window.removeEventListener("mingyan:save-viewport",flushViewport);
          },[projectId, projectLoaded, updateProject]);`);
      }
      patch("const generationConfig = buildGenerationConfig(effectiveConfig, sourceNode, mode);\n            if (!isAiConfigReady(generationConfig, generationConfig.model)) {",
        `const myAction = takeAction(nodeId,mode,prompt);
         if(!myAction){${studio?'throw new Error("请使用明琰生成");':'message.info("请在节点中核对生成选项后提交。");return;'}}\n         prompt=myAction.prompt;
         // Resolve the node's own references without creating or editing any output node.
         if(myAction.checkOnly){
           try {
             const context = ${studio
               ? "buildNodeGenerationContext(nodeId,nodesRef.current,connectionsRef.current,prompt,commandContext.scope)"
               : "await hydrateNodeGenerationContext(buildNodeGenerationContext(nodeId,nodesRef.current,connectionsRef.current,prompt))"};
             const ready=await sharedResult(myAction,context.prompt,context.referenceImages,new AbortController().signal,
                                context.referenceVideos,context.referenceAudios);
             if(ready && mode==="video"){
               const refresh=n=>n.id===nodeId && n.type===CanvasNodeType.Video &&
                 n.metadata?.status==="error" && /素材库未匹配|参考素材传输未完成/.test(n.metadata?.errorDetails||"") &&
                 !n.metadata?.mingyanMovie && !n.metadata?.webVideoTask &&
                 !n.metadata?.storageKey && !n.metadata?.content
                   ? {...n,metadata:{...n.metadata,status:"idle",errorDetails:undefined}}:n;
               ${studio?"setGenerationNodes":"setNodes"}(prev=>prev.map(refresh));
             }
           } catch(error) {
             myAction.notify(error?.message || "无法核对当前素材，未提交视频");
             myAction.unlock();
           }
           return;
         }
         const generationConfig = {...buildGenerationConfig(effectiveConfig, sourceNode, mode)};
         if(myAction)Object.assign(generationConfig,{myAction,model:myAction.model.model,count:"1",videoSeconds:String(myAction.seconds),size:myAction.ratio,vquality:"720p",videoMode:"reference"});
         if (!myAction&&!isAiConfigReady(generationConfig,generationConfig.model)) {`);
      patch("const image = refs.length", "const image = myAction ? await sharedResult(myAction,context.prompt,refs,controller.signal) : refs.length");
      patch("const image = referenceImages.length","const image = myAction ? await sharedResult(myAction,effectivePrompt,referenceImages,controller.signal) : referenceImages.length");
      patch("const textCount = getGenerationCount(String(sourceNode", "const textCount = myAction?1:getGenerationCount(String(sourceNode");
      patch("const answer = await requestImageQuestion(\n                                generationConfig,",
            "const answer = myAction ? await sharedResult(myAction,effectivePrompt,generationContext.referenceImages,controller.signal) : await requestImageQuestion(\n                                generationConfig,");
      if(studio){
        patch('const webVideoSubmissionId = mode === "video" && !models.tasks ?', 'const webVideoSubmissionId = !myAction && mode === "video" && !models.tasks ?');
        patch("webVideoSubmissionId, webVideoTask: undefined, model: generationConfig.model",
              "mingyanMovie: (myAction.job=videoBinding(projectId,target,crypto.randomUUID())), webVideoSubmissionId, webVideoTask: undefined, model: generationConfig.model");
        patch("begin(metadata);\n                    await completeVideoNodeTask",
              "begin(metadata);\n                    await session.flush(); controller.signal.throwIfAborted();\n                    await completeVideoNodeTask");
        patch("...videoMetadata(video), webVideoSubmissionId:", "...videoMetadata(video), mingyanMovie:undefined, errorDetails:undefined, webVideoSubmissionId:");
        patch("node.metadata?.webVideoSubmissionId === submissionId && !node.metadata?.webVideoTask ?",
              "node.metadata?.webVideoSubmissionId === submissionId && !node.metadata?.webVideoTask && (!config.myAction || ownsVideo(node,config.myAction.job)) ?");
        patch('const errorDetails = generationErrorMessage(error);\n                setGenerationNodes((prev) => prev.map((node) => node.id === rootId',
              'const errorDetails = mode==="video" && myAction ? (myAction.problem||"视频未写入，请核对任务状态，避免重复提交。") : generationErrorMessage(error);\n                setGenerationNodes((prev) => prev.map((node) => node.id === rootId');
        patch('throw error;\n            } finally {\n                if (rootId !== nodeId)',
              'if(myAction && mode==="video"){myAction.notify(errorDetails);return;} throw error;\n            } finally {\n                if (rootId !== nodeId)');
        patch("node.id === rootId ? { ...node, metadata: { ...node.metadata, status: NODE_STATUS_ERROR, errorDetails } } : node",
              "node.id === rootId ? { ...node, metadata: { ...node.metadata, mingyanMovie:undefined, status: NODE_STATUS_ERROR, errorDetails } } : node");
        const mount="const applyImageResult = useCallback<ApplyCanvasImageResult>";
        patch(mount,`useEffect(()=>resumeMovies(projectId,session.getSnapshot().nodes,
          async(job,result,signal)=>{
            if(!ownsVideo(session.getSnapshot().nodes.find(n=>n.id===job.nodeId),job))return;
            await session.commitMediaResult({input:result.blob},signal,video=>
              applyResult(job.nodeId,"video",signal,nodes=>nodes.map(n=>ownsVideo(n,job)?applyGeneratedVideo(n,video):n)));
            await session.flush();
          },
          (job,errorDetails)=>setGenerationNodes(nodes=>nodes.map(n=>ownsVideo(n,job)?
             {...n,metadata:{...n.metadata,mingyanMovie:undefined,status:NODE_STATUS_ERROR,errorDetails}}:n)))
          ,[session,projectId]);
        `+mount);
        patch("const originalFingerprint = submissionId ?", "const originalFingerprint = submissionId && !config.myAction ?");
        patch("const videoTask = await createVideoGenerationTask(config, prompt, images,",
              "const videoTask = config.myAction ? {result:await sharedResult(config.myAction,prompt,images,signal,videos,audios)} : await createVideoGenerationTask(config, prompt, images,");
      }else{
        patch("pendingChildIds = [videoId];", "videoNode.metadata.mingyanMovie=myAction.job=videoBinding(projectId,videoNode,crypto.randomUUID()); pendingChildIds = [videoId];");
        patch("...videoMetadata(video), ...extra", "...videoMetadata(video), mingyanMovie:undefined, errorDetails:undefined, ...extra");
        patch("...(isVideoTaskFailed(error) && node.type === CanvasNodeType.Video ?", "mingyanMovie:undefined, ...(isVideoTaskFailed(error) && node.type === CanvasNodeType.Video ?");
        patch("item.id === nodeId ? applyGeneratedVideo(item, video,", "item.id === nodeId && (!config.myAction||ownsVideo(item,config.myAction.job)) ? applyGeneratedVideo(item, video,");
        const mount="const completeVideoNodeTask = useCallback(";
        patch(mount,`useEffect(()=>{
          if(!projectLoaded)return;
          return resumeMovies(projectId,nodesRef.current,
            async(job,result,signal)=>{
              if(!ownsVideo(nodesRef.current.find(n=>n.id===job.nodeId),job))return;
              const video=await storeGeneratedVideo(result);
              signal.throwIfAborted();
              setNodes(prev=>prev.map(n=>ownsVideo(n,job)?applyGeneratedVideo(n,video):n));
            },
            (job,errorDetails)=>setNodes(prev=>prev.map(n=>ownsVideo(n,job)?
              {...n,metadata:{...n.metadata,mingyanMovie:undefined,status:NODE_STATUS_ERROR,errorDetails}}:n)));
        },[projectId,projectLoaded]);
        `+mount);
        patch("const task = await createVideoGenerationTask(config, prompt, images,",
              'const task = config.myAction ? {provider:"plugin",result:await sharedResult(config.myAction,prompt,images,signal,videos,audios)} : await createVideoGenerationTask(config, prompt, images,');
        patch("storeGeneratedVideo(await waitForVideoGenerationTask(config, task,", "storeGeneratedVideo(task.result || await waitForVideoGenerationTask(config, task,");
      }
      return 'import {takeAction,sharedResult,resumeMovies,ownsVideo,videoBinding} from "virtual:mingyan-shared";\n'+code;
    },
    buildEnd(error){
      if(!error&&archives.size!==(studio?3:5))throw Error("Missing archive hooks for "+edition+" "+[...archives]);
      if(!error&&seen.size!==(studio?5:7))throw new Error("Canvas generation hooks missing for "+edition)}
  }
}
