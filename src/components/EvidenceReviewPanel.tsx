import { useEffect, useState } from "react";
import type { EvidenceReview, EvidenceCharacter, EvidenceAsset } from "../types";

export function EvidenceReviewPanel({ review, disabled, onSave, onDirty }: {
  review: EvidenceReview; disabled: boolean;
  onDirty: (dirty: boolean) => void;
  onSave: (characters: EvidenceCharacter[], assets: EvidenceAsset[], defer?: boolean) => void;
}) {
  const [characters, setCharacters] = useState(review.data.characters);
  const [assets, setAssets] = useState(review.data.assets ?? []);
  const [removed, setRemoved] = useState(0);
  const dirty = JSON.stringify([characters, assets]) !== JSON.stringify([review.data.characters, review.data.assets ?? []]);
  useEffect(() => {
    onDirty(dirty);
    return () => onDirty(false);
  }, [dirty, onDirty]);
  const preview = dirty || review.canNormalizeQuotes ? undefined : review.importPreview;
  const suggestion = dirty ? undefined : review.suggestion;
  const item = suggestion && review.data[suggestion.category]?.[suggestion.index];
  const showCorrection = Boolean(suggestion && item) || (review.canNormalizeQuotes && !dirty);
  function acceptSuggestion() {
    if (!suggestion || !item || dirty) return;
    const {category, index, quoteIndex, text} = suggestion;
    const replace = <T extends EvidenceCharacter | EvidenceAsset>(rows: T[]) =>
      rows.map((row, i) => i !== index ? row : {
        ...row, evidence: row.evidence.map((quote, j) => j === quoteIndex ? text : quote),
      });
    onSave(category === 'characters' ? replace(characters) : characters,
           category === 'assets' ? replace(assets) : assets);
  }
  return <section tabIndex={-1} data-director-edit={dirty} data-director-pending={dirty} className="longform-review evidence-review" aria-label="原文依据待复核">
    <h3>{review.canNormalizeQuotes ? "已定位原文" : "原文依据待复核"} · {review.chunk.title}</h3>
    {preview && <div className="evidence-import">
      <strong>已找到 {preview.characters} 条人物线索和 {preview.assets} 条资产记录的原文依据</strong>
      <p>{preview.heldCharacters + preview.heldAssets > 0
        ? `另有 ${preview.heldCharacters} 条人物线索和 ${preview.heldAssets} 条资产记录需核对，可留到分集规划完成后处理。`
        : "可采用已有原文依据，不匹配的多余引文不进入索引。"}
        原文和模型回复都会保留。</p>
      <button type="button" className="button primary" disabled={disabled}
        onClick={() => onSave(characters, assets, true)}>保存有效内容，疑点稍后核对</button>
      <small>只处理本段已保留的回复，不消耗额度，不自动提交下一段。</small>
    </div>}
    {Boolean(review.normalizedCount) && !dirty && <p>{review.normalizedCount} 处引文已定位，保存时会还原对应的原文。</p>}
    {suggestion && item ? <div className="evidence-comparison">
      <p>请核对「{item.name}」的引文。以下原句在本段只出现一次。</p>
      <div><strong>模型引文</strong><span>{item.evidence[suggestion.quoteIndex]}</span></div>
      <div><strong>小说原文</strong><span>{suggestion.text}</span></div>
      <button type="button" className="button primary" disabled={disabled} onClick={acceptSuggestion}>采用原句并保存本段</button>
      <p>仅在本机保存，不消耗额度，不会自动继续。也可以展开下方条目自行修改。</p>
    </div> : review.canNormalizeQuotes && !dirty ? <>
      <p>已根据上下文找到对应的连续原文，可在下方查看。</p>
      <button type="button" className="button primary" disabled={disabled} onClick={() => onSave(characters, assets)}>
        还原引文并保存本段
      </button>
      <p>仅在本机校验，不消耗额度，不会自动继续。原文和模型回复都会保留。</p>
    </> : <>
      <p>{review.deferred || review.assetsOnly ? "这部分摘录未用于自动判断人物或资产，不影响用已确认的素材制作视频。" : "本段回复已保留。"}请核对称呼和引用，再在本地校验保存，无需再次调用模型。</p>
      <p>有 {review.issues.length} 处需要核对。可以修改引文，也可以移除没有依据的条目。</p>
    </>}
    <details><summary>查看本批原文（可复制引用）</summary><pre className="evidence-source">{review.source}</pre></details>
    {dirty && <button className="button secondary compact" disabled={disabled} onClick={()=>{
      setCharacters(review.data.characters);setAssets(review.data.assets ?? []);setRemoved(0);
    }}>撤销依据修改</button>}
    <fieldset disabled={disabled}><legend>{showCorrection ? "查看原始引文" : "逐项复核"}</legend>
      {(["characters", "assets"] as const).map((category) => {
        const items = category === "characters" ? characters : assets;
        const update = (index: number, value: EvidenceCharacter | EvidenceAsset) => {
          if (category === "characters") setCharacters((rows) => rows.map((row, i) => i === index ? value as EvidenceCharacter : row));
          else setAssets((rows) => rows.map((row, i) => i === index ? value as EvidenceAsset : row));
        };
        return <div key={category}><h4>{category === "characters" ? "人物线索" : "制作资产"} · {items.length} 项</h4>
          {items.map((item, index) => {
            const issues = removed || showCorrection ? [] : review.issues.filter((issue) => issue.category === category && issue.index === index);
            const label = category === "characters" ? "人物" : { character: "人物资产", scene: "场景资产", prop: "道具资产" }[(item as EvidenceAsset).kind];
            const title = `${label}第${index + 1}项`;
            return <details key={index} open={issues.length > 0 ? true : undefined}>
              <summary>{title} · {item.name}{issues.length ? ` · ${issues.length}处待修正` : ""}</summary>
              {issues.map((issue, i) => <p key={i} className="analysis-stale">{issue.message}</p>)}
              <label>原文称呼<input aria-label={`${title}原文称呼`} value={item.name} maxLength={120}
                onChange={(e) => update(index, { ...item, name: e.target.value })} /></label>
              {category === "characters" ? <label>明确别名（每行一个）<textarea value={(item as EvidenceCharacter).aliases.join("\n")}
                onChange={(e) => update(index, { ...item, aliases: e.target.value.split("\n").map((v) => v.trim()).filter(Boolean) } as EvidenceCharacter)} /></label> : null}
              <label>{category === "characters" ? "人物说明" : "本批外观状态"}<textarea
                value={category === "characters" ? (item as EvidenceCharacter).description : (item as EvidenceAsset).state}
                onChange={(e) => update(index, category === "characters" ? { ...item, description: e.target.value } as EvidenceCharacter : { ...item, state: e.target.value } as EvidenceAsset)} /></label>
              {item.evidence.map((quote, i) => <label key={i}>原文引用 {i + 1}<textarea aria-label={`${title}原文引用${i + 1}`} value={quote} maxLength={400}
                onChange={(e) => update(index, { ...item, evidence: item.evidence.map((q, j) => i === j ? e.target.value : q) })} /></label>)}
              <button className="button secondary compact" onClick={() => {
                if (category === "characters") setCharacters((rows) => rows.filter((_, i) => i !== index));
                else setAssets((rows) => rows.filter((_, i) => i !== index));
                setRemoved((count) => count + 1);
              }}>移除此条无依据记录</button>
            </details>;
          })}
        </div>;
      })}
    </fieldset>
    {removed ? <p role="status">已从待保存结果中移除 {removed} 项；原始模型回复仍保留。保存时会重新校验剩余全部条目。</p> : null}
    {!showCorrection && <button className="button primary" disabled={disabled} onClick={() => onSave(characters, assets)}>本地校验并保存本批（不调用模型）</button>}
  </section>;
}
