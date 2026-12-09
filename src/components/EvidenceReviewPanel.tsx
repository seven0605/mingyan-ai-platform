import { useState } from "react";
import type { EvidenceReview, EvidenceCharacter, EvidenceAsset } from "../types";

export function EvidenceReviewPanel({ review, disabled, onSave }: {
  review: EvidenceReview; disabled: boolean;
  onSave: (characters: EvidenceCharacter[], assets: EvidenceAsset[]) => void;
}) {
  const [characters, setCharacters] = useState(review.data.characters);
  const [assets, setAssets] = useState(review.data.assets ?? []);
  const [removed, setRemoved] = useState(0);
  return <section className="longform-review evidence-review" aria-label="原文依据待复核">
    <h3>原文依据待复核 · {review.chunk.title}</h3>
    <p>{review.assetsOnly ? "有效的原文理解已保存；以下资产暂不进入制作，章节分析和剧本编排可继续。" : "本次模型回复已保留，尚未计入已理解进度。"}请对照原文修正下方称呼或引用，再在本地校验保存，无需重新调用模型。</p>
    <p>共 {review.issues.length} 处校验提示；只忽略换行和空白差异，改写、拼接和虚构引用仍需修正。校验通过只代表原文可定位，内容含义仍需人工核对。</p>
    <details><summary>查看本批原文（可复制引用）</summary><pre className="evidence-source">{review.source}</pre></details>
    <fieldset disabled={disabled}><legend>逐项复核（有问题的条目默认展开）</legend>
      {(["characters", "assets"] as const).map((category) => {
        const items = category === "characters" ? characters : assets;
        const update = (index: number, value: EvidenceCharacter | EvidenceAsset) => {
          if (category === "characters") setCharacters((rows) => rows.map((row, i) => i === index ? value as EvidenceCharacter : row));
          else setAssets((rows) => rows.map((row, i) => i === index ? value as EvidenceAsset : row));
        };
        return <div key={category}><h4>{category === "characters" ? "人物线索" : "制作资产"} · {items.length} 项</h4>
          {items.map((item, index) => {
            const issues = removed ? [] : review.issues.filter((issue) => issue.category === category && issue.index === index);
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
    <button className="button primary" disabled={disabled} onClick={() => onSave(characters, assets)}>本地校验并保存本批（不调用模型）</button>
  </section>;
}
