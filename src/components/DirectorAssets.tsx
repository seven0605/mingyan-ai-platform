import { legacyLayout } from "../lib/cardLayout";
import { useMemo, useState } from "react";
import { ArrowUpRight, ImageOff, Search } from "lucide-react";
import type { AssetItem, Storyboard } from "../types";
import type { ImageCheck } from "./directorData";
import "./directorAssets.css";

const kindNames = {character:"角色", scene:"场景", prop:"物品"};
const filters = {all:"全部", blocked:"定位缺图", changed:"查看变动", draft:"待确认", history:"其他文件丢失"};
type Filter = keyof typeof filters;

export function imageAdvice(item: AssetItem, check: ImageCheck) {
  if (check.primary === "none") return "还没有参考图。可先编辑资料并确认，再生成首张参考图。";
  if (check.primary === "missing") return item.referenceImages.length > 1
    ? "主参考图无法读取。请恢复原文件，或查看其他版本并设为主参考图。"
    : "主参考图无法读取。请从备份恢复原文件，再重新核对图片。";
  if (check.master === "missing") return check.masterId !== item.identityMasterId
    ? "此版本绑定的身份母版无法读取。请恢复原母版，或改用其他可用的主参考图。"
    : "身份母版无法读取。请恢复原文件，或从清晰的单人正脸重建母版。";
  if (check.primary === "changed" || check.master === "changed") {
    return "文件与上次确认时不同。请查看主参考图及绑定的母版，再决定是否确认。";
  }
  if (item.status !== "confirmed") return "资料还没确认。需要在视频中引用时，请先确认该资产并保存。";
  return "";
}

function report(item:AssetItem, check:ImageCheck) {
  const blocked = check.primary === "none" || check.primary === "missing" || check.master === "missing";
  const changed = check.primary === "changed" || check.master === "changed";
  const mismatch = !blocked && legacyLayout(item);
  const draft = !blocked && (item.status !== "confirmed" || mismatch);
  const history = !!check.missingHistory?.length || (!!check.activeMasterMissing && check.master !== "missing");
  const episodes = new Set<number>();
  for (const location of item.appearances) {
    const n = location.match(/第\s*(\d+)\s*集/);
    if (n) episodes.add(Number(n[1]));
  }
  const label = [
    check.primary === "none" ? "未生图" : check.primary === "missing" ? "主图丢失" : check.primary === "changed" ? "主图变动" : "",
    check.master === "missing" ? "母版丢失" : check.master === "changed" ? "母版变动" : "",
    mismatch ? (item.status === "draft" ? "主图版式有误 · 待核对新版" : "主图版式有误") : draft ? "待确认" : "",
    check.missingHistory?.length ? "历史图丢失" : "",
    check.activeMasterMissing && check.master !== "missing" ? "当前母版丢失" : "",
  ].filter(Boolean).join(" · ") || "已就绪";
  return {item, check, blocked, changed, draft, history, episodes, label};
}

interface Props {
  items:AssetItem[];
  boards:Storyboard[];
  disabledReason:string;
  generate:(items:AssetItem[],label:string,episode?:number)=>void;
  checks:Map<string,ImageCheck>;
  preview:(url:string)=>string;
  open:(item:AssetItem)=>void;
  selected?:string;
  dirty:boolean;
  initiallyOpen?:boolean;
  scopedEpisode?:number;
}

