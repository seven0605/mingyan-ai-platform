import {
  ArrowLeft,
  Check,
  CircleAlert,
  Cloud,
  CloudOff,
  ExternalLink,
  Film,
  Image as ImageIcon,
  ListVideo,
  LoaderCircle,
  Play,
  RefreshCw,
  Save,
  ShieldCheck,
} from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import {
  confirmVideoProductionPlan,
  getAssetTunnelStatus,
  getVideoProductionPlan,
  getProjectTasks,
  retryProjectTask,
  previewApi, queueVideoProductionPlan,
  startAssetTunnel,
  stopAssetTunnel,
} from "../lib/api";
import { latestVideoBatch } from "../lib/videoBatchProgress";
import { VideoBatchProgress } from "./VideoBatchProgress";
import type {
  AssetTunnelStatus,
  Project,
  ProjectTask,
  VideoProductionPlan,
  VideoProductionPlanItem,
} from "../types";

interface VideoWorkspaceProps {
  project: Project | null;
  onBack: () => void;
  onOpenAssets: () => void;
  onOpenApiSettings: () => void;
  onOpenTasks: () => void;
  onPlanReady: () => Promise<void>;
  videoModelConfigured: boolean;
  activeVideoBackend: "api" | "comfyui";
}

const KIND_LABEL = { character: "角色", scene: "场景", prop: "道具" } as const;
const VIDEO_REQUEST_SECONDS = 30;

function selectedItemsInOrder(items: VideoProductionPlanItem[], selectedIds: string[]) {
  const selected = new Set(selectedIds);
  return items
    .filter((item) => selected.has(item.id))
    .sort((left, right) => (
      left.episodeNumber - right.episodeNumber || left.groupIndex - right.groupIndex
    ));
}

function h3SelectionIssue(items: VideoProductionPlanItem[], selectedIds: string[]) {
  const selected = selectedItemsInOrder(items, selectedIds);
  if (selected.length < 2) return null;
  const ordered = [...items].sort((left, right) => left.episodeNumber - right.episodeNumber || left.groupIndex - right.groupIndex);
  if (selected.some((item, index) => index > 0 && ordered.indexOf(item) !== ordered.indexOf(selected[index - 1]) + 1)) {
    return "请选择连续镜头组，跨集时会自动接续下一集。";
  }
  return null;
}

function h3SequenceLabel(items: VideoProductionPlanItem[], selectedIds: string[]) {
  const selected = selectedItemsInOrder(items, selectedIds);
  if (!selected.length) return "尚未选择镜头组";
  const first = selected[0], last = selected[selected.length - 1];
  return first.episodeNumber === last.episodeNumber
    ? `第 ${first.episodeNumber} 集 · 第 ${first.groupIndex}—${last.groupIndex} 组`
    : `第 ${first.episodeNumber}—${last.episodeNumber} 集 · 共 ${selected.length} 组`;
}

function countVideoRequests(
  items: VideoProductionPlanItem[],
  selectedIds: string[],
  activeVideoBackend: "api" | "comfyui",
) {
  if (activeVideoBackend === "comfyui") return selectedIds.length;
  const selected = new Set(selectedIds);
  let count = 0;
  let batchSeconds = 0;
  let previous: VideoProductionPlanItem | null = null;

  for (const item of items) {
    if (!selected.has(item.id)) continue;
    const canAppend = previous
      && item.episodeNumber === previous.episodeNumber
      && item.groupIndex === previous.groupIndex + 1
      && item.aspectRatio === previous.aspectRatio
      && item.targetModel === previous.targetModel
      && batchSeconds + item.durationSeconds <= VIDEO_REQUEST_SECONDS;
    if (canAppend) {
      batchSeconds += item.durationSeconds;
    } else {
      count += 1;
      batchSeconds = item.durationSeconds;
    }
    previous = item;
  }
  return count;
}

