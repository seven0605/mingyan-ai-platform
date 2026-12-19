import {useEffect,useMemo,useRef,useState} from "react";
import {ArrowUpRight, Download, Search, X} from "lucide-react";
import {assetUsage,kindName,usageRows,usageText,type AssetUsage,type UsageScope} from "../lib/assetUsage";
import type {ImageIds,VideoGroup,VideoInspectionResult} from "../lib/videoInspection";
import {Modal} from "./Modal";
import "./videoAssetMap.css";

type Props={
  report:VideoInspectionResult;
  projectId:string;
  choices:ImageIds;
  initial:string;
  activeItem?:string;
  edit?:(group:VideoGroup,assetId:string)=>void;
  dismiss:()=>void;
  locate:(group:VideoGroup,assetId:string)=>void;
};
const scopes:Record<UsageScope,string>={
  all:"全部镜头",selected:"已选镜头",pending:"资产待处理",changes:"同场换图",
};
function download(assets:AssetUsage[],scope:UsageScope){
  const href=URL.createObjectURL(new Blob(["\ufeff",usageText(assets,scope)],{type:"text/plain;charset=utf-8"}));
  const link=document.createElement("a");
  link.download="镜头参考图核对单-"+scopes[scope]+".txt";
  link.href=href;
  link.click();
  window.setTimeout(()=>URL.revokeObjectURL(href),30000);
}

type Row=AssetUsage["rows"][number];
function versions(rows:Row[]){
  const cards=new Map<string,Row[]>();
  for(const row of rows){
    const key=JSON.stringify([row.image?.id,row.image?.identityMasterId,row.label,row.messages]);
    const card=cards.get(key)??[];
    card.push(row);
    cards.set(key,card);
  }
  return [...cards.values()].sort((a,b)=>b[0].messages.length-a[0].messages.length);
}

function Thumbnail({projectId,assetId,id,master=false}:{projectId:string;assetId:string;id:string;master?:boolean}){
  const [failed,setFailed]=useState(false);
  const desc=master?"身份母版":"参考图";
  if(failed||![projectId,assetId,id].every(v=>/^[a-zA-Z0-9_-]+$/.test(v)))return <small>{desc}无法预览</small>;
  const src="/api/projects/"+projectId+"/assets/"+assetId+(master?"/identity-masters/":"/images/")+id;
  return <img alt={desc} loading="lazy" onError={()=>setFailed(true)} src={src}/>;
}

function CompareImages({rows,asset,projectId,close,go}:{
  rows:Row[];asset:AssetUsage;projectId:string;close:()=>void;go:(group:VideoGroup)=>void;
}){
  const [master,setMaster]=useState(false);
  const comparing=rows.length===2;
  const label=comparing?"同场参考图对比":"查看大图";
  return <Modal className="va-compare" aria-label={label} onDismiss={close} initialFocus=".va-close" dismissOutside="backdrop">
    <div className="va-head">
      <h2>{asset.title} · {label}</h2>
      <button type="button" className="va-close" onClick={close} aria-label="关闭大图"><X size={18}/></button>
    </div>
    {rows.some(r=>r.image?.identityMasterId)&&<div className="va-mode">
      <button type="button" aria-pressed={!master} onClick={()=>setMaster(false)}>参考图</button>
      <button type="button" aria-pressed={master} onClick={()=>setMaster(true)}>身份母版</button>
    </div>}
    <div className={"va-large"+(comparing?" va-two":"")}>
      {rows.map(({group,image,label})=>{
        const {item}=group;
        const id=master?image?.identityMasterId:image?.id;
        return <figure key={item.id}>
          <figcaption>
            <strong>{label}</strong>
            {comparing&&<button type="button" onClick={()=>go(group)}>
              定位第 {item.episodeNumber} 集第 {item.groupIndex} 组{!group.selected&&"（未选）"}
            </button>}
          </figcaption>
          {id?<Thumbnail key={id} projectId={projectId} assetId={asset.assetId} id={id} master={master}/>:
            <p>该版本未绑定身份母版</p>}
        </figure>;
      })}
    </div>
  </Modal>;
}

function AssetButton({asset,scope,active,select}:{
  asset:AssetUsage;scope:UsageScope;active:boolean;select:()=>void;
}){
  const rows=usageRows(asset,scope);
  const pending=rows.filter(row=>row.messages.length).length;
  const changes=rows.filter(row=>row.changed).length;
  return <button type="button" aria-pressed={active} onClick={select} title={asset.assetId}>
    <strong>{asset.title}</strong>
    <small>{kindName[asset.kind]} · {rows.length} 组</small>
    {pending>0&&<span className="va-warn">待处理 {pending} 组</span>}
    {changes>0&&<span>同场换图 {changes} 次</span>}
  </button>;
}

