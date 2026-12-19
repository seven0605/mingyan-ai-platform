import type { VideoProductionPlan, VideoSegment } from "../types";
import "./videoSegments.css";

type Segment = VideoSegment & { episode:number; number:number; groups:string; title:string };
export function segmentLayout(plan:VideoProductionPlan|null) {
  const items = new Map(plan?.items.map(item=>[item.id,item]));
  const counts = new Map<number,number>();
  const result:Segment[] = [];
  for (const part of plan?.segments ?? []) {
    const first = items.get(part.ids[0]);
    const last = items.get(part.ids[part.ids.length-1]);
    if (!first || !last || !part.ids.every(id=>items.has(id))) continue;
    const episode = first.episodeNumber;
    const number = (counts.get(episode) ?? 0)+1;
    counts.set(episode,number);
    const range = first===last ? String(first.groupIndex) : first.groupIndex+"–"+last.groupIndex;
    result.push({...part,episode,number,groups:"第 "+range+" 组",title:first.purpose});
  }
  return result;
}

export function selectedSegments(layout:Segment[],selected:Set<string>) {
  const parts = layout.filter(part=>part.ids.every(id=>selected.has(id)));
  return parts.reduce((n,p)=>n+p.ids.length,0)===selected.size ? parts : null;
}

export function segmentNames(parts:Segment[]) {
  const byEpisode = new Map<number,number[]>();
  for (const part of parts) {
    if (!byEpisode.has(part.episode)) byEpisode.set(part.episode,[]);
    byEpisode.get(part.episode)!.push(part.number);
  }
  return [...byEpisode].map(([episode,ns])=>"第 "+episode+" 集 · 第 "+ns.join("、")+" 段").join("；");
}

type Props = {
  layout:Segment[];
  selected:Set<string>;
  filter:string;
  pending:Set<string>;
  busy:boolean;
  comfy:boolean;
  change:(ids:string[])=>void;
};

export function VideoSegments({layout,selected,filter,pending,busy,comfy,change}:Props) {
  const visible = layout.filter(part=>!filter || part.episode===Number(filter));
  const picked = selectedSegments(layout,selected);
  const multiple = new Set(visible.map(s=>s.episode)).size>1;
  const seconds = picked?.reduce((n,p)=>n+p.seconds,0);
  const cost = picked?.length && picked.every(p=>p.priceFen!=null)
    ? " · 约 ¥"+(picked.reduce((n,p)=>n+(p.priceFen ?? 0),0)/100).toFixed(2) : "";
  if (!visible.length) return null;
  function toggle(part:Segment,enabled:boolean) {
    const next = new Set(selected);
    for (const id of part.ids) {
      if (enabled) next.add(id);
      else next.delete(id);
    }
    change(layout.flatMap(p=>p.ids).filter(id=>next.has(id)));
  }
  return <section className="vs-pick" aria-label="选择视频段" inert={busy}>
    <header>
      <strong>选择视频段</strong>
      <span role="status">{picked ? "已选 "+picked.length+" / "+layout.length+" 段 · "+seconds+" 秒"+cost :
        "已逐镜选择 "+selected.size+" 组 · 按实际选中镜头重新分段"}</span>
      <button type="button" onClick={()=>change(visible.flatMap(p=>p.ids))}>
        {filter ? "仅选第 "+filter+" 集全部段" : "全选 "+visible.length+" 段"}
      </button>
      <button type="button" disabled={!selected.size} onClick={()=>change([])}>清空选择</button>
    </header>
    <p>单段点「只选此段」，多段直接勾选。{comfy ? "连续接帧需要相邻镜头和上一段终帧。" : "可以跳选，按原顺序生成。"}选择后在下方确认费用。</p>
    <div className="vs-grid">
      {visible.map(part=>{
        const count = part.ids.filter(id=>selected.has(id)).length;
        const all = count===part.ids.length;
        const partial = count>0 && !all;
        const name = (multiple ? "第 "+part.episode+" 集 · " : "")+"第 "+part.number+" 段";
        const problem = part.ids.some(id=>pending.has(id));
        return <div key={part.ids[0]} className="vs-card" data-picked={all} data-partial={partial}>
          <label>
            <span><input type="checkbox" checked={all} ref={node=>{if(node)node.indeterminate=partial}}
              aria-label={"选择"+name} onChange={e=>toggle(part,e.target.checked)}/>
              <b>{name}</b><em>{part.seconds} 秒</em></span>
            <span>{part.groups}{part.priceFen!=null && <em>¥{(part.priceFen/100).toFixed(2)}</em>}</span>
            <small title={part.title} data-warn={problem}>{problem ? "资料待处理" : partial ? "已选部分镜头" : part.title}</small>
          </label>
          <button type="button" aria-label={"只选"+name}
            onClick={()=>change([...part.ids])}>只选此段</button>
        </div>
      })}
    </div>
  </section>;
}
