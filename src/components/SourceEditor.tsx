import { ArrowLeft, BrainCircuit, Check, FileText, FileUp, Save, ScrollText, WandSparkles } from "lucide-react";
import { useDeferredValue, useEffect, useMemo, useRef, useState } from "react";
import {
  analyzeProject,
  approveScreenplay,
  generateScreenplay,
  generateScriptPlan,
  getProjectAnalysis,
  getProjectSource,
  getScreenplay,
  getScriptPlan,
  refineScreenplayEpisode,
  saveScreenplay,
  saveProjectSource,
} from "../lib/api";
import type {
  Project,
  Screenplay,
  ScreenplayMode,
  ScriptPlan,
  SourceDocument,
  StoryAnalysis,
} from "../types";
import { countChapters, decodeSourceText } from "../lib/sourceText";
import { LongformWorkspace } from "./LongformWorkspace";
import { ScreenplayPanel } from "./ScreenplayPanel";
import { ScriptPlanPanel } from "./ScriptPlanPanel";
import { StoryAnalysisPanel } from "./StoryAnalysisPanel";

interface SourceEditorProps {
  project?: Project;
  onBack: () => void;
  onCreateProject: () => void;
  onAdvanceToStoryboard: () => Promise<void>;
}

function formatCount(value: number) {
  return new Intl.NumberFormat("zh-CN").format(value);
}