export function VideoAssetMap({report,choices,projectId,initial,activeItem,edit,dismiss,locate}:Props){
  const assets=useMemo(()=>assetUsage(report,choices),[report,choices]);
  const [query,setQuery]=useState("");
  const [kind,setKind]=useState("");
  const [scope,setScope]=useState<UsageScope>("all");
  const [selected,setSelected]=useState(initial);
  const [zoom,setZoom]=useState<Row[]>([]);
  const index=useRef<HTMLDivElement>(null);
  const needle=query.normalize("NFKC").toLowerCase().trim();
  const allowed=assets.filter(a=>(!kind||a.kind===kind)&&
    (!needle||a.title.normalize("NFKC").toLowerCase().includes(needle)||a.assetId.toLowerCase().includes(needle)));
  const visible=allowed.filter(asset=>usageRows(asset,scope).length);
  const active=visible.find(a=>a.assetId===selected)??visible[0];
  const shown=active?usageRows(active,scope):[];
  const cards=versions(shown);
  useEffect(()=>{
    index.current?.querySelector("[aria-pressed=true]")?.scrollIntoView({block:"nearest",inline:"nearest"});
  },[active,scope,kind,query]);
  function go(group:VideoGroup){
    dismiss();
    locate(group,active.assetId);
  }
  return <><Modal className="va-map" aria-label="按资产查镜头" onDismiss={dismiss} initialFocus=".va-close" dismissOutside="backdrop">
    <div className="va-head">
      <h2>按资产查镜头</h2>
      <button type="button" disabled={!visible.length} onClick={()=>download(visible,scope)}>
        <Download size={15}/>导出筛选结果
      </button>
      <button type="button" className="va-close" onClick={dismiss} aria-label="关闭资产核对"><X size={18}/></button>
    </div>
    <div className="va-filters">
      <label><Search size={16}/>
        <input aria-label="查找资产" type="search" autoComplete="off" value={query}
          placeholder="名称或资产编号" onChange={e=>setQuery(e.target.value)}/>
      </label>
      <select aria-label="资产类型" value={kind} onChange={e=>setKind(e.target.value)}>
        <option value="">全部类型</option>
        {Object.entries(kindName).map(([k,v])=><option key={k} value={k}>{v}</option>)}
      </select>
      <select aria-label="镜头筛选" value={scope} onChange={e=>setScope(e.target.value as UsageScope)}>
        {Object.entries(scopes).map(([k,v])=><option key={k} value={k}>{v}</option>)}
      </select>
    </div>
    <div className="va-hint">{visible.length} / {assets.length} 项资产 · {scope==="changes"?
      "与同场上次出镜比较，换图仅作接戏提醒。":"按当前选择核对。点击组号定位，保留镜头和参考图选择。"}</div>
    {!active?<div className="va-none" role="status">
      <p>{scope==="changes"?"没有可识别的同场换图。":"没有符合条件的资产。"}</p>
      <button type="button" onClick={()=>{setQuery("");setKind("");setScope("all")}}>清空筛选</button>
    </div>:<div className="va-grid">
      <div className="va-index" ref={index} role="group" aria-label="镜头使用的资产">
        {visible.map(asset=><AssetButton key={asset.assetId} asset={asset} scope={scope} active={asset===active}
          select={()=>setSelected(asset.assetId)}/>)}
      </div>
      <div className="va-content" key={JSON.stringify([active.assetId,scope])}>
        <div className="va-title">
          <h3>{active.title}</h3>
          <span>{kindName[active.kind]} · {shown.length} 组 · 已选 {shown.filter(r=>r.group.selected).length} 组</span>
        </div>
        {cards.map((rows,i)=>{
          const {messages,label,tips,image}=rows[0];
          const changes=rows.filter(row=>row.changed);
          const origin=(rows.find(row=>row.group.item.id===activeItem)??rows.find(row=>row.group.selected)??rows[0]).group;
          return <section key={i} className={"va-version"+(messages.length?" va-attention":"")}>
            <div className="va-info">
              {image&&<button type="button" className="va-pair" onClick={()=>setZoom([rows[0]])} aria-label={"放大"+label}>
                <Thumbnail key={image.id} projectId={projectId} assetId={active.assetId} id={image.id}/>
                {image.identityMasterId&&<Thumbnail key={"m"+image.identityMasterId} projectId={projectId}
                  assetId={active.assetId} id={image.identityMasterId} master/>}
              </button>}
              <div>
                <strong>{label} · {rows.length} 组</strong>
                {image?.identityMasterId&&<small>右图为身份母版</small>}
                {messages.map(message=><p className="va-warn" key={message}>{message}</p>)}
                {tips.map(tip=><p key={tip}>{tip}</p>)}
                {edit&&<button type="button" className="av-related" onClick={()=>edit(origin,active.assetId)}>
                  编辑第 {origin.item.episodeNumber} 集第 {origin.item.groupIndex} 组关联资产
                </button>}
              </div>
            </div>
            {changes.map(row=>{
              const {item}=row.group;
              const before=active.rows.find(r=>r.group.item.id===row.previousGroupId);
              return <p key={item.id} className="va-change">
                第 {item.episodeNumber} 集第 {item.groupIndex} 组换图 · {row.changed}
                {before&&<button type="button" onClick={()=>setZoom([before,row])}>对比两组</button>}
              </p>;
            })}
            <div className="va-shots">
              {rows.map(({group,changed})=><button type="button" key={group.item.id} data-changed={!!changed}
                onClick={()=>go(group)}>
                第 {group.item.episodeNumber} 集 · {group.item.groupIndex} 组{group.selected?"":"（未选）"}<ArrowUpRight size={12}/>
              </button>)}
            </div>
          </section>;
        })}
      </div>
    </div>}
  </Modal>
  {active&&zoom.length>0&&<CompareImages rows={zoom} asset={active} projectId={projectId} close={()=>setZoom([])} go={go}/>}
  </>;
}
