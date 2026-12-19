import { useEffect, useRef, useState } from "react";
import { advanceLongform, confirmLongformEpisode, confirmLongformOutline, getLongform,
  publishLongform, repairLongformSourceScope, reviseLongformEpisode, setupLongform, switchLongformToDirect, forkLongform, getLongformHistory, advanceCharacters, nextChapterBatch, reviewLongformEvidence } from "../lib/api";
import { LongformProgress, describeLongformStep, type ActiveLongformStep } from "./LongformProgress";
import { EvidenceReviewPanel } from "./EvidenceReviewPanel";
import { CharacterCatalogPanel } from "./CharacterCatalogPanel";
import { BatchAssetPanel } from "./BatchAssetPanel";
import type { EpisodeContinuity, LongformRun, LongformSettings, ScreenplayEpisode, SeriesOutline, StoryDigest } from "../types";

const phaseLabels: Record<LongformRun["phase"], string> = {
  analysis: "分章理解", bible: "汇总本批设定", outline: "编排本批分集",
  outline_review: "审阅本批规划", episodes: "批量生成剧本", batch_review: "整批剧本待确认", complete: "本批已确认",
};
const digestLabels: Record<Exclude<keyof StoryDigest, "summary">, string> = {
  characters: "核心人物摘要（不是完整人物表）", relationships: "人物关系", timeline: "关键事件与原文定位",
  openThreads: "伏笔与待解决事件", worldRules: "世界规则",
};
const continuityLabels: Record<Exclude<keyof EpisodeContinuity, "timeAndPlace">, string> = {
  characterStates: "人物位置、服装与伤势", relationships: "关系状态", knownInformation: "谁知道什么、哪些秘密尚未知晓",
  props: "道具持有人与去向", unresolvedThreads: "累计未解决伏笔",
};
const lines = (value: string) => value.split("\n").map((line) => line.trim()).filter(Boolean);

function OutlineReview({ run, busy, onConfirm, onDirty }: { run: LongformRun; busy: boolean; onDirty: (dirty: boolean) => void;
  onConfirm: (bible: StoryDigest, outline: SeriesOutline[], generate: boolean) => void }) {
  const [bible, setBible] = useState(run.bible!);
  const [outline, setOutline] = useState(run.outline);
  const [selected, setSelected] = useState(0);
  const item = outline[selected];
  const dirty = bible!==run.bible || outline!==run.outline;
  useEffect(() => {
    onDirty(dirty);
    return () => onDirty(false);
  }, [dirty, onDirty]);
  return <div className="longform-review" data-director-pending={dirty} data-director-edit={dirty}>
    <h3>第3步 · 修改并确认分集规划</h3>
    <p>这是 {outline.length} 集的故事安排，还不是剧本正文。可直接修改下方内容，可一次生成本批全部动作与对白，无需逐集确认。</p>
    <details><summary>可选：查看并修改本批故事设定与连续性</summary>
    <label>本批故事摘要<textarea aria-label="本批故事摘要" value={bible.summary} disabled={busy}
      onChange={(e) => setBible({ ...bible, summary: e.target.value })} /></label>
    <div className="longform-fields">
      {Object.entries(digestLabels).map(([key, label]) => <label key={key}>{label}（每行一项）
        <textarea aria-label={`${label}（每行一项）`} value={bible[key as keyof typeof digestLabels].join("\n")} disabled={busy}
          onChange={(e) => setBible({ ...bible, [key]: lines(e.target.value) })} /></label>)}
    </div>
    </details>
    <label>审阅分集<select aria-label="审阅总纲集数" value={selected} onChange={(e) => setSelected(Number(e.target.value))}>
      {outline.map((entry, index) => <option key={entry.episodeNumber} value={index}>第{entry.episodeNumber}集 · {entry.title}</option>)}
    </select></label>
    {item ? <div className="longform-fields">
      <p className="longform-wide">原文范围：{run.ranges[selected].sourceRange} · {run.ranges[selected].end - run.ranges[selected].start} 字符</p>
      {([ ["title", "集名"], ["objective", "本集目标"], ["conflict", "核心冲突"], ["turn", "关键转折"], ["hook", "集尾悬念"] ] as const)
        .map(([key, label]) => <label key={key}>{label}<textarea aria-label={label} value={item[key]} disabled={busy}
          onChange={(e) => setOutline(outline.map((entry, i) => i === selected ? { ...entry, [key]: e.target.value } : entry))} /></label>)}
    </div> : null}
    <div className="longform-actions"><button className="button primary" disabled={busy} onClick={() => onConfirm(bible, outline, true)}>采用此规划，一键生成本批全部{run.settings.episodeCount}集（消耗文本额度）</button>
      <button className="button secondary" disabled={busy} onClick={() => onConfirm(bible, outline, false)}>仅保存规划（不调用模型）</button></div>
  </div>;
}

