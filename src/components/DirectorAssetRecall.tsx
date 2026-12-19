import {useState} from "react";
import type {AssetItem} from "../types";
import type {DirectorHold} from "../lib/directorReturn";
import type {ImageCheck} from "./directorData";
import {Modal} from "./Modal";
import {imageAdvice} from "./DirectorAssets";

type Props={
  hold:DirectorHold;
  items:AssetItem[];
  checks:Map<string,ImageCheck>;
  open:(item:AssetItem)=>void;
  preview:(url:string)=>string;
};

// The previously used group image can be different from both the newly
// chosen image and the project's primary. Never resolve a photo by name.
export function DirectorAssetRecall({hold,items,checks,open,preview}:Props){
  const {target,choice}=hold;
  const matches=items.filter(item=>item.id===target.assetId);
  const asset=matches[0];
  const check=checks.get(target.assetId);
  const [zoom,setZoom]=useState<string>();
  if(matches.length!==1||asset.name!==target.name||asset.kind!==target.kind){
    return <p className="dr-recall" role="alert">原镜头的关联资产已发生变化，请核对资产清单。暂存选图将在返回视频页时重新验证。</p>;
  }
  const primary=asset.primaryReferenceImageId||asset.referenceImages[0]?.id;
  const roles=new Map<string,string[]>();
  function add(id:string|undefined,label:string){
    if(id)roles.set(id,[...(roles.get(id)??[]),label]);
  }
  add(target.imageId,"本组原选");
  add(choice?.imageId,"本次待选");
  add(primary,"当前主图");
  const advice=check?imageAdvice(asset,check):"正在核对图片文件…";
  function url(id:string,master=false){
    if(![target.projectId,asset.id,id].every(v=>/^[a-zA-Z0-9_-]+$/.test(v)))return "";
    return preview("/api/projects/"+target.projectId+"/assets/"+asset.id+(master?"/identity-masters/":"/images/")+id);
  }
  const photos=Array.from(roles,([id,titles])=>{
    const index=asset.referenceImages.findIndex(img=>img.id===id);
    const image=asset.referenceImages[index];
    const missing=!image||check?.missingHistory?.includes(id)||(id===primary&&check?.primary==="missing");
    return {title:titles.join(" · "),label:image?"V"+(index+1)+" · "+(image.stateLabel||"资产卡"):"版本已失效",
      src:!check||missing?"":url(id)};
  });
  if(check?.masterId)photos.push({title:"主图绑定的身份母版",label:"身份母版",
    src:check.master==="missing"?"":url(check.masterId,true)});
  const large=photos.find(photo=>photo.src&&photo.src===zoom);
  return <section className="dr-recall" aria-label="原镜头关联资产">
    <div>
      <strong>第 {target.episodeNumber} 集第 {target.groupIndex} 组 · {asset.name}</strong>
      <p>{advice||"点图片可放大核对。确认资产不会改写原镜头的手动选图。"}</p>
      {!target.imageId&&<p>原镜头尚未选图。</p>}
      <button type="button" className="button secondary compact" onClick={()=>open(asset)}>定位到这张资产卡</button>
    </div>
    {photos.map(photo=><button type="button" key={photo.title} className="dr-recall-photo"
      disabled={!photo.src} onClick={()=>setZoom(photo.src)}>
      {photo.src?<img src={photo.src} alt=""/>:<span>{check?"无法预览":"核对中"}</span>}
      <strong>{photo.title}</strong>
      {photo.title!=="主图绑定的身份母版"&&<small>{photo.label}</small>}
    </button>)}
    {large&&<Modal className="dr-recall-zoom" aria-label="核对关联图" onDismiss={()=>setZoom(undefined)}>
      <header><strong>{asset.name} · {large.title}</strong>
        <button type="button" className="button secondary compact" onClick={()=>setZoom(undefined)}>关闭大图</button></header>
      <img src={large.src} alt={large.label}/>
    </Modal>}
  </section>;
}
