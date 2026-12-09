import { useDeferredValue, useEffect, useState } from "react";
import { getCharacterCatalog, getCharacterDetail } from "../lib/api";
import type { CharacterCatalogDetail, CharacterCatalogPage, LongformRun } from "../types";

export function CharacterCatalogPanel({ projectId, run }: { projectId: string; run: LongformRun }) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState(""); const deferredQuery = useDeferredValue(query);
  const [page, setPage] = useState(1); const [result, setResult] = useState<CharacterCatalogPage | null>(null);
  const [error, setError] = useState<string | null>(null); const [detail, setDetail] = useState<CharacterCatalogDetail | null>(null);
  useEffect(() => {
    if (!open) return; let active = true;
    getCharacterCatalog(projectId, deferredQuery, page).then((saved) => { if (active && saved.runId === run.runId) { setResult(saved); setError(null); } })
      .catch((e: unknown) => { if (active) setError(e instanceof Error ? e.message : "人物索引读取失败"); });
    return () => { active = false; };
  }, [open, projectId, run.runId, run.revision, deferredQuery, page]);
  const showDetail = async (name: string, number = 1) => {
    try { setDetail(await getCharacterDetail(projectId, name, number)); }
    catch (e: unknown) { setError(e instanceof Error ? e.message : "人物依据读取失败"); }
  };
  return <section className="longform-review" aria-label="累计人物索引">
    <h3>逐批累计人物索引</h3>
    <p>本批人物已处理 {run.characterBatches ?? 0}/{run.batches.length} 个原文片段。人物条目独立保存，不会被核心人物摘要覆盖；别名不自动合并，同名可能是不同人物。</p>
    <button className="button secondary compact" onClick={() => setOpen(!open)}>{open ? "收起人物索引" : "查看累计人物索引（不调用模型）"}</button>
    {open ? <div>
      <label>搜索人物姓名或别名<input aria-label="搜索累计人物" value={query} onChange={(e) => { setQuery(e.target.value); setPage(1); setDetail(null); }} /></label>
      {error ? <p role="alert">{error}</p> : null}
      {result ? <><p>已记录 {result.total} 个人物名称，当前第{result.page}页。这里是识别线索总表，仍需核对人物身份和遗漏。</p>
        {result.items.map((entry) => <details key={entry.name}><summary>{entry.name} · {entry.findingCount}条记录 · {entry.chapterCount}章</summary>
          <p>{entry.description}</p><p>首次依据：{entry.firstChapter} · {entry.evidence.join("；")}</p>
          <button className="button secondary compact" onClick={() => { void showDetail(entry.name); }}>查看该名称的全部依据</button></details>)}
        <div className="longform-actions"><button className="button secondary compact" disabled={page <= 1} onClick={() => setPage(page - 1)}>人物上一页</button>
          <span>{result.page}/{Math.max(1, Math.ceil(result.total / result.pageSize))}</span><button className="button secondary compact" disabled={page * result.pageSize >= result.total} onClick={() => setPage(page + 1)}>人物下一页</button></div>
      </> : <p>正在读取…</p>}
      {detail ? <aside><h4>{detail.name} · 全部依据 {detail.total}条</h4>{detail.items.map((entry, i) => <article key={i}>
        <strong>{entry.chapter}</strong><p>该次记录的别名：{entry.aliases.join("、") || "未明确"}</p><p>{entry.description}</p><blockquote>{entry.evidence.join("\n")}</blockquote></article>)}
        <div className="longform-actions"><button className="button secondary compact" disabled={detail.page <= 1} onClick={() => { void showDetail(detail.name, detail.page - 1); }}>依据上一页</button>
          <button className="button secondary compact" disabled={detail.page * detail.pageSize >= detail.total} onClick={() => { void showDetail(detail.name, detail.page + 1); }}>依据下一页</button></div>
      </aside> : null}
    </div> : null}
  </section>;
}
