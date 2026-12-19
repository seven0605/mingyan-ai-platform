import {useState} from "react";
import type {VideoPlanAssetReference, VideoProductionPlanItem} from "../types";
import type {ImageIds,VideoInspectionResult} from "../lib/videoInspection";
import {Modal} from "./Modal";

interface Props {
  source:VideoProductionPlanItem;
  reference:VideoPlanAssetReference;
  image:VideoPlanAssetReference["availableImages"][number];
  report:VideoInspectionResult;
  choices:ImageIds;
  apply:(ids:string[])=>void;
}

export function VideoReferenceCopy({source,reference,image,report,choices,apply}:Props) {
  const [marked,setMarked] = useState<Set<string>|null>(null);
  if (!report.groups.get(source.id)?.selected) return null;
  // An explicit reset, an inherited state and a saved shot choice must all
  // survive. Share only a matching version with empty, required state slots.
  const targets = report.selectedPending.filter(({item})=>{
    if (!item.ready || item.episodeNumber!==source.episodeNumber || item.id===source.id ||
      Object.hasOwn(choices[item.id]??{},reference.assetId)) return false;
    const ref = item.assetReferences.find(r=>r.assetId===reference.assetId);
    return ref?.requiresStateSelection && ref.availableImages.some(option=>
      option.id===image.id && option.identityMasterId===image.identityMasterId);
  });
  if (!targets.length) return null;
  const sameScene = targets.filter(({item})=>item.sceneIndex===source.sceneIndex).map(({item})=>item.id);
  const picked = targets.filter(({item})=>marked?.has(item.id)).map(({item})=>item.id);
  return <>
    <button className="vi-copy" type="button" onClick={()=>setMarked(new Set(sameScene))}>
      复用到本集待选组…
    </button>
    {marked && <Modal className="vi-copy-dialog" aria-label="复用本集状态图" initialFocus=".vi-cancel"
      dismissOutside="backdrop" onDismiss={()=>setMarked(null)}>
      <h2>复用本集状态图</h2>
      <div className="vi-source">
        <img src={image.url} alt={reference.name+"来源版本"}/>
        <div><strong>{reference.name} · {image.label}</strong>
          <p>来源为第 {source.episodeNumber} 集第 {source.sceneIndex} 场第 {source.groupIndex} 组</p>
        </div>
      </div>
      <p>仅列出本集已勾选、还没指定该资产状态的镜头。默认勾选同场镜头，跨场请逐组核对。已有选择、手动清空和其他集保持原样。</p>
      <div className="vi-targets">
        {targets.map(({item})=><label key={item.id}>
          <input type="checkbox" checked={marked.has(item.id)}
            onChange={e=>{
              const next=new Set(marked);
              if (e.target.checked) next.add(item.id);
              else next.delete(item.id);
              setMarked(next);
            }}/>
          <span>第 {item.sceneIndex} 场 · 第 {item.groupIndex} 组
            {item.sceneIndex!==source.sceneIndex && <b> 跨场</b>}
            <small>{item.purpose}</small>
          </span>
        </label>)}
      </div>
      <p>应用后可撤销。只修改当前页面，不保存、不生成视频。</p>
      <div className="vi-copy-actions">
        <button className="button secondary vi-cancel" type="button" onClick={()=>setMarked(null)}>取消</button>
        <button className="button primary" type="button" disabled={!picked.length}
          onClick={()=>{setMarked(null);apply(picked)}}>应用到 {picked.length} 组</button>
      </div>
    </Modal>}
  </>;
}