export function SourceEditor({
  project,
  onBack,
  onCreateProject,
  onAdvanceToStoryboard,
}: SourceEditorProps) {
  const fileInputRef = useRef<HTMLInputElement>(null);
  const longformRef = useRef<HTMLDivElement>(null);
  const screenplayRef = useRef<HTMLDivElement>(null);
  const [sourceExpanded, setSourceExpanded] = useState(false);
  const [analysisChapterStart, setAnalysisChapterStart] = useState(1);
  const [title, setTitle] = useState("");
  const [content, setContent] = useState("");
  const [savedSource, setSavedSource] = useState<SourceDocument | null>(null);
  const [analysis, setAnalysis] = useState<StoryAnalysis | null>(null);
  const [scriptPlan, setScriptPlan] = useState<ScriptPlan | null>(null);
  const [screenplay, setScreenplay] = useState<Screenplay | null>(null);
  const [screenplayMode, setScreenplayMode] = useState<ScreenplayMode>("faithful");
  const [targetSeconds, setTargetSeconds] = useState<60 | 90 | 120 | 180>(120);
  const [episodeCount, setEpisodeCount] = useState(3);
  const [loading, setLoading] = useState(Boolean(project));
  const [saving, setSaving] = useState(false);
  const [analyzing, setAnalyzing] = useState(false);
  const [generatingPlan, setGeneratingPlan] = useState(false);
  const [generatingScreenplay, setGeneratingScreenplay] = useState(false);
  const [savingScreenplay, setSavingScreenplay] = useState(false);
  const [approvingScreenplay, setApprovingScreenplay] = useState(false);
  const [refiningEpisode, setRefiningEpisode] = useState<number | null>(null);
  const [batchRefining, setBatchRefining] = useState(false);
  const [batchRefineProgress, setBatchRefineProgress] = useState({ done: 0, total: 0 });
  const batchRefineProject = useRef<string | null>(null);
  const [longformBusy, setLongformBusy] = useState(false);
  const [importEncoding, setImportEncoding] = useState<string | null>(null);
  const deferredContent = useDeferredValue(content);
  const currentChapterCount = useMemo(() => countChapters(deferredContent), [deferredContent]);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!project) {
      setTitle("");
      setContent("");
      setSavedSource(null);
      setAnalysis(null);
      setScriptPlan(null);
      setScreenplay(null);
      return;
    }

    let active = true;
    batchRefineProject.current = project.id;
    setBatchRefining(false);
    setRefiningEpisode(null);
    setLoading(true);
    setError(null);
    Promise.all([
      getProjectSource(project.id),
      getProjectAnalysis(project.id),
      getScriptPlan(project.id),
      getScreenplay(project.id),
    ])
      .then(([source, savedAnalysis, savedScriptPlan, savedScreenplay]) => {
        if (!active) return;
        setSavedSource(source);
        setSourceExpanded(!source);
        setAnalysis(savedAnalysis);
        setScriptPlan(savedScriptPlan);
        setScreenplay(savedScreenplay);
        if (savedScreenplay) {
          setScreenplayMode(savedScreenplay.adaptationMode);
          setTargetSeconds(savedScreenplay.targetSeconds as 60 | 90 | 120 | 180);
          setEpisodeCount(savedScreenplay.episodeCount);
        }
        setTitle(source?.title ?? project.name);
        setContent(source?.content ?? "");
      })
      .catch((loadError: unknown) => {
        if (!active) return;
        setError(loadError instanceof Error ? loadError.message : "原文加载失败");
      })
      .finally(() => {
        if (active) setLoading(false);
      });

    return () => {
      active = false;
      batchRefineProject.current = null;
    };
  }, [project]);

  if (!project) {
    return (
      <main className="source-empty">
        <ScrollText size={34} strokeWidth={1.5} />
        <h1>请先创建一个视频项目</h1>
        <p>原文会保存在对应项目中，之后可继续生成剧本和分镜。</p>
        <button className="button primary" type="button" onClick={onCreateProject}>
          新建项目
        </button>
      </main>
    );
  }

  const hasChanges = title !== (savedSource?.title ?? project.name) || content !== (savedSource?.content ?? "");
  const currentCharCount = content.length;
  const analysisStale = Boolean(
    analysis && savedSource && (analysis.sourceUpdatedAt !== savedSource.updatedAt || Boolean(analysis.coverage && analysis.coverage.chapterStart !== analysisChapterStart)),
  );
  const scriptPlanStale = Boolean(
    scriptPlan && savedSource && scriptPlan.sourceUpdatedAt !== savedSource.updatedAt,
  );
  const screenplayStale = Boolean(
    screenplay
      && savedSource
      && (
        screenplay.sourceUpdatedAt !== savedSource.updatedAt
        || screenplay.planUpdatedAt !== scriptPlan?.updatedAt
      ),
  );

  const importFile = async (event: React.ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    if (!file) return;
    setError(null);
    try {
      if (file.size > 40 * 1024 * 1024) throw new Error("TXT 文件超过40MB，请按卷拆成独立项目或精简重复内容");
      const { text, encoding } = decodeSourceText(await file.arrayBuffer());
      if (Array.from(text).length > 20_000_000) throw new Error("整本原文超过2000万字符，请按卷拆分");
      setSourceExpanded(true);
      setImportEncoding(encoding);
      setTitle(file.name.replace(/\.txt$/i, ""));
      setContent(text);
    } catch (error: unknown) {
      setError(error instanceof Error ? error.message : "无法读取文件，请使用 UTF-8、GB18030/GBK 或带 BOM 的 UTF-16 TXT。");
    } finally {
      event.target.value = "";
    }
  };

  const save = async () => {
    if (!title.trim() || !content.trim()) return;
    setSaving(true);
    setError(null);
    try {
      const source = await saveProjectSource(project.id, title.trim(), content);
      setSavedSource(source);
      setTitle(source.title);
      setContent(source.content);
      setSourceExpanded(false);
    } catch (saveError: unknown) {
      setError(saveError instanceof Error ? saveError.message : "原文保存失败");
    } finally {
      setSaving(false);
    }
  };

  const runAnalysis = async () => {
    if (!savedSource || hasChanges) return;
    setAnalyzing(true);
    setError(null);
    try {
      setAnalysis(await analyzeProject(project.id, { startChapter: analysisChapterStart, chapterCount: 10 }));
    } catch (analysisError: unknown) {
      setError(analysisError instanceof Error ? analysisError.message : "结构分析失败");
    } finally {
      setAnalyzing(false);
    }
  };

  const runScriptPlan = async () => {
    if (!savedSource || hasChanges) return;
    setGeneratingPlan(true);
    setError(null);
    try {
      setScriptPlan(await generateScriptPlan(project.id));
    } catch (planError: unknown) {
      setError(planError instanceof Error ? planError.message : "AI 剧本策划生成失败");
    } finally {
      setGeneratingPlan(false);
    }
  };

  const runScreenplay = async () => {
    if (!savedSource || hasChanges || !scriptPlan || scriptPlanStale) return;
    setGeneratingScreenplay(true);
    setError(null);
    try {
      setScreenplay(await generateScreenplay(project.id, {
        adaptationMode: screenplayMode,
        targetSeconds,
        episodeCount,
      }));
    } catch (screenplayError: unknown) {
      setError(screenplayError instanceof Error ? screenplayError.message : "逐场剧本生成失败");
    } finally {
      setGeneratingScreenplay(false);
    }
  };

  const saveScreenplayDraft = async (draft: Screenplay) => {
    setSavingScreenplay(true);
    setError(null);
    try {
      setScreenplay(await saveScreenplay(project.id, draft));
    } catch (saveError: unknown) {
      const error = saveError instanceof Error ? saveError : new Error("逐场剧本保存失败");
      setError(error.message);
      throw error;
    } finally {
      setSavingScreenplay(false);
    }
  };

  const approveCurrentScreenplay = async () => {
    if (!screenplay) return;
    setApprovingScreenplay(true);
    setError(null);
    try {
      setScreenplay(await approveScreenplay(project.id, { acceptCurrentDraft: true, expectedUpdatedAt: screenplay.updatedAt }));
      await onAdvanceToStoryboard();
    } catch (approveError: unknown) {
      const error = approveError instanceof Error ? approveError : new Error("逐场剧本确认失败");
      setError(error.message);
      throw error;
    } finally {
      setApprovingScreenplay(false);
    }
  };

  const refineEpisode = async (episodeNumber: number) => {
    setRefiningEpisode(episodeNumber);
    setError(null);
    try {
      setScreenplay(await refineScreenplayEpisode(project.id, episodeNumber));
    } catch (refineError: unknown) {
      const error = refineError instanceof Error ? refineError : new Error("单集 AI 定稿失败");
      setError(error.message);
      throw error;
    } finally {
      setRefiningEpisode(null);
    }
  };

  const refineBatch = async () => {
    if (!screenplay || batchRefining || refiningEpisode !== null) return;
    const targets = screenplay.episodes.filter((entry) => entry.fidelityStatus !== 'passed'
      || Math.abs(entry.estimatedSeconds - entry.targetSeconds) > 10).map((entry) => entry.episodeNumber);
    batchRefineProject.current = project.id;
    setBatchRefining(true); setBatchRefineProgress({ done: 0, total: targets.length }); setError(null);
    try {
      for (const [index, number] of targets.entries()) {
        if (batchRefineProject.current !== project.id) return;
        setRefiningEpisode(number);
        const saved = await refineScreenplayEpisode(project.id, number);
        if (batchRefineProject.current !== project.id) return;
        setScreenplay(saved); setBatchRefineProgress({ done: index + 1, total: targets.length });
      }
    } catch (e: unknown) {
      if (batchRefineProject.current === project.id) setError(e instanceof Error ? e.message : '整批复核中断，已完成结果保留');
      throw e;
    } finally {
      if (batchRefineProject.current === project.id) { setBatchRefining(false); setRefiningEpisode(null); }
    }
  };

  const productionSection = (
<div ref={longformRef} key="batch-production">{savedSource ? <LongformWorkspace key={project.id} projectId={project.id} sourceUpdatedAt={savedSource.updatedAt} sourceChapterCount={savedSource.chapterCount}
        screenplayApproved={screenplay?.status === "approved" && !screenplayStale}
        onReviewScreenplay={() => screenplayRef.current?.scrollIntoView({ behavior: "smooth", block: "start" })}
        blocked={hasChanges || generatingPlan || generatingScreenplay || saving || analyzing || refiningEpisode !== null || savingScreenplay || approvingScreenplay}
        blockedReason={hasChanges ? "原文有未保存修改，请先保存后继续。" : batchRefining ? "正在批量复核本批剧本，已完成结果会逐项保存。" : "当前有保存或处理操作，请稍候再继续。"}
        onScopeChange={setAnalysisChapterStart} onBusy={setLongformBusy} onPublished={async () => {
          const [plan, screenplay] = await Promise.all([getScriptPlan(project.id), getScreenplay(project.id)]);
          setScriptPlan(plan); setScreenplay(screenplay);
          requestAnimationFrame(() => screenplayRef.current?.scrollIntoView({ behavior: "smooth", block: "start" }));
        }} /> : null}
      {!savedSource ? <p className="workflow-empty">保存原文后，第2步会在这里显示当前批制作设置。</p> : null}
      </div>
  );
  const ScriptContainer = screenplay?.sourceScopeIssue ? "details" : "div";
  const screenplaySection = (
<div key="batch-screenplay" ref={screenplayRef} className="workflow-final-script">
      {screenplay ? (
        <ScriptContainer className={screenplay.sourceScopeIssue ? "workflow-reference" : undefined}>
        {screenplay.sourceScopeIssue ? <summary>错误旧稿（保留供查阅，不用于制作）</summary> : null}
        <ScreenplayPanel
          key={screenplay.updatedAt}
          screenplay={screenplay}
          stale={screenplayStale}
          saving={savingScreenplay}
          approving={approvingScreenplay}
          refiningEpisode={refiningEpisode}
          batchRefining={batchRefining} batchRefineProgress={batchRefineProgress} onRefineBatch={refineBatch}
          onSave={saveScreenplayDraft}
          onApprove={approveCurrentScreenplay}
          onRefineEpisode={refineEpisode}
        />
        </ScriptContainer>
      ) : <section className="workflow-empty" aria-label="剧本正文提示"><h2>剧本正文与确认</h2>
        <p>尚未汇总完整剧本。按上方流程一键生成本批全部剧本；完成后，这里会显示完整剧本及“编辑剧本”“确认并进入分镜”按钮。</p>
      </section>}
      </div>
  );

  return (
    <main className="source-editor-page">
      <header className="source-heading">
        <div>
          <button className="source-back" type="button" onClick={onBack}>
            <ArrowLeft size={16} /> 返回创作空间
          </button>
          <h1>原文与剧本</h1>
          <p>{project.name} · 按步骤制作当前批，完成后再继续后续章节</p>
        </div>
        <div className="source-actions">
          <input
            ref={fileInputRef}
            className="visually-hidden"
            type="file"
            accept=".txt,text/plain"
            onChange={importFile}
          />
          <button className="button secondary" type="button" disabled={loading || longformBusy} onClick={() => fileInputRef.current?.click()}>
            <FileUp size={17} /> 导入 TXT
          </button>
          <button
            className="button primary"
            type="button"
            disabled={loading || longformBusy || !hasChanges || !title.trim() || !content.trim() || saving}
            onClick={save}
          >
            {saving ? <Save size={17} /> : <Check size={17} />}
            {saving ? "正在保存…" : hasChanges || !savedSource ? "保存原文" : "已保存"}
          </button>
        </div>
      </header>

      {error ? <div className="service-alert source-alert" role="alert">{error}</div> : null}

      <details className="source-input-section" open={sourceExpanded} onToggle={(event) => setSourceExpanded(event.currentTarget.open)}>
        <summary><strong>1 · 导入并保存原文</strong><span>{savedSource ? `已保存 · ${formatCount(savedSource.charCount)} 字符 · ${savedSource.chapterCount} 章` : "请先导入 TXT 或粘贴原文"}{hasChanges ? " · 有未保存修改" : ""}</span></summary>
        <div className="source-layout">
        <section className="source-document" aria-label="原文编辑器">
          <label className="source-title-field">
            <span>原文标题</span>
            <input value={title} onChange={(event) => setTitle(event.target.value)} disabled={loading || longformBusy} />
          </label>
          <textarea
            className="source-textarea"
            aria-label="原文内容"
            value={content}
            onChange={(event) => setContent(event.target.value)}
            disabled={loading || longformBusy}
            placeholder={loading ? "正在加载原文…" : "导入 TXT 文件，或在这里粘贴小说原文。"}
            spellCheck={false}
          />
        </section>

        <aside className="source-inspector">
          <h2>文本概览</h2>
          {importEncoding ? <small role="status">已按 {importEncoding} 读取，请检查原文预览后保存。</small> : null}
          {content.length > 60000 ? <p>长篇已保留完整原文。从第2步继续制作当前批。后续章节会保留在原文中。</p> : null}
          <div className="source-stat">
            <span>字符数</span>
            <strong>{formatCount(currentCharCount)}</strong>
          </div>
          <div className="source-stat">
            <span>识别章节</span>
            <strong>{savedSource && !hasChanges ? savedSource.chapterCount : currentChapterCount} 章</strong>
          </div>
          <div className="source-stat">
            <span>保存状态</span>
            <strong className={hasChanges ? "status-pending" : "status-saved"}>
              {hasChanges ? "有未保存修改" : savedSource ? "已保存到本机" : "尚未保存"}
            </strong>
          </div>
          <details className="source-check-tools"><summary>可选：检查章节识别（不生成剧本）</summary><div className="source-next-step">
            <BrainCircuit size={19} />
            <div>
              <strong>当前批章节范围检查</strong>
              <p>这里只查看章节标题与开头、结尾摘录，可以跳过，不影响下一步。</p>
              <p>当前批从第 {analysisChapterStart} 章开始。</p>
              <button
                className="analysis-run-button"
                type="button"
                disabled={!savedSource || hasChanges || analyzing || longformBusy}
                onClick={runAnalysis}
              >
                {analyzing ? "正在建立索引…" : "检查章节识别（不调用模型）"}
              </button>
            </div>
          </div>
          </details>
          <button className="button primary" type="button" disabled={!savedSource || hasChanges || longformBusy}
            onClick={() => { setSourceExpanded(false); longformRef.current?.scrollIntoView({ behavior: "smooth", block: "start" }); }}>继续第2步：制作当前批</button>
        </aside>
      </div>
      </details>

      {screenplay && !screenplay.sourceScopeIssue && screenplay.status === "draft" && !screenplayStale
        ? [screenplaySection, productionSection] : [productionSection, screenplaySection]}
      <details className="workflow-reference"><summary>可选参考：原文章节检查结果（不是剧本）</summary>
        {analysis ? <StoryAnalysisPanel analysis={analysis} stale={analysisStale} onOpenLongform={() => longformRef.current?.scrollIntoView({ behavior: "smooth", block: "start" })} />
          : <p>尚未运行本地章节检查。此检查可以跳过，直接使用上方当前批制作流程。</p>}
      </details>
      <details className="workflow-reference legacy-workflow"><summary>旧版短篇入口（独立旧流程，仅适用于6万字符以内）</summary>
        <p>这里保留旧版短篇功能与已有结果。上方按章节制作流程不需要点击这些按钮。</p>
        <div className="legacy-workflow-grid">          <div className="source-next-step script-generation-step">
            <WandSparkles size={19} />
            <div>
              <strong>短篇 AI 剧本策划</strong>
              <p>把已保存原文发送给配置的文本模型，生成人物关系、场次和改编建议。</p>
              <button
                className="analysis-run-button"
                type="button"
                disabled={!savedSource || hasChanges || generatingPlan || longformBusy || content.length > 60000}
                onClick={runScriptPlan}
              >
                {generatingPlan ? "正在生成，请稍候…" : scriptPlan ? "重新生成策划" : "生成剧本策划"}
              </button>
            </div>
          </div>
          <div className="source-next-step screenplay-generation-step">
            <FileText size={19} />
            <div>
              <strong>逐场剧本</strong>
              <p>按所选模式和时长生成完整场景、动作、对白、原文依据与连续性记录。</p>
              <div className="screenplay-config-grid">
                <label>
                  <span>改编模式</span>
                  <select
                    value={screenplayMode}
                    onChange={(event) => setScreenplayMode(event.target.value as ScreenplayMode)}
                  >
                    <option value="faithful">忠实改编</option>
                    <option value="commercial">商业短剧强化</option>
                  </select>
                </label>
                <label>
                  <span>单集时长</span>
                  <select
                    value={targetSeconds}
                    onChange={(event) => setTargetSeconds(Number(event.target.value) as 60 | 90 | 120 | 180)}
                  >
                    <option value={60}>60 秒</option>
                    <option value={90}>90 秒</option>
                    <option value={120}>120 秒</option>
                    <option value={180}>180 秒</option>
                  </select>
                </label>
                <label>
                  <span>分集数量</span>
                  <select value={episodeCount} onChange={(event) => setEpisodeCount(Number(event.target.value))}>
                    {[1, 2, 3, 4, 5].map((value) => <option value={value} key={value}>{value} 集</option>)}
                  </select>
                </label>
              </div>
              <button
                className="analysis-run-button"
                type="button"
                disabled={!savedSource || hasChanges || !scriptPlan || scriptPlanStale || generatingScreenplay || longformBusy || content.length > 60000}
                onClick={runScreenplay}
              >
                {generatingScreenplay ? "正在生成完整剧本…" : screenplay ? "重新生成逐场剧本" : "生成逐场剧本"}
              </button>
              {error ? <p role="alert">{error}</p> : null}
              {!scriptPlan || scriptPlanStale ? <small>请先生成与当前原文一致的 AI 剧本策划。</small> : null}
            </div>
          </div>
</div>
        {scriptPlan ? <details><summary>查看已保存的旧版策划</summary><ScriptPlanPanel plan={scriptPlan} stale={scriptPlanStale} /></details> : null}
      </details>
    </main>
  );
}