export function VideoWorkspace({
  project,
  onBack,
  onOpenAssets,
  onOpenApiSettings,
  onOpenTasks,
  onPlanReady,
  videoModelConfigured,
  activeVideoBackend,
}: VideoWorkspaceProps) {
  const [tasks, setTasks] = useState<ProjectTask[]>([]);
  const [retrying, setRetrying] = useState(false);
  const [plan, setPlan] = useState<VideoProductionPlan | null>(null);
  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [referenceImageIds, setReferenceImageIds] = useState<Record<string, Record<string, string>>>({});
  const [activeId, setActiveId] = useState<string | null>(null);
  const [tunnel, setTunnel] = useState<AssetTunnelStatus | null>(null);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [tunnelBusy, setTunnelBusy] = useState(false);
  const [queueing, setQueueing] = useState(false);
  const [dirty, setDirty] = useState(false);
  const [manualSelection, setManualSelection] = useState(false);
  const submitting = useRef(false);
  const [error, setError] = useState<string | null>(null);
  const projectId = project?.id;

  const loadPlan = useCallback(async () => {
    if (!projectId) return;
    setLoading(true);
    setError(null);
    try {
      const [result, tunnelResult, taskResult] = await Promise.all([
        getVideoProductionPlan(projectId),
        getAssetTunnelStatus(),
        getProjectTasks(projectId),
      ]);
      setTasks(taskResult);
      setPlan(result);
      setTunnel(tunnelResult);
      setSelectedIds(result.batchItemIds);
      setManualSelection(false);
      setReferenceImageIds(result.current ? result.referenceImageIds : {});
      setDirty(false);
      setActiveId((current) => (
        current && result.items.some((item) => item.id === current)
          ? current
          : result.items[0]?.id ?? null
      ));
    } catch (loadError) {
      setError(loadError instanceof Error ? loadError.message : "视频生产预检读取失败");
    } finally {
      setLoading(false);
    }
  }, [projectId]);

  useEffect(() => {
    if (!projectId) {
      setLoading(false);
      return;
    }
    void loadPlan();
  }, [loadPlan, projectId]);

  const hasActiveTasks = tasks.some((task) => task.type === "video" && (task.status === "queued" || task.status === "running"));
  useEffect(() => {
    if (!projectId || !hasActiveTasks) return;
    let active = true;
    const timer = window.setInterval(() => {
      void getProjectTasks(projectId).then((result) => { if (active) setTasks(result); }).catch(() => {});
    }, 2000);
    return () => { active = false; window.clearInterval(timer); };
  }, [projectId, hasActiveTasks]);

  const retryBatch = async (task: ProjectTask) => {
    if (!projectId || submitting.current) return;
    submitting.current = true;
    setRetrying(true); setError(null);
    try {
      await retryProjectTask(projectId, task.id);
      setTasks(await getProjectTasks(projectId));
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "队列继续失败");
    } finally { submitting.current = false; setRetrying(false); }
  };

  const heldBatch = latestVideoBatch(tasks)?.items.find((task) => task.holdReason);
  const continuation = plan?.continuation;
  const continuationItems = plan?.items.filter((item) => continuation?.remainingItemIds.includes(item.id)) ?? [];
  const continuationIssue = continuationItems.flatMap((item) => [
    ...item.blockingReasons,
    ...item.assetReferences.filter((ref) => ref.requiresStateSelection && !referenceImageIds[item.id]?.[ref.assetId]).map((ref) => `${ref.name} 需要选择状态图`),
  ]).filter((value,index,all) => all.indexOf(value) === index).join("；");
  const activeItem = plan?.items.find((item) => item.id === activeId) ?? null;
  const readyItems = plan?.items.filter((item) => item.ready) ?? [];
  const isComfyVideo = activeVideoBackend === "comfyui";
  const blockedCount = (plan?.items.length ?? 0) - readyItems.length;
  const [quote, setQuote] = useState<Awaited<ReturnType<typeof previewApi>>>(null);
  const [quoteError, setQuoteError] = useState("");
  useEffect(() => {
    let valid=true;
    setQuote(null); setQuoteError("");
    if (projectId && !isComfyVideo && selectedIds.length) {
      void previewApi(projectId,selectedIds,referenceImageIds).then(value=>{if(valid)setQuote(value);})
        .catch(e=>{if(valid)setQuoteError(e.message);});
    }
    return ()=>{valid=false;};
  },[projectId,isComfyVideo,selectedIds,referenceImageIds,plan]);
  const price = quote ? quote.clips.reduce((n,c)=>n+c.priceFen,0)/100 : 0;
  const quoteSummary = quote ? `${quote.template} · ${quote.clips.length} 条 · 共 ${quote.clips.reduce((n,c)=>n+c.seconds,0)} 秒 · 预计 ¥${price.toFixed(2)}（按账号实际费率结算）` : "";
  const activeClip = quote?.clips.find(c=>c.ids.includes(activeId ?? ""));
  const requestCount = quote?.clips.length ?? countVideoRequests(
    plan?.items ?? [],
    selectedIds,
    activeVideoBackend,
  );
  const missingStateSelection = plan?.items.some((item) => selectedIds.includes(item.id) && item.assetReferences.some((reference) =>
    reference.requiresStateSelection && !referenceImageIds[item.id]?.[reference.assetId]));
  const selectedItems = plan?.items.filter((item) => selectedIds.includes(item.id)) ?? [];
  const selectedBlocked = selectedItems.filter((item) => !item.ready);
  const selectionIssue = (!manualSelection && plan?.batchIssue) || (missingStateSelection
    ? "本批存在多个状态版本，请为选中的镜头组明确选择参考图。"
    : isComfyVideo ? h3SelectionIssue(plan?.items ?? [], selectedIds) : null);
  const sequenceLabel = h3SequenceLabel(plan?.items ?? [], selectedIds);
  const testItems = [...(plan?.items ?? [])].filter((item) => plan?.batchItemIds.includes(item.id))
    .sort((a,b) => a.episodeNumber-b.episodeNumber || a.groupIndex-b.groupIndex).slice(0,isComfyVideo ? 2 : 1);
  const testSeconds = testItems.reduce((sum,item) => sum+item.durationSeconds,0);
  const testIssue = plan?.batchIssue || testItems.some((item) => !item.ready || item.assetReferences.some((ref) => ref.requiresStateSelection && !referenceImageIds[item.id]?.[ref.assetId]));
  const planReady = Boolean(
    plan?.current && !dirty && selectedIds.length && !selectionIssue,
  );

  const toggleItem = (item: VideoProductionPlanItem) => {
    if (!item.ready) return;
    setDirty(true);
    setManualSelection(true);
    setSelectedIds((current) => (
      current.includes(item.id)
        ? current.filter((id) => id !== item.id)
        : [...current, item.id]
    ));
  };

  const savePlan = async () => {
    if (!project || !plan || !selectedIds.length || selectionIssue) return;
    setSaving(true);
    setError(null);
    try {
      const selectedReferenceImageIds = Object.fromEntries(
        plan.items
          .filter((item) => selectedIds.includes(item.id))
          .map((item) => [
            item.id,
            Object.fromEntries(item.assetReferences.map((reference) => [
              reference.assetId,
              referenceImageIds[item.id]?.[reference.assetId] ?? (reference.requiresStateSelection ? "" : reference.imageId),
            ])),
          ]),
      );
      const saved = await confirmVideoProductionPlan(
        project.id,
        selectedIds,
        selectedReferenceImageIds,
      );
      setPlan(saved);
      setSelectedIds(saved.selectedItemIds);
      setReferenceImageIds(saved.referenceImageIds);
      setDirty(false);
      await onPlanReady();
    } catch (saveError) {
      setError(saveError instanceof Error ? saveError.message : "视频生产清单保存失败");
    } finally {
      setSaving(false);
    }
  };

  const selectReferenceImage = (itemId: string, assetId: string, imageId: string) => {
    setReferenceImageIds((current) => ({
      ...current,
      [itemId]: {
        ...current[itemId],
        [assetId]: imageId,
      },
    }));
    setDirty(true);
  };

  const changeTunnel = async (start: boolean) => {
    if (!project) return;
    setTunnelBusy(true);
    setError(null);
    try {
      setTunnel(
        start
          ? await startAssetTunnel(project.id)
          : await stopAssetTunnel(project.id),
      );
    } catch (tunnelError) {
      setError(tunnelError instanceof Error ? tunnelError.message : "临时素材通道操作失败");
    } finally {
      setTunnelBusy(false);
    }
  };

  const queueVideos = async (testClipCount: 0 | 1 | 2 = 0, continueEpisode = false) => {
    if (!project || !plan || submitting.current) return;
    if (continueEpisode && !continuation) return;
    if (!continueEpisode && !testClipCount && plan.batchSubmitted && !dirty && !manualSelection && !heldBatch) { onOpenTasks(); return; }
    submitting.current = true;
    setQueueing(true);
    setError(null);
    try {
      const selected = new Set(continueEpisode ? continuation!.remainingItemIds : testClipCount ? testItems.slice(0,testClipCount).map((item) => item.id) : selectedIds);
      await queueVideoProductionPlan(project.id, {
        autoPrepare: true,
        replaceRejectedBatch: continueEpisode ? undefined : heldBatch?.batchId,
        testClipCount,
        autoExport: true,
        continuation: continueEpisode ? { sourceBatchId: continuation!.sourceBatchId, sourceFingerprint: continuation!.sourceFingerprint, acceptSourceClips: true } : undefined,
        storyboardUpdatedAt: plan.storyboardUpdatedAt,
        assetLibraryUpdatedAt: plan.assetLibraryUpdatedAt,
        itemIds: !continueEpisode && !testClipCount && manualSelection && !heldBatch ? selectedIds : undefined,
        referenceImageIds: Object.fromEntries(Object.entries(referenceImageIds).filter(([id]) => selected.has(id))),
      });
      onOpenTasks();
    } catch (queueError) {
      setError(queueError instanceof Error ? queueError.message : "视频任务提交失败");
    } finally {
      submitting.current = false;
      setQueueing(false);
    }
  };

  if (!project) {
    return (
      <main className="source-empty">
        <Film size={30} />
        <h1>还没有可制作视频的项目</h1>
        <p>先返回创作空间选择项目。</p>
        <button className="button secondary" type="button" onClick={onBack}>返回创作空间</button>
      </main>
    );
  }

  return (
    <main className="video-page">
      <header className="video-page-heading">
        <div>
          <button className="source-back" type="button" onClick={onBack}>
            <ArrowLeft size={16} /> 返回创作空间
          </button>
          <h1>视频生产工作台</h1>
          <p>{project.name} · 分镜组、资产参考与视频提示词生产预检</p>
        </div>
        <div className="video-plan-status current">
          <ShieldCheck size={17} /> 已有主图自动沿用 · 无需另存清单
        </div>
      </header>

      {error ? <div className="source-alert">{error}</div> : null}
      {selectionIssue ? <div className="video-stale-warning" role="alert">{selectionIssue}</div> : null}

      {loading ? (
        <section className="video-loading"><LoaderCircle className="spinning" size={24} /> 正在整理视频生产资料…</section>
      ) : !plan ? (
        <section className="video-gate">
          <CircleAlert size={28} />
          <div><h2>暂时无法建立视频生产清单</h2><p>请先完成分镜和一致性资产。</p></div>
          <button className="button primary" type="button" onClick={onOpenAssets}>返回资产工作台</button>
        </section>
      ) : (
        <>
          {plan.confirmedAt && !plan.current ? (
            <div className="video-stale-warning" role="alert">
              分镜或资产已更新，生成时会自动保存最新版本。
            </div>
          ) : null}

          <VideoBatchProgress tasks={tasks} busy={retrying} onRetry={(task) => void retryBatch(task)} onOpenTasks={onOpenTasks} />
          {continuation ? <section className="video-one-click" aria-label="沿用已完成片段续做整集">
            <div>
              <h2>接着已完成片段制作第{continuation.episodeNumber}集</h2>
              <p>保留前{continuation.reusedCount}条原片，仅新生成剩余{continuation.remainingCount}组，共{continuation.remainingSeconds}秒。完成后自动合成这一集约{continuation.totalSeconds}秒的MP4，不扩展到其他集。</p>
              <p>点击即表示接受沿用这些片段的当前效果；旧任务、暂停记录和审片版保留。续做会消耗文本额度与云机算力，并上传对应参考图。</p>
              {continuationIssue ? <p role="alert">续做前需处理：{continuationIssue}</p> : null}
            </div>
            <button className="button primary" type="button" disabled={queueing || hasActiveTasks || Boolean(continuationIssue) || !videoModelConfigured || !isComfyVideo} onClick={() => void queueVideos(0,true)}>
              {queueing ? "正在建立续做队列…" : `沿用前${continuation.reusedCount}条，续做本集${continuation.remainingCount}组（消耗额度）`}
            </button>
          </section> : null}
          <section className="video-summary" aria-label="视频生产预检摘要">
            <div><span>镜头组总数</span><strong>{plan.items.length}</strong></div>
            <div><span>资料就绪</span><strong>{readyItems.length}</strong></div>
            <div><span>存在缺失项</span><strong>{blockedCount}</strong></div>
            <div><span>本次已选择</span><strong>{selectedIds.length}</strong></div>
          </section>

          {!continuation && (!plan.batchSubmitted || dirty || manualSelection || heldBatch) ? (
          <section className="video-one-click" aria-label="一键生成本批视频">
            <div>
              <h2>{heldBatch ? "按完整角色参考重新制作本批" : manualSelection ? "生成所选视频" : "一键生成本批视频"}</h2>
              <p>{heldBatch ? "旧片和旧队列保留；重新从本批首组生成，不沿用人物错误的旧终帧。" : `${sequenceLabel}。自动沿用主图、保存生产资料、排队生成，无需逐集确认。`}</p>
              <p>{isComfyVideo ? "会消耗文本额度和云机算力，并上传本批参考图。按分镜实际时长，按顺序生成；同场景自动接续终帧，失败时暂停保留进度。" : quoteError || quoteSummary || `预计 ${requestCount} 条视频，自动管理素材通道。`}</p>
              <p>全部完成后自动在本机拼接为 MP4，可在“成片导出”查看进度、播放和下载，无需再次确认。原片和原声音轨保留。</p>
              {selectedBlocked.length ? <p role="alert">仅以下问题需要处理：{[...new Set(selectedBlocked.flatMap((item) => item.blockingReasons))].join("；")}</p> : null}
              {selectionIssue ? <p role="alert">{selectionIssue}</p> : null}
            </div>
            <button
              className="button primary"
              type="button"
              disabled={queueing || Boolean(quoteError) || hasActiveTasks || !selectedIds.length || selectedBlocked.length > 0 || Boolean(selectionIssue) || !videoModelConfigured || (!isComfyVideo && !tunnel?.installed)}
              onClick={() => void queueVideos()}
            >
              {queueing ? <LoaderCircle className="spinning" size={18} /> : <Play size={18} />}
              {queueing ? "正在建立整批队列…" : plan.batchSubmitted && !dirty && !manualSelection && !heldBatch ? "查看本批任务" : heldBatch ? `按完整角色图重制本批（${selectedIds.length} 组，消耗额度）` : manualSelection ? `一键生成所选 ${selectedIds.length} 组视频` : `一键生成本批视频（${selectedIds.length} 组）`}
            </button>
            {!videoModelConfigured ? <button className="button secondary" type="button" onClick={onOpenApiSettings}>配置视频通道</button> : null}
            <button className="button secondary compact" type="button" disabled={queueing} onClick={() => void loadPlan()}><RefreshCw size={15} />刷新资料</button>
          </section>

          ) : null}
          <details className="video-advanced">
            <summary>可选：先做少量效果测试</summary>
            <div className="video-limited-test">
              <h2>只测试本批开头</h2>
              <p>仅测试开头 {testItems.length} 组，检查人物、动作和对白。其余镜头不建任务，已暂停的旧队列继续保留。</p>
              <p>测试片完成后自动本地拼接为审片 MP4，不继续生成其余镜头。</p>
              <p>{isComfyVideo ? `本次${testItems.length}组，共${testSeconds}秒；消耗文本额度和云机算力，并上传对应参考图。` : `本次仅使用开头${testItems.length}组分镜，共${testSeconds}秒，按所选模型计费。`}</p>
              <button className="button secondary" type="button"
                disabled={queueing || hasActiveTasks || !testItems.length || Boolean(testIssue) || !videoModelConfigured || (!isComfyVideo && !tunnel?.installed)}
                onClick={() => void queueVideos(testItems.length as 1 | 2)}>
                {queueing ? "正在建立测试队列…" : `只测试前${testItems.length}组（消耗额度）`}
              </button>
              {testIssue ? <p>请先处理开头镜头的缺失资料或参考图状态。</p> : null}
            </div>
          </details>
          <details className="video-advanced" open={selectedBlocked.length > 0 || Boolean(selectionIssue) ? true : undefined}>
            <summary>高级：查看镜头、调整参考图或只生成部分视频</summary>
          <section className="video-plan-toolbar">
            <div><strong>手动选择与保存（可选）</strong><span>默认整批生成；这里只用于局部调整。</span></div>
            <button
              className="button secondary compact"
              type="button"
              disabled={!readyItems.length}
              onClick={() => {
                setSelectedIds(plan.batchItemIds);
                setManualSelection(false);
                setDirty(true);
              }}
            >
              <Check size={15} /> 恢复本批全部镜头
            </button>
            <button
              className="button primary compact"
              type="button"
              disabled={!selectedIds.length || saving || Boolean(selectionIssue)}
              onClick={savePlan}
            >
              {saving ? <LoaderCircle className="spinning" size={15} /> : <Save size={15} />}
              {saving ? "正在保存…" : `保存生产清单 ${selectedIds.length}`}
            </button>
          </section>

          <div className="video-plan-layout">
            <aside className="video-group-list" aria-label="分镜组生产列表">
              {plan.items.map((item) => {
                const selected = selectedIds.includes(item.id);
                return (
                  <div className={`video-group-row${activeId === item.id ? " active" : ""}${item.ready ? "" : " blocked"}`} key={item.id}>
                    <input
                      type="checkbox"
                      checked={selected}
                      disabled={!item.ready}
                      aria-label={`选择第 ${item.episodeNumber} 集镜头组 ${item.groupIndex}`}
                      onChange={() => toggleItem(item)}
                    />
                    <button type="button" onClick={() => setActiveId(item.id)}>
                      <span><b>第 {item.episodeNumber} 集 · 组 {item.groupIndex}</b><small>{item.durationSeconds} 秒 · {item.aspectRatio} · {item.targetModel}</small></span>
                      <em className={item.ready ? "ready" : ""}>{item.ready ? `${item.assetReferences.length} 项参考` : `${item.blockingReasons.length} 项待补`}</em>
                    </button>
                  </div>
                );
              })}
            </aside>

            <article className="video-plan-detail">
              {activeItem ? (
                <>
                  <header>
                    <div>
                      <span>第 {activeItem.episodeNumber} 集《{activeItem.episodeTitle}》</span>
                      <h2>镜头组 {activeItem.groupIndex} · 第 {activeItem.sceneIndex} 场</h2>
                      <p>{activeItem.purpose}</p>
                    </div>
                    <strong className={activeItem.ready ? "ready" : "blocked"}>{activeItem.ready ? "可进入生产" : "存在缺失项"}</strong>
                  </header>

                  {activeItem.blockingReasons.length ? (
                    <section className="video-blockers">
                      <h3><CircleAlert size={16} /> 生成前必须处理</h3>
                      {activeItem.blockingReasons.map((reason) => <p key={reason}>{reason}</p>)}
                    </section>
                  ) : null}

                  <section className="video-reference-section">
                    <h3><ImageIcon size={16} /> 镜头级状态参考图</h3>
                    {activeItem.assetReferences.length ? (
                      <div className="video-reference-grid">
                        {activeItem.assetReferences.map((reference) => {
                          const selectedImageId = referenceImageIds[activeItem.id]?.[reference.assetId]
                            ?? (reference.requiresStateSelection ? "" : reference.imageId);
                          const selectedImage = reference.availableImages.find(
                            (image) => image.id === selectedImageId,
                          ) ?? reference.availableImages[0] ?? {
                            id: reference.imageId,
                            url: reference.imageUrl,
                            label: "当前主图",
                            identityReferenceImageId: "",
                            identityMasterId: "",
                            identityMasterUrl: "",
                          };
                          return (
                            <div key={reference.assetId}>
                              <img src={selectedImage.url} alt={`${reference.name}镜头状态参考图`} loading="lazy" />
                              <span><b>{reference.name}</b><small>{KIND_LABEL[reference.kind]} · {reference.direct ? "直接命中" : "场次关联"}</small></span>
                              {reference.availableImages.length > 1 ? (
                                <label className="video-reference-picker">
                                  <span>本镜头使用</span>
                                  <select
                                    aria-label={`${reference.name}镜头组${activeItem.groupIndex}状态参考图`}
                                    value={selectedImageId}
                                    onChange={(event) => selectReferenceImage(
                                      activeItem.id,
                                      reference.assetId,
                                      event.target.value,
                                    )}
                                  >
                                    {reference.requiresStateSelection ? <option value="">本批有多个状态，请明确选择</option> : null}
                                    {reference.availableImages.map((image) => (
                                      <option value={image.id} key={image.id}>
                                        {image.label}{image.id === reference.imageId ? " · 当前已保存" : ""}
                                      </option>
                                    ))}
                                  </select>
                                </label>
                              ) : null}
                            </div>
                          );
                        })}
                      </div>
                    ) : <p className="video-empty-reference">当前镜头没有可用的资产主参考图。</p>}
                  </section>

                  <section className="video-prompt-section">
                    <h3><ListVideo size={16} /> {activeClip ? `苏沐 H8 · 本段 ${activeClip.seconds} 秒 · 预计 ¥${(activeClip.priceFen/100).toFixed(2)}` : "分镜基础提示词"}</h3>
                    <pre>{activeClip?.prompt ?? activeItem.prompt}</pre>
                  </section>
                </>
              ) : <div className="video-no-selection"><ListVideo size={26} />请选择一个镜头组查看生产资料</div>}
            </article>
          </div>

          {isComfyVideo ? (
            <section className="video-tunnel-card running">
              <div className="video-tunnel-icon"><Cloud size={22} /></div>
              <div>
                <strong>H3 连续批量队列</strong>
                <p>{sequenceLabel}；按所选顺序逐条生成，后一组自动使用前一组稳定终帧。</p>
                <small>提交前会检查云机在线状态；前序失败时自动暂停剩余任务。</small>
              </div>
              <span className="video-sequence-count">{selectedIds.length} 组 · 按分镜实际时长</span>
            </section>
          ) : (
          <section className={tunnel?.running ? "video-tunnel-card running" : "video-tunnel-card"}>
            <div className="video-tunnel-icon">
              {tunnel?.running ? <Cloud size={22} /> : <CloudOff size={22} />}
            </div>
            <div>
              <strong>{tunnel?.running ? "临时素材通道运行中" : "临时素材公网通道"}</strong>
              <p>
                {tunnel?.running
                  ? `仅开放本清单的 ${tunnel.exposedAssetCount} 项参考素材；视频任务结束后立即关闭。`
                  : tunnel?.installed
                    ? "已检测到 cloudflared；一键生成时会自动开启随机令牌保护的临时 HTTPS 通道。"
                    : "尚未检测到 cloudflared。安装完成前不会开放任何本地素材。"}
              </p>
              {tunnel?.running && tunnel.publicUrl ? <small>{tunnel.publicUrl}</small> : null}
              {tunnel?.running ? <small className="warning">{tunnel.warning}</small> : null}
              {tunnel?.error ? <small className="error">{tunnel.error}</small> : null}
            </div>
            {!tunnel?.installed ? (
              <a
                className="button secondary compact"
                href="https://developers.cloudflare.com/tunnel/downloads/"
                target="_blank"
                rel="noreferrer"
              >
                官方安装说明 <ExternalLink size={14} />
              </a>
            ) : (
              <button
                className={tunnel.running ? "button secondary compact" : "button primary compact"}
                type="button"
                disabled={tunnelBusy || (!tunnel.running && !planReady)}
                onClick={() => void changeTunnel(!tunnel.running)}
              >
                {tunnelBusy ? <LoaderCircle className="spinning" size={15} /> : tunnel.running ? <CloudOff size={15} /> : <Cloud size={15} />}
                {tunnelBusy ? "正在处理…" : tunnel.running ? "立即关闭" : "开启临时通道"}
              </button>
            )}
          </section>
          )}

          <footer className="video-next-step">
            <Film size={21} />
            <div>
              <strong>{videoModelConfigured ? "视频模型已配置" : "下一步：配置视频模型"}</strong>
              <p>{videoModelConfigured
                ? isComfyVideo
                  ? `${sequenceLabel}，将顺序提交 ${requestCount} 条按实际分镜时长制作的 H3 视频。`
                  : quoteError || quoteSummary || `已选 ${selectedIds.length} 个分镜组，预计提交 ${requestCount} 条视频。`
                : "先保存服务商、模型和密钥，并进行不会消耗额度的模型列表测试。"}</p>
            </div>
            <div className="video-next-actions">
              <button className="button secondary compact" type="button" onClick={onOpenApiSettings}>
                {videoModelConfigured ? "查看配置" : "配置视频模型"}
              </button>
            </div>
          </footer>
          </details>
        </>
      )}
    </main>
  );
}
