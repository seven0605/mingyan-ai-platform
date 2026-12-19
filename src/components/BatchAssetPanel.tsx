import { useEffect, useState } from "react";
import { chooseBatchAsset, getBatchAssets } from "../lib/api";
import type { BatchAssetList, LongformRun } from "../types";

type Choice = Parameters<typeof chooseBatchAsset>[3];

function AssetChoice({item, assets, busy, draft, edit, onChoose}: {
  item:BatchAssetList["items"][number]; assets:BatchAssetList["assets"]; busy:boolean;
  draft?:Choice; edit:(value?:Choice)=>void; onChoose:(choice:Choice)=>void;
}) {
  const candidates = assets.filter(asset=>asset.kind===item.kind);
  const candidate = candidates.find(a=>a.name===item.name);
  const initial:Choice = {
    action:item.decision ? "bind" : candidate ? "inherit" : "new",
    assetId:item.decision?.assetId ?? candidate?.id ?? "",
    imageId:item.decision?.imageId ?? "",
    state:item.decision?.state ?? item.state,
  };
  const choice = draft ?? initial;
  const {action,assetId,imageId,state} = choice;
  function change(fields:Partial<Choice>) {
    const next = {...choice,...fields};
    edit((Object.keys(initial) as (keyof Choice)[]).every(key=>next[key]===initial[key]) ? undefined : next);
  }
  const asset = candidates.find((a) => a.id === assetId);
  return <details><summary>{item.kind === "character" ? "人物" : item.kind === "scene" ? "场景" : "道具"} · {item.name} · {draft ? "修改未保存" : item.decision?.imageId ? "已绑定图片" : item.decision ? "待制作/绑定" : "待确认"}</summary>
    <p>本批观察：{item.state}</p><p>依据（含剧本补充需求）：{item.sources.map((source) => `${source.chapter}：${source.evidence.join("；")}`).join("\n")}</p>
    <label>本批外观状态<textarea aria-label={`${item.name}本批状态`} value={state} disabled={busy} onChange={(e) => change({state:e.target.value})} /></label>
    <label>处理方式<select aria-label={`${item.name}处理方式`} value={action} disabled={busy} onChange={(e) => change({action:e.target.value as typeof action,imageId:""})}>
      <option value="new">新出现，建立新资产</option><option value="inherit">状态未变，继承已有版本</option>
      <option value="changed">状态改变，登记新状态版本</option>{item.decision ? <option value="bind">制作完成，绑定本批图片</option> : null}</select></label>
    {action !== "new" ? <label>已有资产<select aria-label={`${item.name}已有资产`} value={assetId} disabled={busy} onChange={(e) => change({assetId:e.target.value,imageId:""})}>
      <option value="">请选择，不自动合并身份</option>{candidates.map((a) => <option key={a.id} value={a.id}>{a.name} · {a.status === "confirmed" ? "已确认" : "草稿"}</option>)}</select></label> : null}
    {action === "inherit" || action === "bind" ? <label>选择具体图片版本<select aria-label={`${item.name}图片版本`} value={imageId} disabled={busy} onChange={(e) => change({imageId:e.target.value})}>
      <option value="">请选择图片版本</option>{asset?.images.map((image, i) => <option key={image.id} value={image.id}>V{i + 1} · {image.label}</option>)}</select></label> : null}
    <button className="button secondary compact" disabled={busy || !state.trim() || (action !== "new" && !assetId) || ((action === "inherit" || action === "bind") && !imageId)}
      onClick={() => onChoose({action,assetId,imageId,state})}>保存本批资产选择（不生图）</button>
    {draft && <button className="button secondary compact" disabled={busy} onClick={()=>edit()}>撤销本项修改</button>}
    {item.decision && !item.decision.imageId ? <p>请到“角色·场景·物品”完善确认资产并生成图片，再回来绑定。状态改变时选用已登记的状态，不会覆盖旧图。</p> : null}
  </details>;
}

export function BatchAssetPanel({ projectId, run, busy, onUpdate }: { projectId: string; run: LongformRun; busy: boolean;
  onUpdate: (action: () => Promise<LongformRun>) => void }) {
  const [list, setList] = useState<BatchAssetList | null>(null);const [error, setError] = useState<string | null>(null);const [page, setPage] = useState(1);
  const [drafts,setDrafts] = useState<Record<string,Choice>>({});
  const count = Object.keys(drafts).length;
  function edit(id:string,value?:Choice) {
    setDrafts(current=>{
      const next={...current};
      if (value) next[id]=value;
      else delete next[id];
      return next;
    });
  }
  const load = () => { void getBatchAssets(projectId).then(setList).catch((e: unknown) => setError(e instanceof Error ? e.message : "资产清单读取失败")); };
  useEffect(() => { let active = true; getBatchAssets(projectId).then((value) => { if (active) setList(value); })
    .catch((e: unknown) => { if (active) setError(e instanceof Error ? e.message : "资产清单读取失败"); });return () => { active = false; }; }, [projectId, run.runId, run.revision]);
  return <section data-director-edit={count>0} data-director-pending={count>0} className="longform-review" aria-label="本批资产继承与变化"><h3>本批资产：继承或新版本</h3>
    <p>只有你确认状态未变，才继承具体图片。状态变化会登记新状态，保持同一身份与旧图；不会自动调用生图接口。</p>
    {count>0 && <p role="status">有 {count} 项修改尚未保存。翻页时会保留草稿，请逐项保存或撤销。</p>}
    {error ? <p role="alert">{error}</p> : null}
    <button className="button secondary compact" disabled={busy} onClick={load}>刷新资产图片（不调用模型）</button>
    {list ? <><p>共{list.items.length}项状态线索，已绑定{list.items.filter((item) => item.decision?.imageId).length}项。</p>
      {list.items.slice((page - 1) * 20, page * 20).map((item) => <AssetChoice key={item.id} draft={drafts[item.id]} edit={value=>edit(item.id,value)} item={item} assets={list.assets} busy={busy || !run.publishedAt}
        onChoose={choice=>onUpdate(async()=>{
          const saved=await chooseBatchAsset(projectId,run,item.id,choice);
          edit(item.id);
          return saved;
        })} />)}
      {!run.publishedAt ? <p>先汇总、复核当前批剧本，再处理制作资产。</p> : null}
      <div className="longform-actions"><button className="button secondary compact" disabled={page <= 1} onClick={() => setPage(page - 1)}>资产上一页</button>
        <span>第{page}页</span><button className="button secondary compact" disabled={page * 20 >= list.items.length} onClick={() => setPage(page + 1)}>资产下一页</button></div>
    </> : <p>正在读取资产线索…</p>}
  </section>;
}
