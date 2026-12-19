import {useState} from "react";
import {Archive, Download, FileText, Search, X} from "lucide-react";
import type {Screenplay,Storyboard} from "../types";
import type {Run} from "../lib/directorCheckpoint";
import {episodeMatch} from "../lib/boardEpisodes";
import {makePromptExport,promptCatalog,selectionSummary,sourceName,type ExportSource,type PromptCatalog} from "../lib/promptExport";
import {Modal} from "./Modal";
import "./promptExport.css";

type Props={projectId:string;script:Screenplay;boards:Storyboard[];run:Run|null;disabled:boolean};

export function PromptExport({projectId,script,boards,run,disabled}:Props){
  const [catalog,present]=useState<PromptCatalog>();
  return <>
    <button type="button" className="button secondary compact" disabled={disabled}
      onClick={()=>present(promptCatalog(projectId,script,boards,run))}>
      <Download size={14}/>批量导出提示词
    </button>
    {catalog&&<ExportDialog catalog={catalog} close={()=>present(undefined)}/>}
  </>;
}

function ExportDialog({catalog,close}:{catalog:PromptCatalog;close:()=>void}){
  const [source,switchTo]=useState<ExportSource>(catalog.saved.rows.length?"saved":"candidate");
  const [selection,setSelection]=useState(()=>({
    saved:catalog.saved.rows.map(r=>r.number),candidate:catalog.candidate.rows.map(r=>r.number)
  }));
  const [query,search]=useState("");
  const [message,report]=useState("");
  const [error,warn]=useState("");
  const section=catalog[source];
  const {rows}=section;
  const matching=rows.filter(episodeMatch(query));
  const chosen=new Set(selection[source]);
  const selected=rows.filter(r=>chosen.has(r.number));
  const outside=selected.length-matching.filter(r=>chosen.has(r.number)).length;
  const {groups,range,missing,edited}=selectionSummary(selected);
  const complete=rows.filter(r=>r.groups.length===r.expected);
  function reset(){report("");warn("")}
  function replace(numbers:number[]){
    setSelection({...selection,[source]:numbers});
    reset();
  }
  function download(zip:boolean){
    reset();
    try{
      const {name,blob}=makePromptExport(catalog,source,selection[source],zip);
      const url=URL.createObjectURL(blob);
      try{
        const a=document.createElement("a");
        a.href=url;
        a.download=name;
        a.click();
        report("已交给浏览器下载 · "+name);
      }finally{window.setTimeout(()=>URL.revokeObjectURL(url),30000)}
    }catch(e){warn(e instanceof Error?e.message:"无法导出，请缩小范围后重试。")}
  }
  return <Modal className="px-dialog" aria-labelledby="px-title" onDismiss={close} dismissOutside="backdrop">
    <div className="px-top"><h2 id="px-title"><Download size={17}/>批量导出提示词</h2>
      <span>#{catalog.project}</span>
      <button className="button secondary compact" aria-label="关闭导出" onClick={close}><X size={16}/></button>
    </div>
    <div role="group" aria-label="导出来源" className="px-source">
      {(["saved","candidate"] as const).map(key=>
        <button key={key} type="button" aria-pressed={source===key} disabled={!catalog[key].rows.length}
          onClick={()=>{switchTo(key);search("");reset()}}>
          {sourceName[key]} · {catalog[key].rows.length} 集
        </button>)}
    </div>
    <p>{source==="saved"?"仅含当前剧本已保存的分镜，排除旧草稿和候选。":"仅含已生成的当前拍法，不含其他版本和已采用集。"}
      {section.unavailable>0&&(source==="saved"?"另有 "+section.unavailable+" 集未纳入。":
        "另有 "+section.unavailable+" 集暂无可导出内容"+(section.waiting?"，待生成 "+section.waiting+" 组":"")+"。")}
      导出使用本页数据，不改变生成范围，不消耗额度。</p>
    <div className="px-actions">
      <label><Search size={15}/><input type="search" aria-label="搜索要导出的剧集" placeholder="集号、范围或标题"
        value={query} onChange={e=>search(e.target.value)}/></label>
      <button onClick={()=>replace(rows.map(r=>r.number))}>全选</button>
      {complete.length!==rows.length&&<button disabled={!complete.length} onClick={()=>replace(complete.map(r=>r.number))}>仅完整集</button>}
      {query.trim()&&<button disabled={!matching.length} onClick={()=>replace(matching.map(r=>r.number))}>仅选匹配的 {matching.length} 集</button>}
      <button onClick={()=>replace([])}>清空勾选</button>
    </div>
    <div className="px-list" role="group" aria-label="导出选集" key={source}>
      {matching.map(row=><label key={row.number}>
        <input type="checkbox" checked={chosen.has(row.number)} aria-label={"导出第 "+row.number+" 集"}
          onChange={e=>replace(e.target.checked?[...chosen,row.number]:selection[source].filter(n=>n!==row.number))}/>
        <strong>第 {row.number} 集</strong>
        <span title={row.title}>{row.title}</span>
        <small>{row.focus?"第 "+row.focus+" 组重拍":row.edited?"含手改":""}</small>
        <b className={row.groups.length<row.expected?"px-partial":""}>
          {row.groups.length===row.expected?row.expected:row.groups.length+"/"+row.expected} 组
        </b>
      </label>)}
      {!matching.length&&<p>{query.trim()?"没有匹配的集数。搜索不会更改勾选。":"暂无可导出内容。"}</p>}
    </div>
    <div className="px-summary" role="status">
      <strong>{sourceName[source]} · 已选 {selected.length} 集 · {groups} 组{edited?" · "+edited+" 集含手改":""}</strong>
      {outside>0&&<b>筛选外仍选中 {outside} 集</b>}
      {missing>0&&<b>所选集缺 {missing} 组，仅导出已保存部分</b>}
      {!!selected.length&&<p>{range}</p>}
    </div>
    <div className="px-downloads">
      <button className="button secondary" disabled={!groups} onClick={()=>download(false)}>
        <FileText size={18}/><span>合并为 TXT<small>按集排列，含组号、时码和导演</small></span>
      </button>
      <button className="button primary" disabled={!groups} onClick={()=>download(true)}>
        <Archive size={18}/><span>按组打包 ZIP<small>每组一份纯提示词 TXT，另附清单</small></span>
      </button>
    </div>
    {error&&<p role="alert">{error}</p>}
    {message&&<p role="status">{message}</p>}
  </Modal>;
}
