import { ArrowLeft, BrainCircuit, Check, FileText, FileUp, Save, ScrollText, WandSparkles } from "lucide-react";
import { useDeferredValue, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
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
import { importManuscript, previewManuscript } from "../lib/api";
import { countCharacters, manuscriptEncodings, manuscriptName } from "../lib/sourceText";
import { LongformWorkspace } from "./LongformWorkspace";
import { ScreenplayPanel } from "./ScreenplayPanel";
import { ScriptPlanPanel } from "./ScriptPlanPanel";
import { StoryAnalysisPanel } from "./StoryAnalysisPanel";

interface SourceEditorProps {
  directorStep?: 0 | 1;
  directorNote?: string;
  onScopeEdit?: () => void;
  onAddNote?: (snippet: string) => void;
  project?: Project;
  onBack: () => void;
  onCreateProject: () => void;
  onAdvanceToStoryboard: (approvedVersion:string) => Promise<void>;
}

function validPreviewStart(start = 1, count = 1) {
  return Number.isInteger(start) && start >= 1 && start <= count ? start : 1;
}

function formatCount(value: number) {
  return new Intl.NumberFormat("zh-CN").format(value);
}

export function SourceEditor({
  directorStep, directorNote, onAddNote, onScopeEdit,
  project,
  onBack,
  onCreateProject,
  onAdvanceToStoryboard,
}: SourceEditorProps) {
  const resultHeading = useRef<HTMLHeadingElement>(null);
  const sourceError = useRef<HTMLDivElement>(null);
  const sourceSummary = useRef<HTMLElement>(null);
  const revealAfterParse = useRef(false);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const longformRef = useRef<HTMLDivElement>(null);
  const screenplayRef = useRef<HTMLDivElement>(null);
  const [sourceExpanded, setSourceExpanded] = useState(false);
  const [analysisChapterStart, setAnalysisChapterStart] = useState(1);
  const [title, setTitle] = useState(project?.name ?? "");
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
  const [importing, setImporting] = useState(false);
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
  const currentCharCount = useMemo(() => countCharacters(deferredContent), [deferredContent]);
  const [encoding, setEncoding] = useState("auto");
  const reading = useRef<AbortController | null>(null);
  const [preview, setPreview] = useState<{content: string; count: number} | null>(null);
  const chapters = savedSource?.content === content ? savedSource.chapterCount
    : preview?.content === content ? preview.count : null;
  useEffect(() => {
    if (!deferredContent || deferredContent === savedSource?.content || deferredContent.length > 500000) {
      setPreview(null);
      return;
    }
    const abort = new AbortController();
    const timer = window.setTimeout(() => {
      previewManuscript(deferredContent, abort.signal).then(value => {
        if (!abort.signal.aborted) setPreview({content: deferredContent, count: value.chapterCount});
      }).catch(() => { if (!abort.signal.aborted) setPreview(null); });
    }, 450);
    return () => { window.clearTimeout(timer); abort.abort(); };
  }, [deferredContent, savedSource?.content]);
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
    setImporting(false);
    setImportEncoding(null);
    setEncoding("auto");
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
        setSourceExpanded(directorStep === 0 || !source);
        if (directorStep === 0) setAnalysisChapterStart(validPreviewStart(savedAnalysis?.coverage?.chapterStart, source?.chapterCount));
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
      reading.current?.abort();
      batchRefineProject.current = null;
    };
  }, [project?.id]);

  // A repeated parse can return the same revision. Only reveal a result in
  // response to the user's action, never when loading a saved project.
  useLayoutEffect(() => {
    if (!revealAfterParse.current || analyzing) return;
    revealAfterParse.current = false;
    reveal(error ? sourceError.current : resultHeading.current);
  }, [analyzing, analysis, error]);

  function reveal(target: HTMLElement | null) {
    target?.focus({ preventScroll: true });
    target?.scrollIntoView({ block: "start" });
  }

  function reviewSource() {
    setSourceExpanded(true);
    requestAnimationFrame(() => reveal(sourceSummary.current));
  }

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
  const maxChapter = savedSource?.chapterCount || 1;
  const savedStart = validPreviewStart(analysis?.coverage?.chapterStart, maxChapter);
  const scopeDirty = directorStep === 0 && analysisChapterStart !== savedStart;
  const invalidStart = !Number.isInteger(analysisChapterStart) || analysisChapterStart < 1 || analysisChapterStart > maxChapter;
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
    if (hasChanges && !window.confirm("导入将替换尚未保存的原文和标题。继续导入吗？")) {
      event.target.value = "";
      return;
    }
    const controller = new AbortController();
    reading.current = controller;
    setImporting(true);
    setError(null);
    try {
      if (file.size > 40 * 1024 * 1024) throw new Error("文件超过 40 MB，请按卷拆分。");
      const result = await importManuscript(file, encoding, controller.signal);
      if (controller.signal.aborted) return;
      setSourceExpanded(true);
      setImportEncoding(result.encoding);
      setTitle(manuscriptName(file.name));
      setContent(result.text);
      setAnalysisChapterStart(1);
    } catch (error: unknown) {
      if (!controller.signal.aborted) setError(error instanceof Error ? error.message : "无法读取文件，请检查格式或切换编码。");
    } finally {
      event.target.value = "";
      if (reading.current === controller) {
        reading.current = null;
        setImporting(false);
      }
    }
  };

  const save = async () => {
    if (!title.trim() || !content.trim()) return;
    setSaving(true);
    setError(null);
    try {
      const source = await saveProjectSource(project.id, title.trim(), content, savedSource?.updatedAt ?? "");
      setSavedSource(source);
      if (directorStep === 0) setAnalysisChapterStart(start => validPreviewStart(start, source.chapterCount));
      setTitle(source.title);
      setContent(source.content);
      setSourceExpanded(directorStep === 0);
      return source;
    } catch (saveError: unknown) {
      setError(saveError instanceof Error ? saveError.message : "原文保存失败");
    } finally {
      setSaving(false);
    }
  };

  const runAnalysis = async () => {
    if (loading || importing || saving || analyzing) return;
    revealAfterParse.current = directorStep === 0;
    setAnalyzing(true);
    setError(null);
    try {
      const source = hasChanges ? await save() : savedSource;
      if (!source) return;
      onScopeEdit?.();
      setAnalysis(await analyzeProject(project.id, {
        startChapter: validPreviewStart(analysisChapterStart, source.chapterCount), chapterCount: 10,
        expectedSourceUpdatedAt: source.updatedAt,
        expectedAnalysisUpdatedAt: analysis?.updatedAt ?? "",
      }));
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
    if (!savedSource || hasChanges || !scriptPlan || scriptPlanStale || writing || approvingScreenplay) return;
    if (screenplayRef.current?.querySelector('[data-director-edit="true"]')) {
      setError("请先保存或取消当前剧本修改。");
      return;
    }
    setGeneratingScreenplay(true);
    setError(null);
    try {
      setScreenplay(await generateScreenplay(project.id, screenplay?.updatedAt ?? "", {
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
    if (hasChanges || longformBusy || longformRef.current?.querySelector('[data-director-edit="true"]')) {
      throw new Error("请先保存或撤销原文和本批修改，并等待处理完成后再确认剧本。");
    }
    setApprovingScreenplay(true);
    setError(null);
    try {
      const approved=await approveScreenplay(project.id, { acceptCurrentDraft: true, expectedUpdatedAt: screenplay.updatedAt });
      setScreenplay(approved);
      await onAdvanceToStoryboard(approved.updatedAt);
    } catch (approveError: unknown) {
      const error = approveError instanceof Error ? approveError : new Error("逐场剧本确认失败");
      setError(error.message);
      throw error;
    } finally {
      setApprovingScreenplay(false);
    }
  };

  const refineEpisode = async (episodeNumber: number) => {
    if (!screenplay) return;
    setRefiningEpisode(episodeNumber);
    setError(null);
    try {
      setScreenplay(await refineScreenplayEpisode(project.id, episodeNumber, screenplay.updatedAt));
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
      let version=screenplay.updatedAt;
      for (const [index, number] of targets.entries()) {
        if (batchRefineProject.current !== project.id) return;
        setRefiningEpisode(number);
        const saved = await refineScreenplayEpisode(project.id, number, version);
        version=saved.updatedAt;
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
<div ref={longformRef} key="batch-production" inert={approvingScreenplay || savingScreenplay || generatingScreenplay || refiningEpisode!==null}>{savedSource ? <LongformWorkspace director={directorStep===1} key={project.id} projectId={project.id} sourceUpdatedAt={savedSource.updatedAt} sourceChapterCount={savedSource.chapterCount}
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
<div key="batch-screenplay" ref={screenplayRef} className="workflow-final-script" inert={generatingScreenplay || generatingPlan || longformBusy}>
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

  const scriptPanels = screenplay && !screenplay.sourceScopeIssue && screenplay.status === "draft" && !screenplayStale
    ? [screenplaySection, productionSection] : [productionSection, screenplaySection];
  const writing = saving || importing || analyzing || longformBusy || savingScreenplay || generatingPlan
    || generatingScreenplay || refiningEpisode !== null || batchRefining;
  const pending = hasChanges || loading || writing;
  const chapterLabel = !content ? "待导入" : chapters == null ? "保存时核对" : chapters ? chapters + " 章 / 集" : "全文处理";
  if (directorStep === 1) return <main data-director-view={screenplay?.updatedAt ?? ""} className="source-editor-page" data-director-pending={pending} data-director-edit={!loading && hasChanges} data-director-busy={writing || approvingScreenplay}>
    {error && <div className="service-alert source-alert" role="alert">{error}</div>}
    {loading ? <p>正在读取剧本…</p> : scriptPanels}
  </main>;
  return (
    <main data-director-view={analysis?.updatedAt ?? ""} className="source-editor-page"
      data-edit-label={scopeDirty?"章节范围":"原文与标题"} data-director-scope-dirty={scopeDirty} data-director-pending={pending || scopeDirty} data-director-edit={!loading && (hasChanges || scopeDirty)} data-director-busy={writing || approvingScreenplay}>
      <header className="source-heading">
        <div>
          <button className="source-back" type="button" onClick={onBack}>
            <ArrowLeft size={16} /> 返回首页
          </button>
          <h1>{directorStep === 0 ? "导入小说或剧本" : "原文与剧本"}</h1>
          <p>{project.name} · 按步骤制作当前批，完成后再继续后续章节</p>
        </div>
        <div className="source-actions">
          <input
            ref={fileInputRef}
            className="visually-hidden" aria-label="选择原文文件" tabIndex={-1}
            type="file"
            onChange={importFile}
          />
          <button className="button secondary" type="button" disabled={loading || writing || approvingScreenplay} onClick={() => fileInputRef.current?.click()}>
            <FileUp size={17} /> {importing ? "正在本机读取…" : "导入文件"}
          </button>
          <button
            className="button primary"
            type="button"
            disabled={loading || writing || approvingScreenplay || !hasChanges || !title.trim() || !content.trim() || saving}
            onClick={save}
          >
            {saving ? <Save size={17} /> : <Check size={17} />}
            {saving ? "正在保存…" : hasChanges || !savedSource ? "保存原文" : "已保存"}
          </button>
        </div>
      </header>

      {error ? <div ref={sourceError} tabIndex={-1} className="service-alert source-alert" role="alert">{error}</div> : null}

      <details className="source-input-section" open={sourceExpanded} onToggle={(event) => setSourceExpanded(event.currentTarget.open)}>
        <summary ref={sourceSummary}><strong>1 · 导入并保存原文</strong><span>{content ? <>{hasChanges ? "未保存" : "已保存"} · {formatCount(currentCharCount)} 字符 · {chapterLabel}</> : "导入文件或粘贴小说、剧本"}</span></summary>
        <div className="source-layout">
        <section className="source-document" aria-label="原文编辑器">
          <label className="source-title-field">
            <span>原文标题</span>
            <input value={title} onChange={(event) => setTitle(event.target.value)} disabled={loading || writing || approvingScreenplay} />
          </label>
          <textarea
            className="source-textarea"
            aria-label="原文内容"
            value={content}
            onChange={(event) => {setContent(event.target.value); setAnalysisChapterStart(1); setImportEncoding(null);}}
            disabled={loading || writing || approvingScreenplay}
            placeholder={loading ? "正在加载原文…" : "可以直接粘贴小说、剧本或字幕。没有章节标题时，按全文处理。"}
            spellCheck={false}
          />
        </section>

        <aside className="source-inspector">
          <h2>文本概览</h2>
          <details className="manuscript-options">
            <summary>文件格式与编码</summary>
            <p>可导入纯文本、Markdown、字幕、DOCX、ODT、EPUB、HTML、FDX、XLSX 和 CSV。Mac 还支持 DOC、RTF、PDF、图片识字。单文件最多 40 MB、2000 万字符。</p>
            <label>纯文本编码
              <select value={encoding} disabled={writing} onChange={e => setEncoding(e.target.value)}>
                {manuscriptEncodings.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
              </select>
            </label>
            <p>出现乱码时，切换编码后重新导入。内容只在本机读取，检查后再保存。</p>
          </details>
          {importEncoding ? <small role="status">已按 {importEncoding} 读取，请检查原文预览后保存。</small> : null}
          {content.length > 60000 ? <p>长篇已保留完整原文。从第2步继续制作当前批。后续章节会保留在原文中。</p> : null}
          <div className="source-stat">
            <span>字符数</span>
            <strong>{formatCount(currentCharCount)}</strong>
          </div>
          <div className="source-stat">
            <span>识别章节</span>
            <strong>{chapterLabel}</strong>
          </div>
          <div className="source-stat">
            <span>保存状态</span>
            <strong className={hasChanges ? "status-pending" : "status-saved"}>
              {hasChanges ? "有未保存修改" : savedSource ? "已保存到本机" : "尚未保存"}
            </strong>
          </div>
          {directorStep === 0 ? <div className="dr-parse">
            <label>预览从第 <input type="number" aria-label="预览起始章节" min={1} max={maxChapter}
              disabled={!savedSource || hasChanges || writing || loading} aria-invalid={invalidStart}
              value={analysisChapterStart || ""} onChange={e => {setAnalysisChapterStart(Number(e.target.value)); onScopeEdit?.();}}/> 章开始</label>
            <p aria-live="polite">{hasChanges ? "确认稿件后即可保存并在本机解析，不消耗额度。" : invalidStart ? `请输入 1 至 ${maxChapter} 之间的整数。`
              : scopeDirty && analysis ? "更换范围并解析后，需重新确认后续步骤。已有剧本和制作批次会保留。"
              : "本机每次预览最多 10 章。制作范围在编剧页设置。"}</p>
            <div className="longform-actions">
              <button className="button primary" disabled={loading || writing || !title.trim() || !content.trim() || (!hasChanges && invalidStart)} onClick={runAnalysis}>
                <BrainCircuit size={18}/>{analyzing ? "解析中…" : hasChanges ? "保存并解析原文" : "解析原文"}</button>
              {analysis && !pending && !analysisStale && !scopeDirty && !error &&
                <button type="button" className="text-action" onClick={() => reveal(resultHeading.current)}>查看解析结果</button>}
              {scopeDirty && <button className="button secondary compact" disabled={writing} onClick={()=>{setAnalysisChapterStart(savedStart); onScopeEdit?.();}}>恢复原范围</button>}
            </div>
          </div> : <><details className="source-check-tools"><summary>可选：检查章节识别（不生成剧本）</summary><div className="source-next-step">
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
            onClick={() => { setSourceExpanded(false); longformRef.current?.scrollIntoView({ behavior: "smooth", block: "start" }); }}>继续第2步：制作当前批</button></>}
        </aside>
      </div>
      </details>

      {directorStep === 0 ? (analysis && <StoryAnalysisPanel key={analysis.updatedAt} analysis={analysis} stale={analysisStale || hasChanges || scopeDirty}
        headingRef={resultHeading} onReviewSource={reviewSource} showComplete={!error && !pending && !scopeDirty && !analysisStale}
        directorNote={directorNote} onAddNote={pending || scopeDirty || analysisStale ? undefined : onAddNote}/>) : <>
      {scriptPanels}
      <details className="workflow-reference"><summary>可选参考：原文章节检查结果（不是剧本）</summary>
        {analysis ? <StoryAnalysisPanel key={analysis.updatedAt} analysis={analysis} stale={analysisStale} onOpenLongform={() => longformRef.current?.scrollIntoView({ behavior: "smooth", block: "start" })} />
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
      </>}
    </main>
  );
}