function EpisodeReview({ item, busy, onConfirm, onSaveDraft, globalNumber, isLast, onDirty }: { onDirty: (dirty:boolean) => void; item: LongformRun["episodes"][number]; busy: boolean;
  globalNumber: number; isLast: boolean; onConfirm: (episode: ScreenplayEpisode, continuity: EpisodeContinuity) => void;
  onSaveDraft: (episode: ScreenplayEpisode, continuity: EpisodeContinuity) => void }) {
  const [episode, setEpisode] = useState(item.episode);
  const [continuity, setContinuity] = useState(item.continuity);
  const [editing, setEditing] = useState(false);
  useEffect(() => {
    onDirty(editing);
    return () => onDirty(false);
  }, [editing, onDirty]);
  const confirmLabel = isLast ? '确认这份末集草稿（可选，不调用模型）' : '仅确认当前单集（可选，不调用模型）';
  return <div className="longform-review" data-director-pending={editing} data-director-edit={editing}>
    <h3>第4步 · 第 {globalNumber} 集剧本：修改与确认</h3>
    <p>原文范围：{episode.sourceRange}。这里是可选的单集调整；不需要逐集确认，整批可连续生成并统一审阅。</p>
    <div className="episode-review-actions">
      {!editing ? <button className="button secondary" disabled={busy} onClick={() => setEditing(true)}>修改本集剧本</button> : <>
        <button className="button secondary" disabled={busy} onClick={() => { setEpisode(item.episode); setContinuity(item.continuity); setEditing(false); }}>取消修改</button>
        <button className="button secondary" disabled={busy} onClick={() => onSaveDraft(episode, continuity)}>保存修改，暂不确认（不调用模型）</button>
      </>}
      <button className="button primary" disabled={busy} onClick={() => onConfirm(episode, continuity)}>{editing ? "保存并确认本集剧本（不调用模型）" : confirmLabel}</button>
    </div>
    <p className="workflow-explanation">{editing ? "正在修改：可以编辑正文和集尾承接状态。保存修改不会确认，也不会自动生成下一集。" : "可选择修改本集；继续生成整批不要求先确认这一集。"}</p>
    <label>集名<input readOnly={!editing} value={episode.title} disabled={busy} onChange={(e) => setEpisode({ ...episode, title: e.target.value })} /></label>
    {episode.scenes.map((scene, i) => <fieldset key={scene.index} disabled={busy}>
      <legend>第{scene.index}场 · {scene.heading} · {scene.estimatedSeconds}秒</legend>
      {scene.beats.map((beat, j) => <label key={j}>{beat.kind === "action" ? "动作" : `${beat.speaker || "旁白"}：`}
        <textarea readOnly={!editing} aria-label={`第${scene.index}场第${j + 1}条正文`} value={beat.text} onChange={(e) => setEpisode({ ...episode, scenes: episode.scenes.map((s, si) =>
          si === i ? { ...s, beats: s.beats.map((b, bi) => bi === j ? { ...b, text: e.target.value } : b) } : s) })} />
        <small>原文依据：{beat.sourceRef} · {beat.origin === "suggestion" ? "建议补全，需核对" : "待人工核对"}</small>
      </label>)}
    </fieldset>)}
    <div className="longform-fields">
      <label>集尾状态<textarea readOnly={!editing} aria-label="集尾状态" value={episode.endingState} disabled={busy} onChange={(e) => setEpisode({ ...episode, endingState: e.target.value })} /></label>
      <label>集尾悬念<textarea readOnly={!editing} aria-label="集尾悬念" value={episode.hook} disabled={busy} onChange={(e) => setEpisode({ ...episode, hook: e.target.value })} /></label>
      <label>结束时的时间地点<textarea readOnly={!editing} aria-label="结束时的时间地点" value={continuity.timeAndPlace} disabled={busy}
        onChange={(e) => setContinuity({ ...continuity, timeAndPlace: e.target.value })} /></label>
      {Object.entries(continuityLabels).map(([key, label]) => <label key={key}>{label}（每行一项）
        <textarea readOnly={!editing} aria-label={`${label}（每行一项）`} value={continuity[key as keyof typeof continuityLabels].join("\n")} disabled={busy}
          onChange={(e) => setContinuity({ ...continuity, [key]: lines(e.target.value) })} /></label>)}
    </div>
    {episode.qualityNotes.length ? <p>待核对：{episode.qualityNotes.join("；")}</p> : null}
    <div className="episode-review-actions"><button className="button primary" disabled={busy} onClick={() => onConfirm(episode, continuity)}>{editing ? "保存并确认本集剧本（不调用模型）" : confirmLabel}</button></div>
  </div>;
}