export function DirectorAssets({items, boards, generate, disabledReason, checks, preview, open, selected, dirty, scopedEpisode, initiallyOpen=false}:Props) {
  const rows = useMemo(()=>{
    const bindings = new Map<string, Set<number>>();
    for (const board of boards) {
      for (const group of board.groups) {
        for (const id of group.authoredAssetIds ?? []) {
          if (!bindings.has(id)) bindings.set(id,new Set());
          bindings.get(id)!.add(board.episodeNumber);
        }
      }
    }
    return items.flatMap(item=>{
      const check = checks.get(item.id);
      if (!check) return [];
      const row = report(item,check);
      bindings.get(item.id)?.forEach(n=>row.episodes.add(n));
      return [row];
    });
  },[items,checks,boards]);
  const [picked,setPicked] = useState<string[]>([]);
  const [filter,setFilter] = useState<Filter>("all");
  const [episode,setEpisode] = useState("");
  const [query,setQuery] = useState("");
  const [expanded,setExpanded] = useState(initiallyOpen);
  const episodes = [...new Set(rows.flatMap(row=>Array.from(row.episodes)))].sort((a,b)=>a-b);
  const search = query.trim().toLowerCase();
  const scope = rows.filter(({item,episodes})=>
    (!episode || episodes.has(Number(episode))) && (!search || (kindNames[item.kind]+item.name).toLowerCase().includes(search)));
  const visible = scope.filter(row=>filter==="all" || row[filter]);
  const available = visible.map(row=>row.item).filter(item=>!item.referenceImages.length);
  const chosen = available.filter(item=>picked.includes(item.id));
  const targets = chosen.length ? chosen : available;
  const number = scopedEpisode ?? (episode ? Number(episode) : undefined);
  const range = number ? "第 "+number+" 集" : "全剧";
  const label = chosen.length ? "生成已选" : search || filter!=="all" ? "生成筛选结果" : "生成"+range+"缺图";
  const missing = rows.filter(row=>row.blocked).length;
  function filterButtons(collapsed:boolean) {
    const set = collapsed ? rows : scope;
    return (Object.keys(filters) as Filter[]).map(f=>{
      const count = f==="all" ? set.length : set.filter(row=>row[f]).length;
      if (collapsed && f==="all" || !count && f!==filter && f!=="all") return null;
      return <button key={f} type="button" aria-pressed={collapsed?undefined:filter===f}
        className={count && f!=="all" && f!=="draft" ? "da-warn" : ""}
        onClick={()=>{
          if (collapsed) { setEpisode(""); setQuery(""); setExpanded(true); }
          if (f!==filter || collapsed) setPicked([]);
          setFilter(f);
        }}>{filters[f]} {count}{f!=="all" && " 项"}</button>;
    });
  }
  if (!rows.length || rows.length !== items.length) return null;
  return <section className="da-gallery" aria-label="分集资产总览">
    <header>
      <strong>分集资产总览</strong>
      <span>{scopedEpisode?"本集":"全剧"}图片可用 {rows.length-missing}/{rows.length}</span>
      {!expanded && filterButtons(true)}
      <button type="button" className="da-toggle" aria-expanded={expanded} onClick={()=>setExpanded(!expanded)}>
        {expanded ? "收起图册" : "查看图册"}
      </button>
    </header>
    {expanded && <>
      <div className="da-filter">
        {!scopedEpisode&&<select aria-label="按出场集数筛选" value={episode} onChange={e=>{setPicked([]);setEpisode(e.target.value)}}>
          <option value="">全部集数</option>
          {episodes.map(n=><option value={n} key={n}>第 {n} 集</option>)}
        </select>}
        <label><Search size={15}/><input type="search" aria-label="搜索资产" placeholder="角色、场景、物品名称" value={query} onChange={e=>{setPicked([]);setQuery(e.target.value)}}/></label>
        {filterButtons(false)}
      </div>
      <div className="da-range">
        <span>{range} · 显示 {visible.length} 项 · 未生图 {available.length} 项</span>
        {available.length>0 && <>
          <button type="button" onClick={()=>setPicked(chosen.length ? [] : available.map(item=>item.id))}>
            {chosen.length ? "清空选择" : "全选未生图"}
          </button>
          <button type="button" className="da-start" disabled={!!disabledReason}
            onClick={()=>generate(targets,label,number)}>{label} · {targets.length} 张</button>
        </>}
      </div>
      <p>{disabledReason || (dirty ? "请先保存修改。" : available.length ?
        "可单独生成、勾选多张或按集补图。已有图片会保留，共用资产只生成一次。确认后消耗文本和图片额度。" :
        "当前范围没有未生图的资产。点击卡片查看版本或编辑资料。")}</p>
      {visible.length ? <div className="da-grid" data-few={visible.length<=4} key={filter+":"+episode+":"+query}>
        {visible.map(({item,check,blocked,changed,draft,history,label})=>{
          const image = item.referenceImages.find(v=>v.id===item.primaryReferenceImageId) ?? item.referenceImages[0];
          const master = item.identityMasters.find(v=>v.id===check.masterId);
          const marked = picked.includes(item.id) && !image;
          return <div key={item.id} className="da-tile" data-marked={marked}>
            <button type="button" className="da-card" data-active={selected===item.id}
              onClick={()=>open(item)} aria-label={"查看"+kindNames[item.kind]+" "+item.name+" · "+label}>
              <span className="da-photo">
                {image && check.primary!=="missing" ? <img alt="" src={preview(image.url)} loading="lazy" decoding="async"/> : <ImageOff size={22}/>}
                {master && check.master!=="missing" && <img className="da-face" src={preview(master.url)} alt="绑定母版" loading="lazy" decoding="async"/>}
                <span>{kindNames[item.kind]}</span>
              </span>
              <strong>{item.name}<ArrowUpRight size={14}/></strong>
              <small className={blocked||changed||draft||history?"da-warn":"da-ok"}>{label}</small>
              <small>{item.appearances.length} 场 · {item.referenceImages.length} 个版本</small>
            </button>
            {!image && <>
              <input type="checkbox" className="da-pick" aria-label={"选择"+kindNames[item.kind]+" "+item.name}
                checked={marked} onChange={e=>setPicked(e.target.checked ? [...picked,item.id] : picked.filter(id=>id!==item.id))}/>
              <button type="button" className="da-single" disabled={!!disabledReason}
                aria-label={"单独生成 "+kindNames[item.kind]+" "+item.name}
                onClick={()=>generate([item],"单独生成",number)}>单独生成</button>
            </>}
          </div>
        })}
      </div> : <p role="status">没有符合条件的资产。<button type="button" onClick={()=>{
        setPicked([]);setEpisode("");setQuery("");setFilter("all");
      }}>重置筛选</button></p>}
    </>}
  </section>;
}
