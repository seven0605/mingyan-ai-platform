// Extend the legacy composition node without loading a catalog for every node.
// Explicit review opens the same managed controls used by ordinary media nodes.
export function managedClassic(code,id,seen){
  function replace(start,end,value){
    const a=code.indexOf(start),b=code.indexOf(end,a+start.length);
    if(a<0||b<0)throw Error("Missing classic control hook: "+start);
    code=code.slice(0,a)+value+code.slice(b);
  }
  if(id.endsWith("/components/canvas/canvas-config-node-panel.tsx")){
    seen.add("composer");
    replace('<div className="mb-2 grid min-w-0 cursor-default','\n        </div>\n    );',`
      <div className="flex flex-wrap items-center gap-2" onMouseDown={e=>e.stopPropagation()} onPointerDown={e=>e.stopPropagation()}>
        {(mode==="image"||mode==="video") && <CanvasCameraControlPopover value={node.metadata?.cameraControl} onChange={cameraControl=>onConfigChange(node.id,{cameraControl})}/>}
        {mode==="audio" ? <small>配音请使用导演模式的音频制作。</small> :
          <Button onClick={()=>setReview(true)}>核对生成选项</Button>}
        {isRunning && <Button onClick={()=>onStop(node.id)}>停止等待</Button>}
        <Modal title="明琰生成" open={review} footer={null} destroyOnHidden onCancel={()=>setReview(false)}>
          <p>{inputSummary.textCount} 条文本 · {inputSummary.imageCount} 张图片 · {inputSummary.audioCount} 条音频</p>
          <div style={{marginBlock:12,whiteSpace:"pre-wrap",maxHeight:"25vh",overflow:"auto"}}>
            {requestText || (inputSummary.textCount ? "将使用连线中的文本" : "请先编辑提示词或连接文本节点")}
          </div>
          {inputSummary.videoCount>0 ? <p>请先断开视频参考，再提交生成。</p> :
            <SharedModels key={node.id+mode} node={node} mode={mode} prompt={requestText}
              linkedText={inputSummary.textCount>0} config={config} open={review} isRunning={isRunning}
              submit={ticket=>onGenerate(node.id,ticket)}/>}
        </Modal>
      </div>`);
    code=code.replace("onGenerate: (nodeId: string)", "onGenerate: (nodeId: string, ticket:string)")
      .replace("const chipStyle =",`const [review,setReview]=useState(false);
        const requestText=node.metadata?.composerContent ?? node.metadata?.prompt ?? "";
        const chipStyle =`);
    return 'import {useState} from "react"; import {Modal} from "antd"; import {SharedModels} from "virtual:mingyan-shared";\n'+code;
  }
  if(id.endsWith("/components/canvas/canvas-director-workbench.tsx")){
    return code.replace('{t("canvas.director.aiPlan")}','手动分镜');
  }
  if(id.endsWith("/components/canvas/canvas-director-console.tsx")){
    seen.add("manualPlanning");
    replace('<label className="mb-4 block">\n                        <span className="mb-1.5 block text-xs font-medium">{t("canvas.director.planningModel")}', '<div className="mb-4 rounded-lg','');
    replace('<Button type="primary" block size="large" disabled={planning}', '</aside>',
      '<Button type="primary" block size="large" onClick={()=>void handlePlan()}>新建分镜草稿</Button>');
    replace('<Button type="primary" icon={<Sparkles', '</div>', '');
    return code.replace("useState(config.textModel)",'useState("local")')
      .replace('{t("canvas.director.briefDescription")}','在本机创建可编辑镜头，不会调用生成服务。')
      .replace('{t("canvas.director.emptyDescription")}','输入创作目标，选择镜头数量，点击「新建分镜草稿」。')
      .replace('{t("canvas.director.emptyTitle")}','手动编排镜头')
      .replace('{t("canvas.director.writeHint")}','写入后，在画布节点中逐项核对生成选项。')
      .replace('{modelOptionLabel(config, scene.planningModel)}','本地分镜')
      .replace('{t("canvas.director.title")}','画布分镜');
  }
  if(id.endsWith("/pages/canvas/project.tsx")){
    seen.add("managedProject");
    replace("onGenerate={(nodeId) => {\n                    const target", "            />",`onGenerate={(nodeId,ticket) => {
      const target=nodesRef.current.find(item=>item.id===nodeId);
      if(target && ticket)void handleGenerateNode(nodeId,target.metadata?.generationMode||"image",ticket);
    }}
`);
    replace("const planDirectorScene = useCallback(", "const materializeDirectorPlan = ",`const planDirectorScene = useCallback(async (request: DirectorConsoleRequest)=>{
      const lines=request.objective.trim().split(/\\r?\\n+/).map(s=>s.trim()).filter(Boolean);
      const shots=Array.from({length:Math.max(1,Math.min(24,request.shotCount))},(_,index)=>({
        action:lines[index]||"", prompt:lines[index]||""
      }));
      return parseDirectorScene(JSON.stringify({title:lines[0]?.slice(0,32)||"手动分镜",summary:request.objective,shots}),request,"local");
    },[]);

    `);
    return code;
  }
  return code;
}