export function LongformWorkspace({ director = false, projectId, sourceUpdatedAt, sourceChapterCount, screenplayApproved, onReviewScreenplay, blocked, blockedReason, onBusy, onPublished, onScopeChange }: {
  director?: boolean; projectId: string; sourceUpdatedAt: string; sourceChapterCount: number; screenplayApproved: boolean; onReviewScreenplay: () => void; blocked: boolean; blockedReason?: string; onScopeChange: (start: number) => void; onBusy: (busy: boolean) => void; onPublished: () => Promise<void>;
}) {
  const [run, setRun] = useState<LongformRun | null>(null);
  const initialSettings:LongformSettings = { sourceKind: "novel", generationMode: director ? "detailed" : "direct", episodeCount: sourceChapterCount === 1 ? 1 : 3, targetSeconds: 120, adaptationMode: "faithful", inputBudget: 120000, workflow: "chapter-batches", chaptersPerBatch: 10 };
  const [settings, setSettings] = useState<LongformSettings>(initialSettings);
  const [productionConfirmed, setProductionConfirmed] = useState(false);
  const [nextEpisodeCount, setNextEpisodeCount] = useState(3);
  useEffect(() => { if (run) onScopeChange(run.chapterStart ?? 1); }, [run?.chapterStart, run?.runId, onScopeChange]);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [draftDirty, setDraftDirty] = useState(false);
  const [reviewDirty, setReviewDirty] = useState(false);
  const [activeStep, setActiveStep] = useState<ActiveLongformStep | null>(null);
  const [pauseRequested, setPauseRequested] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const stop = useRef(false);
  const mounted = useRef(true);
  const [history, setHistory] = useState<Awaited<ReturnType<typeof getLongformHistory>> | null>(null);
  const [reviewNumber, setReviewNumber] = useState(1);
  useEffect(() => {
    mounted.current = true;
    stop.current = false;
    let active = true;
    setLoading(true);
    getLongform(projectId).then((saved) => {
      if (!active) return;
      setRun(saved);
      if (saved) setSettings({ ...saved.settings, workflow: saved.settings.workflow ?? "whole-book", chaptersPerBatch: saved.settings.chaptersPerBatch ?? 10 });
      else setSettings(initialSettings);
    }).catch((e: unknown) => { if (active) setError(e instanceof Error ? e.message : "长篇进度读取失败"); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; mounted.current = false; stop.current = true; };
  }, [projectId, sourceUpdatedAt]);
  const perform = async (action: () => Promise<LongformRun>) => {
    setBusy(true); onBusy(true); setError(null);
    try {
      const saved = await action();
      if (mounted.current) {
        setRun(saved);
        setSettings({ ...saved.settings, workflow: saved.settings.workflow ?? 'whole-book', chaptersPerBatch: saved.settings.chaptersPerBatch ?? 10 });
      }
    } catch (e: unknown) {
      if (mounted.current) setError(e instanceof Error ? e.message : "操作失败，已完成进度保留");
      // A rejected model result can still have been durably saved for local review.
      try {
        const saved = await getLongform(projectId);
        if (mounted.current) {
          setRun(saved);
          if (saved) setSettings({ ...saved.settings, workflow: saved.settings.workflow ?? 'whole-book', chaptersPerBatch: saved.settings.chaptersPerBatch ?? 10 });
        }
      } catch { /* preserve original error */ }
    } finally {
      if (mounted.current) { setBusy(false); onBusy(false); }
    }
  };
  const advance = async (initialize = false) => {
    if (!run && !initialize) return;
    stop.current = false;
    setPauseRequested(false);
    await perform(async () => {
      let saved = initialize && (!run || settingsDirty) ? await setupLongform(projectId, settings) : run;
      if (!saved) throw new Error('请先保存本批设置');
      if (mounted.current) setRun(saved);
      do {
        if (mounted.current) setActiveStep({ label: describeLongformStep(saved), startedAt: Date.now() });
        try { saved = await advanceLongform(projectId, saved); }
        finally { if (mounted.current) setActiveStep(null); }
        if (mounted.current) setRun(saved);
      } while (!stop.current && ["analysis", "bible", "outline"].includes(saved.phase) && (!saved.pendingReview || saved.pendingReview.assetsOnly || saved.pendingReview.deferred));
      return saved;
    });
  };
  const generateBatch = async (start?: () => Promise<LongformRun>) => {
    if ((!run && !start) || busy) return;
    stop.current = false; setPauseRequested(false);
    await perform(async () => {
      let saved = start ? await start() : run!;
      if (saved.phase !== 'episodes' && saved.phase !== 'complete' && saved.phase !== 'batch_review') throw new Error('请先完成本批分集规划');
      if (mounted.current) {
        setRun(saved);
        setSettings({ ...saved.settings, workflow: saved.settings.workflow ?? 'whole-book', chaptersPerBatch: saved.settings.chaptersPerBatch ?? 10 });
      }
      while (!stop.current && saved.phase === 'episodes' && saved.episodes.length < saved.settings.episodeCount) {
        if (mounted.current) setActiveStep({ label: describeLongformStep(saved), startedAt: Date.now() });
        try { saved = await advanceLongform(projectId, saved, true); }
        finally { if (mounted.current) setActiveStep(null); }
        if (mounted.current) setRun(saved);
      }
      if (!stop.current && saved.episodes.length === saved.settings.episodeCount && !saved.publishedAt) {
        if (mounted.current) setActiveStep({ label: '汇总整批剧本草稿（本地保存）', startedAt: Date.now() });
        try { saved = await publishLongform(projectId, saved, true); await onPublished(); }
        finally { if (mounted.current) setActiveStep(null); }
      }
      return saved;
    });
  };
  const needsReview = run?.pendingReview && !run.pendingReview.assetsOnly && !run.pendingReview.deferred ? run.pendingReview : null;
  const workspace = useRef<HTMLElement>(null);
  function showReview() {
    const panel = workspace.current?.querySelector<HTMLElement>('.evidence-review');
    panel?.focus({ preventScroll: true });
    panel?.scrollIntoView({ block: 'start' });
  }
  const unavailable = busy || loading || blocked || Boolean(run?.stale);
  const disabled = unavailable || reviewDirty;
  const queue = run?.reviewQueue ?? [];
  const reviewCount = queue.reduce((n, entry) => n + entry.characters + entry.assets, 0);
  const last = run?.episodes.at(-1);
  const direct = settings.generationMode === 'direct';
  const quickEntry = Boolean(!director && run && !run.publishedAt && run.settings.generationMode !== 'direct');
  const editableSettings = !run || (!run.publishedAt && !run.episodes.length && (run.chapterStart ?? 1) === 1 && (run.analyzedBatches === 0));
  const settingsDirty = Boolean(run && (['sourceKind', 'generationMode', 'episodeCount', 'targetSeconds', 'adaptationMode', 'inputBudget', 'workflow', 'chaptersPerBatch'] as const)
    .some((key) => settings[key] !== ({ ...run.settings, workflow: run.settings.workflow ?? 'whole-book', chaptersPerBatch: run.settings.chaptersPerBatch ?? 10 })[key]));
  const settingsEdited = !loading && editableSettings && (run ? settingsDirty :
    (Object.keys(initialSettings) as (keyof LongformSettings)[]).some(key=>settings[key] !== initialSettings[key]));
  const validSettings = Number.isInteger(settings.episodeCount) && settings.episodeCount >= 1 && settings.episodeCount <= 300
    && Number.isInteger(settings.chaptersPerBatch) && (settings.chaptersPerBatch ?? 0) >= 1 && (settings.chaptersPerBatch ?? 0) <= 30;
  const currentStep = direct || quickEntry ? (!run || quickEntry ? 2 : run.publishedAt ? 4 : 3) : !run ? 2 : !run.outlineApproved ? 3 : ['complete', 'batch_review'].includes(run.phase) ? 5 : 4;
  const nextAction = activeStep ? (pauseRequested ? '已收到暂停请求，当前步骤保存后停止。' : '当前步骤正在处理，完成后会保存结果并更新下方进度。') : !run ? (direct ? '设置本批集数与每集时长，点击一次生成整批剧本。' : '设定集数、时长和改编方式，分析原文后先审阅分集规划。')
    : quickEntry ? '点击“快捷继续当前批”，直接从当前范围正文出稿。原文、旧分析和已保存剧集都会保留，不必重新上传。'
    : reviewDirty ? '有未保存的依据修改，请先保存或撤销。'
    : needsReview?.importPreview && !needsReview.canNormalizeQuotes ? '本段已有回复，可先保存有依据的内容，疑点集中核对。'
    : needsReview?.suggestion ? '本段有一处引文需要确认。请对照下方原句，保存后即可继续。'
    : needsReview ? (needsReview.canNormalizeQuotes
      ? '已找到全部原文引文。点击下方「还原引文并保存本段」，无需重新分析。'
      : '请核对下方原文依据，已完成的进度会保留。')
    : ['analysis', 'bible', 'outline'].includes(run.phase) ? '继续理解当前批原文并生成分集规划；这一步尚不生成剧本正文。'
    : run.phase === 'outline_review' ? '检查并修改分集规划，确认后再生成剧本。'
    : run.phase === 'episodes' ? `一键生成本批剩余${run.settings.episodeCount - run.episodes.length}集；自动继承上一集状态，最后整批确认。`
    : !run.publishedAt ? '各集已确认，请汇总完整剧本，进入最终修改与确认。'
    : !screenplayApproved ? '本批剧本已生成，可直接统一确认进入分镜；AI复核与压缩可选。' : '剧本已确认，可以制作分镜和本批资产。';
  if (run?.sourceScopeIssue) return <section className="longform-workspace" aria-label="本批正文范围待修正">
    <h2>本批原文范围错误，需要重建</h2>
    <p role="alert">{run.sourceScopeIssue}</p>
    <p>旧任务选中的只有 {run.ranges.at(-1)!.end - run.ranges[0].start} 字符，不能作为本批剧本。原文、旧稿及素材均保留；修正范围不消耗模型额度。</p>
    <button className="button primary" disabled={busy || loading || blocked} onClick={() => {
      void perform(() => repairLongformSourceScope(projectId, run));
    }}>按正文重建本批（保留旧稿，不调用模型）</button>
    {error ? <p role="alert">{error}</p> : null}
  </section>;
  const panel = run?.pendingReview && <EvidenceReviewPanel
    key={run.pendingReview.reviewId + "-" + run.pendingReview.reviewVersion}
    review={run.pendingReview} disabled={unavailable || settingsEdited || draftDirty} onDirty={setReviewDirty}
    onSave={(characters, assets, defer) => {
      void perform(() => reviewLongformEvidence(projectId, run, run.pendingReview!, characters, assets, defer));
    }} />;
  return <section ref={workspace} className="longform-workspace" aria-label="长篇连续改编" data-director-edit={settingsEdited} data-director-pending={settingsEdited}>
    <header><div><h2>{director ? "编剧改编" : "当前批制作"}</h2><p>{director ? "先确定人物目标、冲突和每集转折，核对分集规划后再写对白和动作。" : "只处理当前约10章，完成后再开启下一批。原文只需导入一次。"}</p></div>
      <strong>{quickEntry ? '可以快捷出稿' : run ? phaseLabels[run.phase] : "先设置当前批"}</strong></header>
    {!director && <ol className="production-steps" aria-label="剧本制作顺序">
      {(direct || quickEntry ? ['原文已保存', '设置当前批', '一键生成整批剧本', '整批采用并进入分镜'] : ['原文已保存', '设置当前批', '分集规划', '批量生成剧本', '整批确认并进入分镜']).map((label, index) => <li key={label}
        aria-current={index + 1 === currentStep ? 'step' : undefined} className={index + 1 < currentStep ? 'done' : index + 1 === currentStep ? 'current' : ''}>
        <span>{index + 1 < currentStep ? '✓' : index + 1}</span><strong>{label}</strong></li>)}
    </ol>}
    <div className="workflow-next-action" role="status"><strong>现在做什么</strong><p>{nextAction}</p>
      {needsReview && !run?.stale && <button type="button" className="text-action" onClick={showReview}>核对{needsReview.chunk.title}的引文</button>}
    </div>
    {run?.repairedFromRunId ? <p role="status">已修正为正文范围：{run.ranges.at(-1)!.end - run.ranges[0].start} 字符 · {run.chapters.length} 章。目录未参与分集，旧稿保留在历史记录。</p> : null}
    {quickEntry ? <details><summary>查看旧分析进度（不影响快捷出稿）</summary>
      <LongformProgress run={run} active={activeStep} busy={busy} pauseRequested={pauseRequested} error={error} />
    </details> : <LongformProgress run={run} active={activeStep} busy={busy} pauseRequested={pauseRequested} error={error} />}
    {error ? <div className="service-alert" role="alert">{error}<button className="button secondary compact" disabled={busy || reviewDirty}
      onClick={() => { void perform(async () => { const saved = await getLongform(projectId); if (!saved) throw new Error("尚未建立任务"); return saved; }); }}>刷新进度</button>
      {run?.replyRecovery?.canReparse ? <button className="button secondary compact" disabled={disabled}
        onClick={() => { void perform(() => advanceLongform(projectId, run, run.settings.generationMode === 'direct', true)); }}>免费重读已保留回复</button> : null}
      {run?.replyRecovery ? <p>已保留本步模型正文 {run.replyRecovery.characters.toLocaleString()} 字符。{run.replyRecovery.canReparse ? "免费重读只处理本地回复，不会发起模型请求。" : ""}</p> : null}
    </div> : null}
    {blocked ? <p role="status">{blockedReason ?? "当前有保存或处理操作，请稍候再继续。"}</p> : null}
    {run?.stale ? <p className="analysis-stale">原文已改变。旧版理解与剧本仍保留，请建立新原文版本的任务。</p> : null}
    {needsReview ? panel : run?.pendingReview && <details className="review-queue">
      <summary>待核对清单 · {queue.length} 段 · {reviewCount} 条<span>可继续编剧</span></summary>
      <p>可在这里核对原文摘录。已确认的资产可以继续用于视频生成。</p>
      {draftDirty && <p role="status">请先保存分集或剧本修改，再核对引文。</p>}
      {queue.length > 1 && <label>选择待核对章节
        <select value={run.pendingReview.reviewId} disabled={disabled || settingsEdited || draftDirty}
          onChange={e => {
            const target = e.currentTarget.value;
            void perform(async () => {
              const next = await getLongform(projectId, target);
              if (!next || next.runId !== run.runId || next.revision !== run.revision)
                throw Error("进度已变更，请刷新后再核对。");
              return { ...run, pendingReview: next.pendingReview, reviewQueue: next.reviewQueue };
            });
          }}>
          {queue.map(entry => <option key={entry.reviewId} value={entry.reviewId}>
            第 {entry.index} 段 · {entry.title} · 人物 {entry.characters} · 资产 {entry.assets}
          </option>)}
        </select>
      </label>}
      {panel}
    </details>}
    <details className="batch-settings" open={editableSettings ? true : undefined}>
      <summary>2 · 本批设置{run ? `：第${run.chapterStart ?? 1}—${run.chapterEnd ?? run.chapters.length}章 · ${run.settings.episodeCount}集 · 每集${run.settings.targetSeconds}秒` : ''}</summary>
      <p>{sourceChapterCount ? <>当前处理第 {run?.chapterStart ?? 1}—{run?.chapterEnd ?? Math.min(settings.chaptersPerBatch ?? 10, sourceChapterCount)} 章或集。</> : "未发现明确分章，按全文处理。"}本批生成集数决定这部分原文改编成几集。</p>
      <div className="longform-config batch-main-settings">
        <label>原文类型<select aria-label="原文类型" value={settings.sourceKind ?? "novel"} disabled={loading || busy || !editableSettings}
          onChange={e => setSettings({...settings, sourceKind: e.target.value as LongformSettings["sourceKind"]})}>
          <option value="novel">小说 / 散文</option><option value="script">已有剧本 / 台词稿</option>
        </select></label>
        <label>出稿方式<select aria-label="出稿方式" value={quickEntry ? 'direct' : settings.generationMode ?? 'detailed'} disabled={loading || busy || !editableSettings || quickEntry}
          onChange={(e) => setSettings({ ...settings, generationMode: e.target.value as LongformSettings['generationMode'] })}>
          <option value="direct">快捷出稿 · 正文直接改编</option><option value="detailed">深度规划 · 先分析再出稿</option></select></label>
        <label>本批生成集数<input type="number" aria-label="本批生成集数" min={1} max={300} value={settings.episodeCount} disabled={loading || busy || !editableSettings}
          onChange={(e) => setSettings({ ...settings, episodeCount: Number(e.target.value) })} /></label>
        <label>每集时长<select value={settings.targetSeconds} disabled={loading || busy || !editableSettings} onChange={(e) => setSettings({ ...settings, targetSeconds: Number(e.target.value) as LongformSettings['targetSeconds'] })}>
          {[60, 90, 120, 180].map((n) => <option key={n} value={n}>{n} 秒</option>)}</select></label>
        <label>改编模式<select value={settings.adaptationMode} disabled={loading || busy || !editableSettings} onChange={(e) => setSettings({ ...settings, adaptationMode: e.target.value as LongformSettings['adaptationMode'] })}>
          <option value="faithful">忠实改编</option><option value="commercial">商业短剧强化</option></select></label>
      </div>
      <details><summary>高级设置：章数、模型输入容量与旧任务兼容</summary>
        <div className="longform-config">
          <label>制作方式<select value={settings.workflow ?? 'whole-book'} disabled={loading || busy || !editableSettings} onChange={(e) => setSettings({ ...settings, workflow: e.target.value as LongformSettings['workflow'] })}>
            <option value="chapter-batches">按章节分批制作</option><option value="whole-book">全书规划（兼容旧任务）</option></select></label>
          <label>每批章数<input type="number" min={1} max={30} value={settings.chaptersPerBatch ?? 10} disabled={loading || busy || !editableSettings}
            onChange={(e) => setSettings({ ...settings, chaptersPerBatch: Number(e.target.value) })} /></label>
          <label>单集原文预算<select value={settings.inputBudget} disabled={loading || busy || !editableSettings} onChange={(e) => setSettings({ ...settings, inputBudget: Number(e.target.value) })}>
            {[24000, 60000, 120000, 240000].map((n) => <option key={n} value={n}>{n.toLocaleString()} 字符</option>)}</select></label>
        </div><small>按文本服务容量选择输入预算，并预留设定与输出空间。</small>
      </details>
      {settingsEdited && <button className="button secondary compact" disabled={busy} onClick={()=>{
        setSettings(run ? {...run.settings, workflow:run.settings.workflow ?? "whole-book",
          chaptersPerBatch:run.settings.chaptersPerBatch ?? 10} : initialSettings);
      }}>撤销本批设置修改</button>}
      {!editableSettings ? <p>本批已有处理进度，设置已锁定，避免覆盖当前任务。原设置与所有已完成内容均保留。</p> : null}
    </details>
    {(direct && (!run || (editableSettings && settingsDirty))) || quickEntry ? <div className="longform-actions">
      <button className="button primary" disabled={disabled || !validSettings}
        onClick={() => { void generateBatch(() => !run || (editableSettings && settingsDirty)
          ? setupLongform(projectId, { ...settings, generationMode: 'direct' }) : switchLongformToDirect(projectId, run)); }}>
        {quickEntry ? '快捷继续当前批（保留旧稿，消耗文本额度）' : `一键生成本批全部${settings.episodeCount}集（消耗文本额度）`}</button>
      <p>直接读取当前批正文，小组连续出稿并保存。不必先做摘要、人物索引或分集规划；完成后整批查看、修改和采用。</p>
    </div> : null}
    {!direct && (!run || ['analysis', 'bible', 'outline'].includes(run.phase)) ? <details className="workflow-maintenance" open={director || undefined}>
      <summary>{director ? "分集规划与故事设定" : "可选：继续深度分析与规划（消耗文本额度）"}</summary><div className="longform-actions">
      {needsReview ? <button type="button" className="button secondary" onClick={showReview}>先核对{needsReview.chunk.title}，保存后继续</button>
        : <button className="button primary" disabled={disabled || !validSettings}
        onClick={() => { void advance(true); }}>{run && run.analyzedBatches > 0 ? '继续分析并生成分集规划（消耗文本额度）' : '开始分析并生成分集规划（消耗文本额度）'}</button>}
      {editableSettings ? <button className="button secondary" disabled={busy || loading || blocked || reviewDirty || !validSettings || Boolean(run && !settingsDirty)}
        onClick={() => { void perform(() => setupLongform(projectId, settings)); }}>仅保存本批设置（不调用模型）</button> : null}
      {busy ? <button className="button secondary" onClick={() => { stop.current = true; setPauseRequested(true); }}>{pauseRequested ? "已请求暂停，等待本步保存" : "暂停（本步完成后生效）"}</button> : null}
    </div></details> : null}
    {run?.stale ? <button className="button secondary" disabled={busy || loading || blocked} onClick={() => { void perform(() => setupLongform(projectId, settings)); }}>从新原文建立独立任务（保留旧稿，不调用模型）</button> : null}
    {run ? <>
      <div className="workflow-progress"><p>当前范围：第 {run.chapterStart ?? 1}—{run.chapterEnd ?? run.chapters.length} 章 / 全书 {run.totalSourceChapters ?? run.chapters.length} 章；已发布前批 {run.episodeOffset ?? 0} 集。</p>
      <p role="status">{run.settings.generationMode === 'direct' ? '快捷出稿 · ' : `原文理解 ${run.analyzedBatches}/${run.batches.length} 段 · 分集规划 ${run.outline.length}/${run.settings.episodeCount} 集 · `}剧本正文 {run.episodes.length}/{run.settings.episodeCount} 集 · {run.batchGeneration && run.phase !== "complete" ? "等待最后整批确认" : `已确认 ${run.episodes.filter((entry) => entry.approved).length} 集`}</p></div>
      {run.phase === "outline_review" && run.bible ? <details open={director || undefined}><summary>{director ? "审阅并修改分集规划" : "可选：查看和采用旧分集规划"}</summary><OutlineReview onDirty={setDraftDirty} key={`${run.runId}-${run.revision}`} run={run} busy={disabled}
        onConfirm={(bible, outline, generate) => { if (generate) void generateBatch(() => confirmLongformOutline(projectId, run, bible, outline)); else void perform(() => confirmLongformOutline(projectId, run, bible, outline)); }} /></details> : null}
      {run.phase === "episodes" && !quickEntry && !(editableSettings && settingsDirty) ? <div className="longform-actions"><h3>一键生成整批剧本</h3>
        <button className="button primary" disabled={disabled} onClick={() => { void generateBatch(); }}>{run.episodes.length === run.settings.episodeCount
          ? '汇总整批剧本草稿（不调用模型）'
          : run.episodes.length ? `继续生成本批剩余${run.settings.episodeCount - run.episodes.length}集（消耗文本额度）` : `一键生成本批全部${run.settings.episodeCount}集（消耗文本额度）`}</button>
        {busy ? <button className="button secondary" onClick={() => { stop.current = true; setPauseRequested(true); }}>{pauseRequested ? '已请求暂停，等待本步保存' : '暂停（本步完成后生效）'}</button> : null}
        <small>点击一次连续生成本批全部剧本，自动承接上集状态。每集保存后继续，无需逐集确认；失败时保留已完成内容。</small></div> : null}
      {run.phase === "episodes" && last ? <details><summary>单集查看与调整（可选，不影响批量继续）</summary>
        <EpisodeReview onDirty={setDraftDirty} key={`${run.runId}-${run.revision}`} item={last} busy={disabled} globalNumber={(run.episodeOffset ?? 0) + last.episode.episodeNumber} isLast={last.episode.episodeNumber === run.settings.episodeCount}
          onSaveDraft={(episode, continuity) => { void perform(() => confirmLongformEpisode(projectId, run, episode, continuity, false)); }}
          onConfirm={(episode, continuity) => { void perform(() => confirmLongformEpisode(projectId, run, episode, continuity)); }} /></details> : null}
      <details><summary>查看人物明细与原文依据</summary><CharacterCatalogPanel projectId={projectId} run={run} /></details>
      {(run.characterBatches ?? 0) < run.analyzedBatches ? <div className="longform-actions"><p>旧版已理解内容尚缺逐批人物明细，可以补齐，不丢原进度。</p>
        <button className="button secondary" disabled={disabled || Boolean(needsReview)} onClick={() => { void perform(() => advanceCharacters(projectId, run)); }}>补充一批人物明细（消耗文本额度）</button></div> : null}
      <details><summary>查看章节与理解摘要（{run.chapters.length} 段）</summary>
        <div className="longform-batches">{run.batches.map((batch) => <details key={batch.index}>
          <summary>第{batch.index}批 · {batch.title} · {batch.end - batch.start}字符 · {batch.summary ? "已理解" : "待处理"}</summary>
          <p>{batch.summary ?? "尚未调用模型理解这批原文。"}</p></details>)}</div></details>
      <details className="workflow-maintenance"><summary>历史记录与已确认剧集修订（可选）</summary>
      {run.outlineApproved ? <div className="longform-actions"><button className="button secondary" disabled={disabled}
        onClick={() => { void perform(() => forkLongform(projectId, run)); }}>新建本批规划修订版（保留草稿）</button></div> : null}
      <details><summary>历史版本与旧稿</summary><button className="button secondary" disabled={busy} onClick={() => {
        setError(null); void getLongformHistory(projectId).then(setHistory).catch((e: unknown) => setError(e instanceof Error ? e.message : "历史读取失败"));
      }}>读取历史（不调用模型）</button>
        {history?.map((version) => <details key={version.runId}><summary>{new Date(version.updatedAt).toLocaleString()} · {version.settings.episodeCount} 集 · 已存 {version.episodes.length} 集</summary>
          {version.episodes.map((entry) => <details key={entry.episode.episodeNumber}><summary>第{entry.episode.episodeNumber}集 · {entry.episode.title}</summary>
            {entry.episode.scenes.map((scene) => <div key={scene.index}><strong>{scene.heading}</strong>{scene.beats.map((beat, i) => <p key={i}>{beat.speaker ? `${beat.speaker}：` : ""}{beat.text}</p>)}</div>)}
            <p>承接状态：{entry.continuity.timeAndPlace}；{entry.continuity.characterStates.join("；")}；{entry.continuity.unresolvedThreads.join("；")}</p>
          </details>)}
          <small>另保留 {version.revisions.length} 次修订快照。</small>
          {version.archivedEpisodes.map((episode, index) => <details key={`${episode.episodeNumber}-${index}`}>
            <summary>修订前旧稿 · 第{episode.episodeNumber}集 · {episode.title}</summary>
            {episode.scenes.map((scene) => <div key={scene.index}><strong>{scene.heading}</strong>
              {scene.beats.map((beat, i) => <p key={i}>{beat.speaker ? `${beat.speaker}：` : ""}{beat.text}</p>)}</div>)}
          </details>)}
        </details>)}
      </details>
      {run.episodes.length ? <details><summary>已保存剧集与修订</summary>
        <label>选择剧集<select value={reviewNumber} onChange={(e) => setReviewNumber(Number(e.target.value))}>
          {run.episodes.map((entry) => <option key={entry.episode.episodeNumber} value={entry.episode.episodeNumber}>第{entry.episode.episodeNumber}集 · {entry.episode.title}</option>)}</select></label>
        <p>从选中集重开时，该集及后续草稿将保留为历史；后续需要重新生成并确认，避免沿用旧状态。</p>
        <button className="button secondary" disabled={disabled} onClick={() => { void perform(() => reviseLongformEpisode(projectId, run, reviewNumber)); }}>从第 {reviewNumber} 集重开（保留旧稿，不调用模型）</button>
      </details> : null}
      </details>
      {run.phase === "complete" ? <div className="longform-actions"><h3>第5步 · 汇总完整剧本并最终确认</h3>
        <p>{run.batchReviewPending ? "本批草稿已生成，尚未确认。请在下方统一审阅后进入分镜。" : "本批已确认，可在下方查看完整剧本。"}</p>
        <button className="button primary" disabled={disabled || Boolean(run.publishedAt)} onClick={() => { void perform(async () => {
          const saved = await publishLongform(projectId, run); await onPublished(); return saved;
        }); }}>{run.publishedAt ? "已汇总到逐场剧本" : "汇总完整剧本，进入最终确认（不调用模型）"}</button>
      </div> : null}
      {run.publishedAt ? <div className="longform-actions"><button className="button primary" disabled={busy} onClick={onReviewScreenplay}>查看完整剧本与确认按钮</button></div> : null}
      {run.publishedAt && screenplayApproved ? <BatchAssetPanel key={run.runId} projectId={projectId} run={run} busy={disabled} onUpdate={(action) => { void perform(action); }} /> : null}
      {run.phase === "complete" && run.publishedAt && screenplayApproved && run.settings.workflow === "chapter-batches" ? <div className="longform-review">
        <h3>本批制作完成后继续</h3><p>原有角色、场景、道具及图片版本会保留；下一批只分析后续章节。请先完成本批资产选择、分镜与视频制作。</p>
        <label>下一批生成集数<input type="number" min={1} max={300} value={nextEpisodeCount} disabled={busy} onChange={(e) => setNextEpisodeCount(Number(e.target.value))} /></label>
        <label><input type="checkbox" checked={productionConfirmed} disabled={busy} onChange={(e) => setProductionConfirmed(e.target.checked)} />我已完成当前批制作，确认开启后续章节</label>
        <button className="button primary" disabled={disabled || !productionConfirmed || (run.chapterEnd ?? 0) >= (run.totalSourceChapters ?? 0)} onClick={() => {
          void perform(async () => { const next = await nextChapterBatch(projectId, run, nextEpisodeCount, productionConfirmed); setProductionConfirmed(false); return next; });
        }}>开启下一批（不调用模型）</button>
      </div> : null}
    </> : null}
  </section>;
}
