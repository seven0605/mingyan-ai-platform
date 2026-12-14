import {readFileSync} from "node:fs";
import {resolve} from "node:path";

export function sharedPlugin(edition){
  const studio=edition==="studio", seen=new Set();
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
      const panel=id.endsWith("/components/canvas/canvas-node-prompt-panel.tsx");
      const generation=id.endsWith(studio?"/pages/canvas/hooks/use-node-generation.ts":"/pages/canvas/project.tsx");
      if(!panel&&!generation)return;
      function patch(old,next){
        if(!code.includes(old))throw new Error("Canvas hook missing: "+old);
        code=code.replace(old,next);
      }
      if(panel){
        seen.add("panel");
        patch("const submit = () => {",`const [myPanel,setMyPanel] = useState("");
        const myOpen=myPanel===node.id+":"+mode;
        const submit = (ticket?:string) => {
          if (myOpen && typeof ticket!=="string")return;`);
        patch('onSubmit={submit}', 'onSubmit={myOpen?()=>{}:submit}');
        patch('<div className="mt-2 flex min-w-0 items-', '<div style={{display:myOpen&&!isRunning?"none":undefined}} className="mt-2 flex min-w-0 items-');
        patch(studio?"const text = prompt;":"const text = prompt.trim();",
              "const text = typeof ticket==='string'?ticket:prompt"+(studio?"":".trim()")+";");
        patch("<CanvasNodeReferenceBar ", '<SharedModels key={node.id+mode} node={node} mode={mode} prompt={prompt} config={config} open={myOpen} setOpen={value=>setMyPanel(value?node.id+":"+mode:"")} submit={submit} isRunning={isRunning}/><CanvasNodeReferenceBar ');
        return 'import {SharedModels} from "virtual:mingyan-shared";\n'+code;
      }
      seen.add("generation");
      patch("const generationConfig = buildGenerationConfig(effectiveConfig, sourceNode, mode);\n            if (!isAiConfigReady(generationConfig, generationConfig.model)) {",
        `const myAction = takeAction(nodeId,mode,prompt);
         if(myAction)prompt=myAction.prompt;
         const generationConfig = {...buildGenerationConfig(effectiveConfig, sourceNode, mode)};
         if(myAction)Object.assign(generationConfig,{myAction,model:myAction.model.model,count:"1",videoSeconds:String(myAction.seconds),size:myAction.ratio,vquality:"720p",videoMode:"reference"});
         if (!myAction&&!isAiConfigReady(generationConfig,generationConfig.model)) {`);
      patch("const image = referenceImages.length","const image = myAction ? await sharedResult(myAction,effectivePrompt,referenceImages,controller.signal) : referenceImages.length");
      patch("const textCount = getGenerationCount(String(sourceNode", "const textCount = myAction?1:getGenerationCount(String(sourceNode");
      patch("const answer = await requestImageQuestion(\n                                generationConfig,",
            "const answer = myAction ? await sharedResult(myAction,effectivePrompt,generationContext.referenceImages,controller.signal) : await requestImageQuestion(\n                                generationConfig,");
      if(studio){
        patch("const originalFingerprint = submissionId ?", "const originalFingerprint = submissionId && !config.myAction ?");
        patch("const videoTask = await createVideoGenerationTask(config, prompt, images,",
              "const videoTask = config.myAction ? {result:await sharedResult(config.myAction,prompt,images,signal,videos,audios)} : await createVideoGenerationTask(config, prompt, images,");
      }else{
        patch("const task = await createVideoGenerationTask(config, prompt, images,",
              'const task = config.myAction ? {provider:"plugin",result:await sharedResult(config.myAction,prompt,images,signal,videos,audios)} : await createVideoGenerationTask(config, prompt, images,');
        patch("storeGeneratedVideo(await waitForVideoGenerationTask(config, task,", "storeGeneratedVideo(task.result || await waitForVideoGenerationTask(config, task,");
      }
      return 'import {takeAction,sharedResult} from "virtual:mingyan-shared";\n'+code;
    },
    buildEnd(error){if(!error&&seen.size!==2)throw new Error("Canvas generation hooks missing for "+edition)}
  }
}
