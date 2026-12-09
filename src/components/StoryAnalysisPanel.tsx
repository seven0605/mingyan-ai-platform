import { MapPin, ScrollText, Users } from "lucide-react";
import { useMemo, useState } from "react";
import type { AnalysisCandidate, StoryAnalysis } from "../types";
type AnalysisTab = "characters" | "scenes" | "plot";
const pageSize = 40;

function CandidateRows({ items }: { items: AnalysisCandidate[] }) {
  const [query, setQuery] = useState("");
  const [page, setPage] = useState(1);
  const filtered = useMemo(() => items.filter((item) => item.name.toLocaleLowerCase().includes(query.trim().toLocaleLowerCase())), [items, query]);
  const pages = Math.max(1, Math.ceil(filtered.length / pageSize));
  return <div>
    <label>搜索本批候选<input aria-label="搜索本批候选" value={query} onChange={(e) => { setQuery(e.target.value); setPage(1); }} /></label>
    <p>共 {filtered.length} 项，每页 {pageSize} 项；分页不会删除其余结果。名称是规则线索，可能误识别或把别名分开。</p>
    <div className="analysis-candidate-list">{filtered.slice((page - 1) * pageSize, page * pageSize).map((item) =>
      <div className="analysis-candidate-row" key={item.name}>
        <strong>{item.name}</strong><span>文本命中 {item.mentions} 次</span>
        <details><summary>查看章节与原文依据（{item.chapters.length}章）</summary>
          <p>{item.chapters.map((c) => `第${c}章`).join(" · ")}</p><p>{item.evidence || "旧版未保存依据，请重新建立本批索引。"}</p>
        </details>
      </div>)}</div>
    <div className="longform-actions"><button className="button secondary compact" disabled={page <= 1} onClick={() => setPage(page - 1)}>上一页</button>
      <span>第 {page}/{pages} 页</span><button className="button secondary compact" disabled={page >= pages} onClick={() => setPage(page + 1)}>下一页</button></div>
  </div>;
}

export function StoryAnalysisPanel({ analysis, stale, onOpenLongform }: { analysis: StoryAnalysis; stale: boolean; onOpenLongform: () => void }) {
  const [activeTab, setActiveTab] = useState<AnalysisTab>("plot");
  const [plotPage, setPlotPage] = useState(1);
  const coverage = analysis.coverage;
  return <section className="analysis-panel" aria-label="本地候选索引结果">
    <div className="analysis-heading"><div><h2>原文章节摘录（不是生成剧本）</h2>
      <p>这里只检查章节范围与原文摘录，不代表已完成人物或剧本分析。人物、场景、道具名单来自当前批 AI 理解。</p>
      {coverage ? <p>本次扫描第 {coverage.chapterStart}—{coverage.chapterEnd} 章，共 {coverage.processedCharacters.toLocaleString()} 字符；全书 {coverage.totalChapters} 章。本批候选没有固定数量上限。</p>
        : <p className="analysis-stale">这是旧版结果，可能被截为16项。请重新建立当前10章的候选索引。</p>}
    </div>{stale ? <span className="analysis-stale">原文已更新，请重新建立本批索引</span> : null}</div>
    <button className="button secondary compact" onClick={onOpenLongform}>返回当前制作步骤（不调用模型）</button>
    <details><summary>可选：规则命中线索（会误识别或遗漏，不作为人物表）</summary>
    <div className="analysis-tabs" role="tablist" aria-label="候选索引分类">
      {([{ key: "characters", label: "人物名称线索", icon: Users, count: analysis.characters.length },
        { key: "scenes", label: "地点线索", icon: MapPin, count: analysis.scenes.length },
        { key: "plot", label: "章节摘录", icon: ScrollText, count: analysis.plotNodes.length }] as const).map(({ key, label, icon: Icon, count }) =>
          <button key={key} role="tab" aria-selected={activeTab === key} className={activeTab === key ? "active" : ""} onClick={() => setActiveTab(key)}><Icon size={16} />{label} {count}</button>)}
    </div>
    {activeTab !== "plot" ? <CandidateRows key={`${activeTab}-${analysis.updatedAt}`} items={activeTab === "characters" ? analysis.characters : analysis.scenes} /> : null}
    </details>
      <div className="plot-node-list">{analysis.plotNodes.slice((plotPage - 1) * pageSize, plotPage * pageSize).map((node) => <article className="plot-node" key={node.index}>
        <div className="plot-node-index">{node.index}</div><div><h3>{node.title}</h3><p>开头摘录：{node.opening}</p><p>结尾摘录：{node.closing}</p></div></article>)}</div>
      <div className="longform-actions"><button className="button secondary compact" disabled={plotPage <= 1} onClick={() => setPlotPage(plotPage - 1)}>上一页</button>
        <span>第{plotPage}页</span><button className="button secondary compact" disabled={plotPage * pageSize >= analysis.plotNodes.length} onClick={() => setPlotPage(plotPage + 1)}>下一页</button></div>
  </section>;
}
