import {useState} from "react";
import {ChevronRight, ScanEye} from "lucide-react";
import {issueIndex, type VideoGroup, type VideoInspectionResult} from "../lib/videoInspection";
import "./videoInspection.css";

interface Props {
  report:VideoInspectionResult;
  sourceNotes?:Record<string,string[]>;
  episode:string;
  filterEpisode:(n:string)=>void;
  locate:(group:VideoGroup,assetId?:string)=>void;
  inspectAssets:()=>void;
  busy:boolean;
}

export function VideoInspection({report,sourceNotes,episode,filterEpisode,locate,inspectAssets,busy}:Props) {
  const [onlySelected,setOnlySelected]=useState(false);
  const [showIssues,setShowIssues]=useState(true);
  const {episodes,pending,selectedPending}=report;
  const notes = new Set([...report.groups.values()]
    .filter(group=>group.selected && (!episode || group.item.episodeNumber===Number(episode)))
    .flatMap(group=>sourceNotes?.[group.item.id] ?? []));
  const problems=issueIndex(onlySelected?selectedPending:pending);
  return <section className="vi-check" aria-label="镜头资料预检" inert={busy}>
    <header>
      <strong><ScanEye size={18}/> 镜头资料预检</strong>
      <span role="status" className={selectedPending.length?"vi-warning":"vi-good"}>
        {selectedPending.length ? "已选镜头中有 "+selectedPending.length+" 组待处理" :
          [...episodes.values()].some(e=>e.selected) ? "已选镜头本地资料齐全" : "尚未选择镜头"}
      </span>
      {[...report.groups.values()].some(g=>g.item.assetReferences.length||g.issues.some(i=>i.detail)) &&
        <button type="button" onClick={inspectAssets}>按资产查镜头</button>}
      {!!pending.length && <>
        <button type="button" onClick={()=>locate(selectedPending[0]??pending[0])}>定位首个问题<ChevronRight size={14}/></button>
        <button type="button" aria-expanded={showIssues} onClick={()=>setShowIssues(!showIssues)}>{showIssues?"收起":"展开"}问题清单</button>
      </>}
    </header>
    {!!notes.size && <details className="vi-notes">
      <summary>原文摘录有 {notes.size} 项可核对，不影响生成</summary>
      <p>{[...notes].join("、")}的部分摘录未能自动核实。明琰会沿用镜头已选的参考图。如需查看，请打开「原文与剧本」中的「待核对清单」。</p>
    </details>}
    {episodes.size>1 && <>
      <p>点集数查看镜头，保留原选择。需要单独制作时，点击下方「仅选本集」。</p>
      <div className="vi-episodes">
        {[...episodes].map(([n,part])=><button key={n} type="button" aria-pressed={episode===String(n)}
          onClick={()=>filterEpisode(episode===String(n)?"":String(n))}>
          <strong>第 {n} 集</strong>
          <span className={part.pending?"vi-warning":"vi-good"}>{part.pending?part.pending+" 组待处理":"本地资料齐全"}</span>
          <span>已选 {part.selected}/{part.count}</span>
        </button>)}
      </div>
    </>}
    {showIssues && !!pending.length && <div className="vi-issues">
      <div className="vi-scope">
        <button type="button" aria-pressed={!onlySelected} onClick={()=>setOnlySelected(false)}>全剧待处理 {pending.length} 组</button>
        <button type="button" aria-pressed={onlySelected} onClick={()=>setOnlySelected(true)}>仅看已选 {selectedPending.length} 组</button>
        <span>同一组可能有多个问题，点击组号定位。</span>
      </div>
      {problems.length ? <div className="vi-reasons">
        {problems.map(({issue,groups})=><details key={JSON.stringify([issue.assetId,issue.message])} open={problems.length<=2 || undefined}>
          <summary>{issue.message}{issue.assetId&&problems.some(p=>p.issue.message===issue.message&&p.issue.assetId!==issue.assetId)&&
            <span>编号 {issue.assetId.slice(-8)}</span>} <span>影响 {groups.length} 组</span></summary>
          <div className="vi-links">{groups.map(group=><button type="button" key={group.item.id}
            onClick={()=>locate(group,issue.assetId)}>
            第 {group.item.episodeNumber} 集 · {group.item.groupIndex} 组{group.selected?"":"（未选）"}
          </button>)}</div>
        </details>)}
      </div> : <p>待处理镜头均在所选范围外。</p>}
    </div>}
  </section>;
}
