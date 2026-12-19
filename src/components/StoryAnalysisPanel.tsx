import { MapPin, NotebookPen, ScrollText, Users } from "lucide-react";
import { type Ref, useId, useMemo, useState } from "react";
import type { AnalysisCandidate, StoryAnalysis } from "../types";

type AnalysisTab = "characters" | "scenes" | "plot";
const pageSize = 40;

interface NoteProps {
  directorNote?: string;
  onAddNote?: (snippet: string) => void;
}

function AddNote({ snippet, directorNote, onAddNote }: NoteProps & { snippet: string }) {
  if (!onAddNote) return null;
  const added = directorNote?.includes(snippet);
  return <button type="button" className="button secondary compact" disabled={added} onClick={() => onAddNote(snippet)}>
    <NotebookPen size={15}/>{added ? "已加入备注" : "加入导演备注"}
  </button>;
}

function Pagination({ page, count, change }: { page: number; count: number; change: (page: number) => void }) {
  const pages = Math.ceil(count / pageSize);
  if (pages <= 1) return null;
  return <div className="longform-actions analysis-pager">
    <button className="button secondary compact" disabled={page <= 1} onClick={() => change(page - 1)}>上一页</button>
    <span aria-live="polite">第 {page} / {pages} 页</span>
    <button className="button secondary compact" disabled={page >= pages} onClick={() => change(page + 1)}>下一页</button>
  </div>;
}

function CandidateRows({ items, label, ...notes }: NoteProps & { items: AnalysisCandidate[]; label: string }) {
  const [query, setQuery] = useState("");
  const [page, setPage] = useState(1);
  const filtered = useMemo(() => {
    const term = query.trim().toLocaleLowerCase();
    return term ? items.filter(item => item.name.toLocaleLowerCase().includes(term)) : items;
  }, [items, query]);
  return <>
    <div className="analysis-filter">
      <input type="search" placeholder={`搜索${label}`} aria-label={`搜索${label}`} value={query}
        onChange={e => { setQuery(e.target.value); setPage(1); }}/>
      {query && <button className="button secondary compact" onClick={() => {setQuery(""); setPage(1);}}>清空搜索</button>}
      <span role="status">{filtered.length ? `共 ${filtered.length} 条线索` : query ? "没有匹配的线索" : "本批未识别到线索，可在原文中核对"}</span>
    </div>
    <div className="analysis-candidate-list">{filtered.slice((page - 1) * pageSize, page * pageSize).map(item => {
      const chapters = item.chapters.map(c => `第${c}章`).join(" · ");
      return <div className="analysis-candidate-row" key={item.name}>
        <div><strong>{item.name}</strong> <span>出现 {item.mentions} 次</span></div>
        <details><summary>查看原文依据（{item.chapters.length} 章）</summary>
          <p>{chapters}</p><p>{item.evidence || "旧版未保存依据，请重新解析。"}</p>
        </details>
        <AddNote {...notes} snippet={`【${label}】${item.name}（${chapters}）${item.evidence || ""}`}/>
      </div>;
    })}</div>
    <Pagination page={page} count={filtered.length} change={setPage}/>
  </>;
}

interface AnalysisProps extends NoteProps {
  analysis: StoryAnalysis;
  stale: boolean;
  onOpenLongform?: () => void;
  headingRef?: Ref<HTMLHeadingElement>;
  onReviewSource?: () => void;
  showComplete?: boolean;
}

export function StoryAnalysisPanel({ analysis, stale, onOpenLongform, headingRef, onReviewSource, showComplete, ...notes }: AnalysisProps) {
  const id = useId();
  const [activeTab, setActiveTab] = useState<AnalysisTab>("plot");
  const [page, setPage] = useState(1);
  const coverage = analysis.coverage;
  const tabs = [
    { key: "plot", label: "章节摘录", icon: ScrollText, count: analysis.plotNodes.length },
    { key: "characters", label: "人物线索", icon: Users, count: analysis.characters.length },
    { key: "scenes", label: "地点线索", icon: MapPin, count: analysis.scenes.length },
  ] as const;
  return <section className="analysis-panel" aria-label="本地候选索引结果">
    <div className="analysis-heading">
      <div>
        <h2 ref={headingRef} tabIndex={headingRef ? -1 : undefined}>
          {showComplete && coverage ? <span className="dr-parse-done">解析完成 · {coverage.processedChapters} 章</span> : "章节解析与原文摘录"}
        </h2>
        {coverage ? <p>第 {coverage.chapterStart} 至 {coverage.chapterEnd} 章 · 已扫描 {coverage.processedCharacters.toLocaleString()} 字符 · 全书 {coverage.totalChapters} 章</p>
          : <p className="analysis-stale">旧版可能只保留了部分线索，请重新解析。</p>}
        <p>本机按文字匹配人物和地点，可能有误。请对照原文核实。{notes.onAddNote && "可以将选中的内容加入导演备注，编辑后保存或确认，后续步骤可查看。"}</p>
      </div>
      {onReviewSource && <button type="button" className="button secondary compact" onClick={onReviewSource}>返回原文</button>}
      {stale && <span className="analysis-stale" role="status">原文或范围已更改，以下为上次解析结果。</span>}
    </div>
    {onOpenLongform && <button className="button secondary compact" onClick={onOpenLongform}>返回当前制作步骤（不调用模型）</button>}
    <div className="analysis-tabs" role="tablist" aria-label="解析分类">
      {tabs.map(({ key, label, icon: Icon, count }, i) =>
        <button key={key} role="tab" id={id + key} aria-selected={activeTab === key} aria-controls={id + key + "-panel"}
          tabIndex={activeTab === key ? 0 : -1} className={activeTab === key ? "active" : ""} onClick={() => setActiveTab(key)}
          onKeyDown={e => {
            const next = { ArrowRight: (i + 1) % tabs.length, ArrowLeft: (i + tabs.length - 1) % tabs.length,
              Home: 0, End: tabs.length - 1 }[e.key];
            if (next === undefined) return;
            e.preventDefault();
            setActiveTab(tabs[next].key);
            document.getElementById(id + tabs[next].key)?.focus();
          }}>
          <Icon size={16}/>{label} {count}
        </button>)}
    </div>
    {tabs.map(({ key, label }) =>
      <div key={key} role="tabpanel" aria-labelledby={id + key} id={id + key + "-panel"} hidden={activeTab !== key} tabIndex={0}>
        {key !== "plot" ? <CandidateRows items={analysis[key]} label={label} {...notes}/> : <>
          <div className="plot-node-list">
            {analysis.plotNodes.slice((page - 1) * pageSize, page * pageSize).map(node =>
              <article className="plot-node" key={node.index}>
                <div className="plot-node-index">{node.index}</div>
                <div>
                  <div className="plot-node-title"><h3>{node.title}</h3>
                    <AddNote {...notes} snippet={`【章节摘录】${node.title} · ${node.opening}${node.closing && node.closing !== node.opening ? " … " + node.closing : ""}`}/>
                  </div>
                  <p><strong>开头</strong>{node.opening}</p>
                  {node.closing !== node.opening && <p><strong>结尾</strong>{node.closing}</p>}
                </div>
              </article>)}
          </div>
          <Pagination page={page} count={analysis.plotNodes.length} change={setPage}/>
        </>}
      </div>)}
  </section>;
}
