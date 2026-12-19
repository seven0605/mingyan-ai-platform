import { VideoSegments, segmentLayout, selectedSegments, segmentNames } from "./VideoSegments";
import type {DirectorVisit} from "../lib/directorReturn";
import {VideoAssetVisit,type AssetTools} from "./VideoAssetVisit";
import {assetTarget,type AssetVisit} from "../lib/videoAssetReturn";
import {episodePlan,initialSelection} from "../lib/episodePlan";
import {VideoPromptReview, sourceLabel} from "./VideoPromptReview";
import {VideoSubmitReview, type VideoAction} from "./VideoSubmitReview";
import {VideoReferenceCopy} from "./VideoReferenceCopy";
import {VideoAssetMap} from "./VideoAssetMap";
import {VideoInspection} from "./VideoInspection";
import {inspectVideo, chosenImageId, type VideoGroup} from "../lib/videoInspection";
import {ProjectReferences} from './ProjectReferences'
import {
  ArrowLeft,
  Check,
  CircleAlert,
  Cloud,
  Film,
  Image as ImageIcon,
  ListVideo,
  LoaderCircle,
  Play,
  RefreshCw,
  Save,
  ShieldCheck,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  LocalApiError, confirmVideoProductionPlan,
  getAssetTunnelStatus,
  getVideoProductionPlan,
  getProjectTasks,
  retryProjectTask,
  previewApi, queueVideoProductionPlan,
} from "../lib/api";
import { latestVideoBatch } from "../lib/videoBatchProgress";
import { QueueReceipt, clearQueue, rememberQueue, rememberedQueue } from "./QueueReceipt";
import { VideoBatchProgress } from "./VideoBatchProgress";
import type {
  AssetTunnelStatus,
  Project,
  ProjectTask,
  VideoProductionPlan,
  VideoProductionPlanItem,
} from "../types";

interface VideoWorkspaceProps {
  assetTools?:AssetTools;
  focus?:VideoProductionPlan["episodeFocus"];
  showFull?:()=>void;
  directorRevision?:number;
  directorVisit?:DirectorVisit;
  voiceCount?:number;
  project: Project | null;
  onBack: () => void;
  onOpenAssets: () => void;
  onOpenTasks: () => void;
  onOpenBoards: () => void;
  onQueued?: () => void;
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
  const offset = ordered.indexOf(selected[0]);
  if (selected.some((item, index) => ordered[offset+index] !== item)) {
    return "请选择连续镜头组，跨集时会自动接续下一集。";
  }
  return null;
}

function h3SequenceLabel(items: VideoProductionPlanItem[], selectedIds: string[]) {
  const selected = selectedItemsInOrder(items, selectedIds);
  if (!selected.length) return "尚未选择镜头组";
  const first = selected[0], last = selected[selected.length - 1];
  if(first.episodeNumber===last.episodeNumber && last.groupIndex-first.groupIndex+1!==selected.length)
    return `第 ${first.episodeNumber} 集 · 自选 ${selected.length} 组`;
  const episodeNumbers = [...new Set(selected.map(item=>item.episodeNumber))];
  if(last.episodeNumber-first.episodeNumber+1!==episodeNumbers.length)
    return `分散在 ${episodeNumbers.length} 集 · 自选 ${selected.length} 组`;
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
  focus,showFull,assetTools,
  project,
  onBack,
  onOpenAssets,
  onOpenTasks, onOpenBoards, onQueued,
  onPlanReady,
  videoModelConfigured,
  activeVideoBackend,
  directorRevision,directorVisit,voiceCount=0,
}: VideoWorkspaceProps) {
  const [tasks, setTasks] = useState<ProjectTask[]>([]);
  const [retrying, setRetrying] = useState(false);
  const [plan, setPlan] = useState<VideoProductionPlan | null>(null);
  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [referenceImageIds, setReferenceImageIds] = useState<Record<string, Record<string, string>>>({});
  const [activeId, setActiveId] = useState<string | null>(null);
  const [tunnel, setTunnel] = useState<Pick<AssetTunnelStatus,"installed"|"provider"> | null>(null);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [queueing, setQueueing] = useState(false);
  const [dirty, setDirty] = useState(false);
  const [lastCopy,setLastCopy] = useState<{
    previous:VideoProductionPlan["referenceImageIds"]; dirty:boolean; label:string;single?:boolean;
  } | null>(null);
  const [reviewAction, setReviewAction] = useState<VideoAction|null>(null);
  const planRequest = useRef(0);
  const [freshlySaved,setFreshlySaved] = useState(false);
  const [settingsChanged,setSettingsChanged] = useState(false);
  const submitting = useRef(false);
  const [error, setError] = useState<string | null>(null);
  const projectId = project?.id;
  const [receiptId,setReceiptId] = useState(()=>rememberedQueue(projectId));

  const [visit,setVisit]=useState<AssetVisit>();
  const [returnTo,setReturnTo]=useState<AssetVisit>();
  const [viewAsset,setViewAsset]=useState<string|null>(null);
  const [episodeFilter,setEpisodeFilter]=useState("");
  const inspectionPanel = useRef<HTMLDivElement>(null);
  const detailPanel = useRef<HTMLElement>(null);
  const advanced = useRef<HTMLDetailsElement>(null);
  const [directorAudio,setDirectorAudio]=useState(false);
  const loadPlan = useCallback(async () => {
    if (!projectId) return;
    const request = ++planRequest.current;
    setReviewAction(null);
    setViewAsset(null);
    setReturnTo(undefined);
    setLoading(true);
    setError(null);
    try {
      const [raw, tunnelResult, taskResult] = await Promise.all([
        getVideoProductionPlan(projectId),
        getAssetTunnelStatus(),
        getProjectTasks(projectId),
      ]);
      if (request !== planRequest.current) return;
      const result=episodePlan(raw,focus);
      setTasks(taskResult);
      setFreshlySaved(false);
      setSettingsChanged(false);
      setPlan(result);
      setTunnel(tunnelResult);
      // Both workspaces share one saved production list. A stale selection
      // must never turn into a batch-sized order after a reload.
      const resume = result.current && result.selectedItemIds.length > 0;
      const ids = initialSelection(result);
      setSelectedIds(ids);
      setDirectorAudio(Boolean(resume && directorRevision!==undefined && result.directorRevision===directorRevision
        && result.directorAudio && activeVideoBackend==="api" && voiceCount));
      setReferenceImageIds(result.current ? result.referenceImageIds : {});
      setLastCopy(null);
      setDirty(false);
      const first = result.items.find(item=>item.id===ids[0]) ?? result.items[0];
      setActiveId(first?.id ?? null);
      const chosen = new Set(ids);
      const selectedEpisodes = new Set(result.items.filter(i=>chosen.has(i.id)).map(i=>i.episodeNumber));
      const single = resume && first && selectedEpisodes.size===1 && result.items.some(i=>i.episodeNumber!==first.episodeNumber);
      setEpisodeFilter(single ? String(first.episodeNumber) : "");
    } catch (loadError) {
      if (request===planRequest.current && focus) {
        setPlan(null);
        setSelectedIds([]);
        setReferenceImageIds({});
        setDirty(false);
      }
      if (request===planRequest.current) setError(loadError instanceof Error ? loadError.message : "视频生产预检读取失败");
    } finally {
      if (request===planRequest.current) setLoading(false);
    }
  }, [projectId,directorRevision,activeVideoBackend,voiceCount,focus]);

  useEffect(() => {
    // A director visit revalidates the new revision and voice tracks itself.
    // A normal reload here would replace the user's temporary selection.
    if (receiptId || (visit && directorVisit)) return;
    if (!projectId) {
      setLoading(false);
      return;
    }
    // Runtime settings refresh on focus. Never replace edits when another
    // window changes the active video backend during selection.
    if (plan?.projectId===projectId && (dirty||visit)) {
      setSettingsChanged(true);
      setReviewAction(null);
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
    if (!projectId || submitting.current || task.recoveryBlock || task.holdReason) return;
    submitting.current = true;
    setRetrying(true); setError(null);
    try {
      await retryProjectTask(projectId, task);
      setTasks(await getProjectTasks(projectId));
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "队列继续失败");
    } finally { submitting.current = false; setRetrying(false); }
  };

  const heldBatch = latestVideoBatch(tasks)?.items.find((task) => task.holdReason);
  const continuation = plan?.continuation;
  const continuationItems = plan?.items.filter((item) => continuation?.remainingItemIds.includes(item.id)) ?? [];

  const activeItem = plan?.items.find((item) => item.id === activeId) ?? null;
  const readyItems = plan?.items.filter((item) => item.ready) ?? [];
  const isComfyVideo = activeVideoBackend === "comfyui";

  const selectedSet = useMemo(()=>new Set(selectedIds),[selectedIds]);
  const layout = useMemo(()=>segmentLayout(plan),[plan]);
  const picked = useMemo(()=>selectedSegments(layout,selectedSet),[layout,selectedSet]);
  const showSegments = layout.length>0 && !heldBatch;
  const segmentLabel = showSegments && picked?.length ? segmentNames(picked) : undefined;
  const batchSet = new Set(plan?.batchItemIds);
  const fullBatch = selectedIds.length===batchSet.size && selectedIds.every(id=>batchSet.has(id));
  const manualSelection = !!focus || !fullBatch;
  const legacy = new Set(plan?.legacyEpisodeNumbers);
  const requiresFullBatch = Boolean(heldBatch && (focus || !fullBatch));
  const report = useMemo(()=>inspectVideo(plan,selectedSet,referenceImageIds),[plan,selectedSet,referenceImageIds]);
  const {episodes,groups,selectedPending,pending} = report;
  const [libraryCheck,recheckLibrary]=useState(0);
  // Prices, image slots and text always belong to the exact same request.
  // Hide the previous result synchronously when its selection changes.
  const unavailable = !!selectedPending.length || settingsChanged || !!visit;
  const preview = useMemo(()=>({projectId,plan,selectedIds,referenceImageIds,directorRevision,directorAudio,
    libraryCheck,receiptId,isComfyVideo,unavailable}),
    [projectId,plan,selectedIds,referenceImageIds,directorRevision,directorAudio,libraryCheck,receiptId,isComfyVideo,unavailable]);
  const [response,setResponse]=useState<{input:typeof preview;quote:Awaited<ReturnType<typeof previewApi>>;error:string}>();
  const expected = !receiptId && !isComfyVideo && !!projectId && !!plan && !!selectedIds.length && !unavailable;
  const checking = expected && response?.input!==preview;
  const quote = expected && response?.input===preview ? response.quote : null;
  const changedSegments = picked?.length && quote && (picked.length!==quote.clips.length ||
    picked.some((part,index)=>{
      const actual = quote.clips[index];
      return part.seconds!==actual.seconds || part.priceFen!==actual.priceFen ||
        part.ids.length!==actual.ids.length || part.ids.some((id,i)=>id!==actual.ids[i]);
    }));
  const quoteError = changedSegments ? "视频分段或价格已变化，请刷新资料后重新选择。" :
    expected && response?.input===preview ? response.error : "";
  useEffect(()=>{
    const {projectId,plan,selectedIds,referenceImageIds,directorRevision,directorAudio}=preview;
    if (!expected || !plan || !projectId) return;
    let valid=true;
    const selected = new Set(selectedIds);
    const refs = Object.fromEntries(Object.entries(referenceImageIds).filter(([id])=>selected.has(id)));
    void previewApi(projectId,plan,selectedIds,refs,directorRevision,directorAudio)
      .then(value=>{if(valid)setResponse({input:preview,quote:value,error:""});})
      .catch(e=>{if(valid)setResponse({input:preview,quote:null,error:e.message || "视频预检暂时不可用"});});
    return ()=>{valid=false;};
  },[preview,expected]);
  const libraryUnavailable = !isComfyVideo && tunnel?.provider==="asset-library" && !tunnel.installed;
  const preflightBlocked = libraryUnavailable || checking || Boolean(quoteError) || (directorAudio && !quote)
    || (!isComfyVideo && unavailable);
  const library = quote?.library;
  const missingMedia = Boolean(library?.missing && !library.automatic);
  const activeGroup = groups.get(activeId ?? "");
  const issuesFor = (item:VideoProductionPlanItem)=>groups.get(item.id)?.issues ?? [];
  const continuationIssue = [...new Set(continuationItems.flatMap(item=>issuesFor(item).map(issue=>issue.message)))].join("；");
  const nextPool = selectedPending.length ? selectedPending : pending;
  const nextProblem = nextPool.find(group=>group.item.id!==activeId &&
    (!activeItem || group.item.episodeNumber>activeItem.episodeNumber ||
      (group.item.episodeNumber===activeItem.episodeNumber && group.item.groupIndex>activeItem.groupIndex)))
    ?? nextPool.find(group=>group.item.id!==activeId);
  const visibleItems = (plan?.items ?? []).filter(item=>!episodeFilter || item.episodeNumber===Number(episodeFilter));
  const includedEpisodes = [...episodes].filter(([,summary])=>summary.selected>0).map(([number])=>number);
  const hiddenCount = episodeFilter ? selectedIds.length-(episodes.get(Number(episodeFilter))?.selected ?? 0) : 0;
  const savedScope = !dirty && plan?.current && (plan.directorRevision??undefined)===directorRevision &&
    !!plan.directorAudio===directorAudio && selectedIds.length===plan.selectedItemIds.length && plan.selectedItemIds.every(id=>selectedSet.has(id));
  const price = quote ? quote.clips.reduce((n,c)=>n+c.priceFen,0)/100 : 0;
  const quoteSummary = quote ? `${quote.template} · ${quote.clips.length} 条 · 共 ${quote.clips.reduce((n,c)=>n+c.seconds,0)} 秒 · 预计 ¥${price.toFixed(2)}（按账号实际费率结算）` : "";
  const activeClip = quote?.clips.find(c=>c.ids.includes(activeId ?? ""));
  const requestCount = quote?.clips.length ?? picked?.length ?? countVideoRequests(
    plan?.items ?? [],
    selectedIds,
    activeVideoBackend,
  );
  const stateIssue = selectedPending.some(group=>group.issues.some(issue=>issue.assetId&&!issue.detail));
  const selectedItems = plan?.items.filter((item) => selectedSet.has(item.id)) ?? [];
  const selectedBlocked = selectedItems.filter((item) => !item.ready);
  const start = selectedItems[0];
  const blockedStart = isComfyVideo && start && plan?.h3BlockedStarts?.includes(start.id)
    ? `第 ${start.episodeNumber} 集第 ${start.groupIndex} 组需要${start.groupIndex>1?"上一组":"上一集末组"}的已完成视频。可以先保存清单，或连续选中前序镜头。前序任务完成后请刷新资料。` : "";
  const selectionIssue = (!manualSelection && plan?.batchIssue) || (stateIssue
    ? "所选镜头有待核对的状态图，请在「镜头资料预检」中定位并选择可用版本。"
    : isComfyVideo ? h3SelectionIssue(plan?.items ?? [], selectedIds) : null);
  const sequenceLabel = h3SequenceLabel(plan?.items ?? [], selectedIds);
  // Preview the first selected episode only. Never substitute the season's
  // first group when another episode is selected or its first group is absent.
  const testEpisode = start?.episodeNumber;
  const testItems = (plan?.items ?? []).filter(i=>batchSet.has(i.id) && i.episodeNumber===testEpisode)
    .sort((a,b)=>a.groupIndex-b.groupIndex).slice(0,isComfyVideo ? 2 : 1);
  if (testItems.length===2 && !selectedSet.has(testItems[1].id)) testItems.pop();
  const testSeconds = testItems.reduce((sum,item) => sum+item.durationSeconds,0);
  const firstTest = quote?.firstTest;
  const testScopeMismatch = !testItems.length || testItems.some((item,index)=>item.groupIndex!==index+1 || !selectedSet.has(item.id))
    || (!isComfyVideo && Boolean(quote && (!firstTest || firstTest.itemId !== testItems[0]?.id)));
  const testIssue = (heldBatch && plan?.batchIssue) || (isComfyVideo && plan?.h3BlockedStarts?.includes(testItems[0]?.id))
    || testItems.some(item=>issuesFor(item).length>0);
  const testPrice = isComfyVideo ? "共 "+testSeconds+" 秒，消耗文本额度和云机算力，并上传对应参考图。" :
    firstTest ? "试片 1 条 · "+firstTest.seconds+" 秒 · 预计 ¥"+(firstTest.priceFen/100).toFixed(2)+"（按账号实际费率结算）" :
    "按所选模型计费，将使用对应的参考素材。";
  const blocked = settingsChanged || queueing || saving || loading || hasActiveTasks || !videoModelConfigured || (!isComfyVideo && !tunnel?.installed);
  const cannotTest = blocked || requiresFullBatch || preflightBlocked || missingMedia || testScopeMismatch || !!testIssue;
  const cannotGenerate = blocked || !!blockedStart || requiresFullBatch || preflightBlocked || missingMedia ||
    !selectedIds.length || !!selectedPending.length || !!selectionIssue;
  const cannotContinue = blocked || !!(heldBatch && focus) || !isComfyVideo || !continuation || !!continuationIssue;
  const reviewItems = reviewAction==="continue" ? continuationItems : reviewAction==="test" ? testItems : selectedItems;
  const reviewBlocked = reviewAction==="continue" ? cannotContinue : reviewAction==="test" ? cannotTest : cannotGenerate;
  const reviewIds = new Set(reviewItems.map(item=>item.id));
  const outside = plan?.selectedItemIds.filter(id=>!reviewIds.has(id)).length ?? 0;

  function changeSelection(ids: string[]) {
    setLastCopy(null);
    setSelectedIds(ids);
    setDirty(true);
  }

  function toggleItem(item: VideoProductionPlanItem) {
    if (!item.ready && !selectedSet.has(item.id)) return;
    changeSelection(selectedSet.has(item.id) ? selectedIds.filter(id=>id!==item.id) : [...selectedIds,item.id]);
  }

  function filterEpisode(value:string) {
    setEpisodeFilter(value);
    const target = plan?.items.find(item=>(!value || item.episodeNumber===Number(value)) && selectedSet.has(item.id))
      ?? plan?.items.find(item=>!value || item.episodeNumber===Number(value));
    setActiveId(target?.id ?? null);
  }

  const canVisit=assetTools && !saving && !queueing && !loading && !retrying && !receiptId
    && !settingsChanged && (directorRevision===undefined||!!directorVisit);
  function openVisit(group:VideoGroup,id:string){
    if(!canVisit||!plan)return;
    const target=assetTarget(plan,group.item,id,referenceImageIds,group.selected);
    setViewAsset(null);
    if(!target){
      setError("资产或分镜版本不完整，请刷新资料核对。");
      return;
    }
    setReviewAction(null);
    setReturnTo(undefined);
    setVisit(target);
  }
  useEffect(()=>{
    if(!returnTo)return;
    const group=groups.get(returnTo.itemId);
    if(group)locate(group,returnTo.assetId,true);
    setReturnTo(undefined);
  },[returnTo]);

  function locate(group:VideoGroup,assetId?:string,keepAll=false) {
    if(!keepAll||episodeFilter)setEpisodeFilter(String(group.item.episodeNumber));
    setActiveId(group.item.id);
    if (advanced.current) advanced.current.open = true;
    const target = assetId ?? group.issues.find(issue=>issue.assetId)?.assetId;
    requestAnimationFrame(()=>{
      const panel=detailPanel.current;
      if (!panel) return;
      panel.scrollTop=0;
      panel.previousElementSibling?.querySelector(".video-group-row.active")?.scrollIntoView({block:"nearest"});
      const picker = target ? Array.from(panel.querySelectorAll("select")).find(el=>el.dataset.asset===target) : null;
      const card=target ? Array.from(panel.querySelectorAll<HTMLElement>("[data-focus-asset]"))
        .find(el=>el.dataset.focusAsset===target) : null;
      const destination=picker ?? card ?? panel;
      destination.focus({preventScroll:true});
      destination.scrollIntoView({block:destination===panel?"start":"center"});
    });
  }

  function selectEpisode(mode:"only"|"include"|"remove") {
    if (!plan || !episodeFilter) return;
    const ids = plan.items.filter(item=>{
      if(item.episodeNumber===Number(episodeFilter)) return mode!=="remove";
      return mode!=="only" && selectedSet.has(item.id);
    }).map(item=>item.id);
    changeSelection(ids);
  }

  function confirmExcludedChanges(scope:Set<string>) {
    const excluded = plan?.items.filter(item=>!scope.has(item.id) && item.assetReferences.some(ref=>{
      const id=referenceImageIds[item.id]?.[ref.assetId];
      return id!==undefined && id!==(ref.requiresStateSelection?"":ref.imageId);
    })) ?? [];
    if (!excluded.length) return true;
    const groups = excluded.slice(0,4).map(item=>"第 "+item.episodeNumber+" 集第 "+item.groupIndex+" 组").join("、");
    return window.confirm(groups+(excluded.length>4?"等":"")+"共 "+excluded.length+
      " 组有手动调整的参考图，未包含在本次范围内。继续会丢弃这些调整。仍要继续吗？");
  }

  const savePlan = async () => {
    if (!project || !plan || !selectedIds.length || selectionIssue || selectedBlocked.length || saving || queueing) return;
    const removed = plan.current ? plan.selectedItemIds.filter(id=>!selectedSet.has(id)).length : 0;
    if(focus && plan.confirmedAt && !savedScope) {
      if(!window.confirm("保存会替换项目共用的生产清单，只保留第 "+focus.episodeNumber+" 集当前选中的 "+selectedIds.length+" 组及其参考图。仅预检或生成无需覆盖原清单。继续保存吗？"))return;
    } else if (removed && !window.confirm("原生产清单有 "+removed+" 组未选中，保存将移除这些组及其参考图选择。继续保存吗？")) return;
    if (!confirmExcludedChanges(selectedSet)) return;
    setSaving(true);
    setError(null);
    try {
      const selectedReferenceImageIds = Object.fromEntries(
        plan.items
          .filter((item) => selectedSet.has(item.id))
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
        selectedReferenceImageIds, directorRevision, directorAudio, plan,
      );
      if (!saved.current || saved.selectedItemIds.length !== selectedSet.size ||
          !saved.selectedItemIds.every(id=>selectedSet.has(id))) {
        throw Error("生产清单已变化，请刷新后核对。已保留页面选择。");
      }
      setPlan(episodePlan(saved,focus));
      setFreshlySaved(true);
      setSelectedIds(saved.selectedItemIds);
      setReferenceImageIds(saved.referenceImageIds);
      setLastCopy(null);
      setDirty(false);
      await onPlanReady();
    } catch (saveError) {
      setError(saveError instanceof Error ? saveError.message : "视频生产清单保存失败");
    } finally {
      setSaving(false);
    }
  };

  const selectReferenceImage = (itemId: string, assetId: string, imageId: string) => {
    setLastCopy(null);
    setReferenceImageIds((current) => ({
      ...current,
      [itemId]: {
        ...current[itemId],
        [assetId]: imageId,
      },
    }));
    setDirty(true);
  };

  const queueVideos = async () => {
    if (!project || !plan || submitting.current || receiptId || !reviewAction || reviewBlocked || !reviewIds.size) return;
    const continueEpisode = reviewAction==="continue";
    const testClipCount = reviewAction==="test" ? testItems.length as 1|2 : 0;
    const selected = reviewIds;
    setReviewAction(null);
    if (!testClipCount && !confirmExcludedChanges(selected)) return;
    const requestId = crypto.randomUUID();
    submitting.current = true;
    setQueueing(true);
    setError(null);
    try {
      rememberQueue(project.id, requestId);
      const received = await queueVideoProductionPlan(project.id, {
        requestId, directorRevision,directorAudio,episodeFocus:focus,
        expectedPlanUpdatedAt:plan.confirmedAt, expectedScopeIds:[...selected],
        expectedSegments: reviewAction==="selection" && showSegments ?
          (picked ?? quote?.clips)?.map(part=>part.ids) : undefined,
        quoteVersion: testClipCount ? firstTest?.quoteVersion : quote?.quoteVersion,
        autoPrepare: true,
        replaceRejectedBatch: continueEpisode ? undefined : heldBatch?.batchId,
        testClipCount,
        testEpisodeNumber: testClipCount && !heldBatch ? testEpisode : undefined,
        autoExport: true,
        continuation: continueEpisode ? { sourceBatchId: continuation!.sourceBatchId, sourceFingerprint: continuation!.sourceFingerprint, acceptSourceClips: true } : undefined,
        storyboardUpdatedAt: plan.storyboardUpdatedAt,
        assetLibraryUpdatedAt: plan.assetLibraryUpdatedAt,
        itemIds: !continueEpisode && !testClipCount && manualSelection && !heldBatch ? selectedIds : undefined,
        referenceImageIds: Object.fromEntries(Object.entries(referenceImageIds).filter(([id]) => selected.has(id))),
      });
      if (!Array.isArray(received) || !received.length) {
        setReceiptId(requestId);
        return;
      }
      clearQueue(project.id,requestId);
      (onQueued ?? onOpenTasks)();
    } catch (queueError) {
      if (queueError instanceof LocalApiError && [400,403,404,409,422].includes(queueError.status)) {
        clearQueue(project.id,requestId);
        if (queueError.message.includes("请重新预检")) setResponse({input:preview,quote:null,error:queueError.message});
        else setError(queueError.message);
      } else {
        setReceiptId(requestId);
      }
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
        <p>请先在「我的项目」中选择项目。</p>
        <button className="button secondary" type="button" onClick={onBack}>返回首页</button>
      </main>
    );
  }

  if(visit&&plan&&assetTools){
    return <VideoAssetVisit target={visit} project={project} tools={assetTools} plan={plan} dirty={dirty}
      director={directorVisit} audio={directorAudio}
      ids={selectedIds} choices={referenceImageIds} openBoards={onOpenBoards}
      reopen={()=>{
        setVisit(undefined);
        setPlan(null);
        setDirty(false);
        setSelectedIds([]);
        setReferenceImageIds({});
        void loadPlan();
      }}
      resume={({plan:next,tasks,tunnel,review,choice,directorCheck})=>{
        if(directorCheck)setDirectorAudio(directorCheck.keepAudio);
        setPlan(next);
        setTasks(tasks);
        setTunnel(tunnel);
        setResponse(undefined);
        setError(null);
        if(choice||review.notes.length||review.changes.length||review.removed){
          setReferenceImageIds(review.choices);
          setLastCopy(choice&&!review.notes.length&&!review.changes.length&&!review.removed?
            {previous:referenceImageIds,dirty,label:visit.name+" · 第 "+visit.episodeNumber+" 集第 "+visit.groupIndex+" 组已选用 "+choice.label,
              single:true}:null);
          setFreshlySaved(false);
          setDirty(true);
        }
        setVisit(undefined);
        setReturnTo(visit);
      }}/>
  }

  if (receiptId) return <QueueReceipt projectId={project.id} requestId={receiptId}
    onReview={accepted=>{
      setReceiptId("");
      if (accepted || !plan) void loadPlan();
    }} onTasks={onOpenTasks}/>;

  return (
    <main className="video-page" data-edit-label="镜头与参考素材选择" data-director-edit={dirty} data-director-busy={saving || queueing || retrying} data-director-pending={dirty || loading || saving || queueing}>
      <header className="video-page-heading">
        <div>
          <button className="source-back" type="button" onClick={onBack}>
            <ArrowLeft size={16} /> 返回首页
          </button>
          <h1>视频生产工作台</h1>
          <p>{project.name} · 分镜组、资产参考与视频提示词生产预检</p>
        </div>
        <div className="video-plan-status current">
          <ShieldCheck size={17} /> {directorRevision!==undefined ? "按组核对参考图与身份母版" : "默认沿用主图，换图后请重新保存清单"}
        </div>
      </header>

      {focus && <section className="ep-path" aria-label="单集视频预检">
        <div><strong>第 {focus.episodeNumber} 集 · 单集视频预检</strong>
          <p>{!plan?"只核对从分镜工作台打开的这一集。":plan.confirmedAt?
            "只制作本集，原生产清单保留。点保存可替换项目共用清单。":"只制作本集所选镜头。首次提交会记录这次选择。"}
            {plan?.directorAudio && " 单集工作台不附带导演配音。"}</p>
        </div>
        <button className="button secondary compact" disabled={saving||queueing} onClick={onOpenBoards}>返回分镜工作台</button>
        <button className="button secondary compact" disabled={saving||queueing} onClick={onOpenAssets}>核对本集资产</button>
        <button className="button secondary compact" disabled={saving||queueing} onClick={showFull}>打开项目生产清单</button>
      </section>}
      {voiceCount>0 && <div className="dr-voice">
        {checking && !directorAudio ? <p role="status">正在核对本批素材与配音选项…</p> : quoteError && !directorAudio ? null : isComfyVideo || (!quote && !directorAudio) ? <p>当前通道仅供本地试听，提交视频时不附带录音。</p> :
        <label><input type="checkbox" checked={directorAudio} disabled={queueing||saving} onChange={e=>{setDirectorAudio(e.target.checked);setLastCopy(null);setDirty(true)}}/>
          提交视频时附带已确认的配音作为音色参考。按场次匹配，每位角色取首句，每段最多三位。请核对分段提示词。</label>}
      </div>}
      {quoteError && <section className="dr-inventory">
        <div role="alert"><strong>视频预检未通过</strong><p>{quoteError}</p></div>
        <button className="button secondary" disabled={saving||queueing} onClick={()=>recheckLibrary(v=>v+1)}>重试预检</button>
      </section>}
      {library && (missingMedia && savedScope && projectId && plan?.confirmedAt ?
        <ProjectReferences pid={projectId} source="plan" revision={plan.confirmedAt} onReady={()=>recheckLibrary(v=>v+1)}/> :
        <section className="dr-inventory" aria-label="参考素材">
          <div role="status">
            <strong>{library.automatic ? "生成时自动传递参考素材" : missingMedia ? "待准备 "+library.missing+" 项" : "本批素材已就绪"}</strong>
            <span>图片 {library.total-library.voices} 张 · 样音 {library.voices} 条</span>
            {library.automatic&&<p>选中的素材将临时上传并按编号核对，持链接者可读。</p>}
            {directorAudio && !library.voices && <p>选中的镜头没有匹配录音，本次不会附带样音。</p>}
            {missingMedia && <p>先保存当前选图，再准备素材。保存不会生成视频。</p>}
          </div>
          {missingMedia && <button className="button primary" disabled={saving||queueing||!!selectionIssue||!!selectedBlocked.length} onClick={savePlan}>保存选图</button>}
          {!library.automatic&&<button className="button secondary" disabled={saving||queueing} onClick={()=>recheckLibrary(v=>v+1)}>重新检查素材</button>}
        </section>)}
      {error ? <div className="source-alert">{error}</div> : null}
      {selectionIssue ? <div className="video-stale-warning" role="alert">{selectionIssue}</div> : null}

      {loading ? (
        <section className="video-loading"><LoaderCircle className="spinning" size={24} /> 正在整理视频生产资料…</section>
      ) : !plan && focus ? null : !plan ? (
        <section className="video-gate">
          <CircleAlert size={28} />
          <div><h2>暂时无法建立视频生产清单</h2><p>请先完成分镜和一致性资产。</p></div>
          <button className="button primary" type="button" onClick={onOpenAssets}>返回资产工作台</button>
        </section>
      ) : (
        <>
          {reviewAction && <VideoSubmitReview preservePlan={!!focus && !!plan.confirmedAt} action={reviewAction} items={reviewItems} legacy={legacy}
            reused={continuation?.reusedCount ?? 0} saved={!!plan.confirmedAt} dirty={dirty}
            segmentLabel={reviewAction==="selection" ? segmentLabel : undefined}
            testPrompt={firstTest?.prompt}
            audio={directorAudio && (reviewAction==="test" ? !!firstTest?.slots.some(r=>r.slot.startsWith("@音频")) :
              !!quote?.clips.some(c=>c.slots.some(r=>r.slot.startsWith("@音频"))))} replacing={!!heldBatch && reviewAction!=="continue"} outside={outside}
            price={reviewAction==="test" ? testPrice : isComfyVideo ? "消耗文本额度和云机算力，将上传对应参考图。" :
              quoteSummary || "预计 "+requestCount+" 条视频，按所选模型计费。"}
            disabled={reviewBlocked} cancel={()=>setReviewAction(null)} submit={()=>void queueVideos()}/>}
          {settingsChanged && <div className="video-stale-warning" role="alert">
            制作设置已变化，当前选择仍保留。请先保存需要的修改，再刷新资料核对新设置。
            <button type="button" className="button secondary compact" disabled={saving||queueing} onClick={()=>{
              if (!dirty || window.confirm("刷新会放弃尚未保存的镜头与参考素材选择。继续刷新吗？")) void loadPlan();
            }}>刷新制作设置</button>
          </div>}
          {plan.confirmedAt && !plan.current &&
            <div className="video-stale-warning" role="alert">原清单中的分镜或资产已变化，未自动勾选。请重新选择镜头和参考图再保存。</div>}
          {(focus?savedScope:plan.current && !dirty) && <div className="vi-selection" role="status">
            <strong>{freshlySaved?"已保存生产清单":"已恢复生产清单"} · {sequenceLabel}</strong>
            <button type="button" className="text-action" onClick={()=>{
              if (advanced.current) { advanced.current.open=true; advanced.current.scrollIntoView({block:"start"}); }
            }}>核对镜头与参考图</button>
          </div>}
          {legacy.size>0 && <div className="video-stale-warning" role="status">
            第 {[...legacy].join("、")} 集仍是旧的本地草稿。建议回分镜工作台选择导演 Skill，生成并采用后再制作视频。
            <button className="text-action" type="button" disabled={saving||queueing} onClick={onOpenBoards}>去分镜工作台</button>{" "}
            {selectedItems.some(item=>legacy.has(item.episodeNumber)) ? "当前选择含旧草稿，提交前需单独确认。" : "旧草稿未选中。"}
          </div>}
          {!focus && plan.current && !!plan.selectedItemIds.length && (plan.directorRevision??undefined)!==directorRevision &&
            <div className="video-stale-warning" role="status">已保留之前的镜头范围和参考图。请重新核对制作清单，附带配音需在导演模式中再次勾选。</div>}
          {!focus && <VideoBatchProgress tasks={tasks} busy={retrying} onRetry={(task) => void retryBatch(task)} onOpenTasks={onOpenTasks} />}
          {focus && (heldBatch || hasActiveTasks) && <div className="video-stale-warning" role="status">
            {heldBatch?"本项目有暂停批次，请打开项目生产清单核对整批重制。":"当前项目有视频制作中，完成后可继续。"}
            <button className="text-action" onClick={onOpenTasks}>查看任务中心</button></div>}
          {continuation ? <section className="video-one-click" aria-label="沿用已完成片段续做整集">
            <div>
              <h2>接着已完成片段制作第{continuation.episodeNumber}集</h2>
              <p>保留前{continuation.reusedCount}条原片，仅新生成剩余{continuation.remainingCount}组，共{continuation.remainingSeconds}秒。完成后自动合成这一集约{continuation.totalSeconds}秒的MP4，不扩展到其他集。</p>
              <p>点击即表示接受沿用这些片段的当前效果；旧任务、暂停记录和审片版保留。续做会消耗文本额度与云机算力，并上传对应参考图。</p>
              {continuationIssue ? <p role="alert">续做前需处理：{continuationIssue}</p> : null}
            </div>
            <button className="button primary" type="button" disabled={cannotContinue} onClick={()=>setReviewAction("continue")}>
              {queueing ? "正在建立续做队列…" : `沿用前${continuation.reusedCount}条，续做本集${continuation.remainingCount}组（消耗额度）`}
            </button>
          </section> : null}
          <section className="video-summary" aria-label="视频生产预检摘要">
            <div><span>镜头组总数</span><strong>{plan.items.length}</strong></div>
            <div><span>资料就绪</span><strong>{plan.items.length-pending.length}</strong></div>
            <div><span>待处理镜头组</span><strong>{pending.length}</strong></div>
            <div><span>本次已选择</span><strong>{selectedIds.length}</strong></div>
          </section>

          {viewAsset!==null&&<VideoAssetMap projectId={plan.projectId} report={report} choices={referenceImageIds}
            initial={viewAsset} activeItem={activeId??undefined} edit={canVisit?openVisit:undefined}
            dismiss={()=>setViewAsset(null)} locate={locate}/>}
          <div ref={inspectionPanel} tabIndex={-1}>
            <VideoInspection report={report} sourceNotes={plan.sourceNotes} episode={episodeFilter} busy={saving||queueing}
              inspectAssets={()=>setViewAsset("")} filterEpisode={filterEpisode} locate={locate}/>
          </div>

          {episodes.size>1 && <section className="dr-episode-scope" aria-label="分集选择">
            <div className="dr-actions">
              <label>查看集数<select aria-label="查看集数" value={episodeFilter} disabled={saving||queueing}
                onChange={event=>filterEpisode(event.target.value)}>
                <option value="">全部 {episodes.size} 集</option>
                {[...episodes].map(([n,part])=><option key={n} value={n}>第 {n} 集 · {part.seconds} 秒 · 已选 {part.selected}/{part.count} 组</option>)}
              </select></label>
              <button className="button secondary compact" disabled={saving||queueing||!episodeFilter} onClick={()=>selectEpisode("only")}>仅选本集</button>
              <button className="button secondary compact" disabled={saving||queueing||!episodeFilter} onClick={()=>selectEpisode("include")}>加入本集</button>
              <button className="button secondary compact" disabled={saving||queueing||!episodeFilter} onClick={()=>selectEpisode("remove")}>移除本集</button>
              <button className="button secondary compact" disabled={saving||queueing||!selectedIds.length} onClick={()=>changeSelection([])}>清空选择</button>
            </div>
            <p role="status"><strong>已选 {includedEpisodes.length} 集 · {selectedIds.length} 组 · 分镜 {selectedItems.reduce((n,item)=>n+item.durationSeconds,0)} 秒</strong>
              {hiddenCount>0 ? <span className="dr-outside">其他集还有 {hiddenCount} 组已选。只做当前集请点「仅选本集」。</span>
                : <span>切换查看集数只筛选下方列表，不改变选中范围。</span>}</p>
          </section>}

          {showSegments && <VideoSegments layout={layout} selected={selectedSet}
            pending={new Set(pending.map(g=>g.item.id))} filter={episodeFilter} comfy={isComfyVideo}
            busy={saving || queueing || !!receiptId || settingsChanged}
            change={ids=>{
              changeSelection(ids);
              setActiveId(ids[0] ?? null);
            }}/>}
          {!!selectedItems.length && <VideoPromptReview
            selected={selectedItems} plan={plan} quote={quote} allowTest={!testScopeMismatch && !testIssue}
            fallback={isComfyVideo ? "H3 提交后由后台编译，当前显示分镜输入。" :
              quote ? "分段预检可核对素材编号和实际组合。" :
              checking ? "正在核对分段…" : unavailable || quoteError ? "请先处理预检问题。" : "当前通道没有分段预览。"}
          />}

          <section className="video-plan-toolbar">
            <div><strong>所选镜头与参考图{dirty ? " · 未保存" : savedScope ? " · 已保存" : ""}</strong>
              <span>保存仅记录当前选择，不会启动生成。</span></div>
            {(!showSegments || !focus) && <button
              className="button secondary compact"
              type="button"
              disabled={!readyItems.length || saving || queueing}
              onClick={() => {
                changeSelection(focus?plan.items.map(item=>item.id):plan.batchItemIds);
                filterEpisode("");
              }}
            >
              <Check size={15} /> {focus?"选中本集全部镜头":"恢复本批全部镜头"}
            </button>}
            {focus&&!showSegments&&<button className="button secondary compact" disabled={!selectedIds.length || saving || queueing}
              onClick={()=>changeSelection([])}>清空选择</button>}
            <button
              className="button primary compact"
              type="button"
              disabled={!selectedIds.length || selectedBlocked.length>0 || saving || queueing || Boolean(selectionIssue)}
              onClick={savePlan}
            >
              {saving ? <LoaderCircle className="spinning" size={15} /> : <Save size={15} />}
              {saving ? "正在保存…" : `保存生产清单 ${selectedIds.length}`}
            </button>
          </section>

          {!selectedIds.length && <div className="video-stale-warning" role="status">
            {showSegments ? "请在上方选择要生成的视频段，或在下方逐组勾选。" : "请在下方逐组勾选。"}
          </div>}
          {!(focus && heldBatch) && selectedIds.length>0 && (!continuation || selectedItems.some(item=>item.episodeNumber!==continuation.episodeNumber)) && (!plan.batchSubmitted || dirty || manualSelection || heldBatch) ? (
          <section className="video-one-click" aria-label="一键生成本批视频">
            <div>
              {blockedStart && <p role="alert">{blockedStart}</p>}
              {requiresFullBatch && <p role="alert">暂停批次只能整批重制，请先恢复本批全部镜头。当前选择不会提交。</p>}
              <h2>{heldBatch ? "按完整角色参考重新制作本批" : manualSelection ? "生成所选视频" : "一键生成本批视频"}</h2>
              <p>{heldBatch ? "旧片和旧队列保留；重新从本批首组生成，不沿用人物错误的旧终帧。" : segmentLabel || `${sequenceLabel}。将按所选参考图制作，提交前可核对每集组号。`}</p>
              <p>{isComfyVideo ? "会消耗文本额度和云机算力，并上传本批参考图。按分镜实际时长，按顺序生成；同场景自动接续终帧，失败时暂停保留进度。" : (checking ? "正在核对素材和费用…" : quoteError || quoteSummary) || `预计 ${requestCount} 条视频，自动管理素材通道。`}</p>
              <p>{requestCount===1 ? "只生成所选片段。" : "所选片段完成后会按原顺序在本机拼接为 MP4。"}可在「成片导出」查看结果。</p>
              {selectedBlocked.length ? <p role="alert">仅以下问题需要处理：{[...new Set(selectedBlocked.flatMap((item) => item.blockingReasons))].join("；")}</p> : null}
              {selectionIssue ? <p role="alert">{selectionIssue}</p> : null}
            </div>
            <button
              className="button primary"
              type="button"
              disabled={cannotGenerate}
              onClick={()=>setReviewAction("selection")}
            >
              {queueing ? <LoaderCircle className="spinning" size={18} /> : <Play size={18} />}
              {queueing ? "正在建立队列…" : heldBatch ? `按完整角色图重制本批（${selectedIds.length} 组，消耗额度）` : segmentLabel && picked ? (picked.length===1 ? "生成第 "+picked[0].number+" 段" :
                picked.length===layout.length ? "生成全部 "+picked.length+" 段" : "生成已选 "+picked.length+" 段") : manualSelection ? `一键生成所选 ${selectedIds.length} 组视频` : `一键生成本批视频（${selectedIds.length} 组）`}
            </button>
            <button className="button secondary compact" type="button" disabled={queueing || saving} onClick={() => {
              if (!dirty || window.confirm("刷新会放弃尚未保存的镜头与参考素材选择。继续刷新吗？")) void loadPlan();
            }}><RefreshCw size={15} />刷新资料</button>
          </section>

          ) : null}
          <details className="video-advanced">
            <summary>可选：先做少量效果测试</summary>
            <div className="video-limited-test">
              <h2>{testEpisode ? "仅试做第 "+testEpisode+" 集开头" : "分集试片"}</h2>
              {testScopeMismatch ? <p>请选中本批某一集的第 1 组。试片从已选范围最早的一集开始。</p> : <>
                <p>只做开头 {testItems.length} 组，完成后自动拼接为审片 MP4。其他组不会启动，已有生产清单保留。</p>
                <p>{testPrice}</p>
              </>}
              <button className="button secondary" type="button" disabled={cannotTest} onClick={()=>setReviewAction("test")}>
                {queueing ? "正在建立测试队列…" : testScopeMismatch ? "试片范围待选择" :
                  "只测试第 "+testEpisode+" 集前 "+testItems.length+" 组（消耗额度）"}
              </button>
              {testIssue && !testScopeMismatch ? <p>{blockedStart || "请先处理开头镜头的缺失资料或参考图状态。"}</p> : null}
            </div>
          </details>
          <details ref={advanced} className="video-advanced" inert={saving || queueing} open={directorRevision !== undefined || !selectedIds.length || selectedBlocked.length > 0 || Boolean(selectionIssue) ? true : undefined}>
            <summary>{directorRevision !== undefined ? "逐镜核对与参考图选择" : "高级：查看镜头、调整参考图或只生成部分视频"}</summary>


          <div className="video-plan-layout">
            <aside key={episodeFilter} className="video-group-list" aria-label="分镜组生产列表">
              {visibleItems.map((item) => {
                const selected = selectedSet.has(item.id);
                const issues = issuesFor(item);
                return (
                  <div className={`video-group-row${activeId === item.id ? " active" : ""}${issues.length ? " blocked" : ""}`} key={item.id}>
                    <input
                      type="checkbox"
                      checked={selected}
                      disabled={!item.ready && !selected}
                      aria-label={`选择第 ${item.episodeNumber} 集镜头组 ${item.groupIndex}`}
                      onChange={() => toggleItem(item)}
                    />
                    <button type="button" onClick={() => setActiveId(item.id)}>
                      <span><b>第 {item.episodeNumber} 集 · 组 {item.groupIndex}</b><small>{legacy.has(item.episodeNumber) ? "旧草稿 · " : ""}{item.durationSeconds} 秒 · {item.aspectRatio} · {item.targetModel}</small></span>
                      <em className={issues.length ? "" : "ready"}>{!issues.length ? `${item.assetReferences.length} 项参考` : `${issues.length} 项待处理`}</em>
                    </button>
                  </div>
                );
              })}
            </aside>

            <article className="video-plan-detail" ref={detailPanel} tabIndex={-1}>
              <div className="vi-nav">
                <span>{activeGroup?.selected?"本组已选":"本组未选"} · 全剧待处理 {pending.length} 组</span>
                {nextProblem && <button type="button" onClick={()=>locate(nextProblem)}>
                  {selectedPending.length?"下个已选问题":"下个问题"}
                </button>}
                <button type="button" onClick={()=>{
                  inspectionPanel.current?.focus({preventScroll:true});
                  inspectionPanel.current?.scrollIntoView({block:"start"});
                }}>返回预检 ↑</button>
              </div>
              {lastCopy && <div className="vi-undo" role="status">
                <span>{lastCopy.label} · 未保存</span>
                <button type="button" className="text-action" onClick={()=>{
                  setReferenceImageIds(lastCopy.previous);
                  setDirty(lastCopy.dirty);
                  setLastCopy(null);
                }}>{lastCopy.single?"撤销本组选图":"撤销复用"}</button>
              </div>}
              {activeItem ? (
                <>
                  <header>
                    <div>
                      <span>第 {activeItem.episodeNumber} 集《{activeItem.episodeTitle}》</span>
                      <h2>镜头组 {activeItem.groupIndex} · 第 {activeItem.sceneIndex} 场</h2>
                      <p>{activeItem.purpose}</p>
                    </div>
                    <strong className={issuesFor(activeItem).length ? "blocked" : "ready"}>{issuesFor(activeItem).length ? "待处理" : "镜头资料齐全"}</strong>
                  </header>

                  {issuesFor(activeItem).length ? (
                    <section className="video-blockers">
                      <h3><CircleAlert size={16} /> 生成前必须处理</h3>
                      {issuesFor(activeItem).map(({message,assetId}) =>
                        <p key={JSON.stringify([assetId,message])} data-focus-asset={assetId} tabIndex={assetId?-1:undefined}>
                          {message}
                          {assetId&&!activeItem.assetReferences.some(ref=>ref.assetId===assetId)&&
                            <>
                              <button className="va-open" type="button" onClick={()=>setViewAsset(assetId)}>
                                核对资产 · {assetId.slice(-8)}
                              </button>
                              {canVisit&&activeGroup&&<button className="va-open av-open" type="button"
                                onClick={()=>openVisit(activeGroup,assetId)}>编辑关联资产</button>}
                            </>}
                        </p>)}
                    </section>
                  ) : null}

                  <section className="video-reference-section">
                    <h3><ImageIcon size={16} /> 镜头级状态参考图</h3>
                    {activeItem.assetReferences.length ? (
                      <div className="video-reference-grid">
                        {activeItem.assetReferences.map((reference) => {
                          const selectedImageId = chosenImageId(reference,referenceImageIds[activeItem.id]);
                          const selectedImage = reference.availableImages.find(image=>image.id===selectedImageId);
                          const unavailable = plan.unavailableImages?.[reference.assetId] ?? {};
                          const problem = unavailable[selectedImageId] || (!selectedImageId ? "请选择状态图" :
                            !selectedImage && reference.availableImages.length ? "所选版本已失效" : "");
                          const master = selectedImage?.identityMasterUrl ?? reference.identityMasterUrl;
                          return (
                            <div key={reference.assetId} tabIndex={-1} data-focus-asset={reference.assetId} className={problem?"vi-pending":""}>
                              <div className="vi-photo">
                                {problem ? <span className="vi-warning">{problem}</span> : <>
                                  <img src={selectedImage?.url??reference.imageUrl} alt={reference.name+"镜头状态参考图"} loading="lazy"/>
                                  {master && <img className="vi-master" src={master} alt={reference.name+"绑定的身份母版"} loading="lazy"/>}
                                </>}
                              </div>
                              <span><b>{reference.name}</b><small>{KIND_LABEL[reference.kind]} · {reference.direct ? "直接命中" : "场次关联"}</small>
                                {!problem && master && <small>已绑定身份母版</small>}
                              </span>
                              {reference.availableImages.length > 1 || reference.requiresStateSelection || problem ? (
                                <label className="video-reference-picker">
                                  <span>本镜头使用</span>
                                  <select
                                    aria-label={`${reference.name}镜头组${activeItem.groupIndex}状态参考图`}
                                    data-asset={reference.assetId}
                                    value={selectedImageId}
                                    onChange={(event) => selectReferenceImage(
                                      activeItem.id,
                                      reference.assetId,
                                      event.target.value,
                                    )}
                                  >
                                    {reference.requiresStateSelection ? <option value="">请选择状态图</option> : null}
                                    {selectedImageId && !selectedImage && <option disabled value={selectedImageId}>所选版本已失效</option>}
                                    {reference.availableImages.map((image) => (
                                      <option value={image.id} key={image.id} disabled={!!unavailable[image.id]}>
                                        {image.label}{unavailable[image.id] ? " · "+unavailable[image.id] :
                                          plan.current && plan.referenceImageIds[activeItem.id]?.[reference.assetId]===image.id ? " · 已保存" : ""}
                                      </option>
                                    ))}
                                  </select>
                                </label>
                              ) : null}
                              <button type="button" className="va-open" onClick={()=>setViewAsset(reference.assetId)}
                                aria-label={"查看"+reference.name+"的关联镜头"}>查看关联镜头</button>
                              {canVisit&&activeGroup&&<button type="button" className="va-open av-open"
                                aria-label={"编辑"+reference.name+"关联资产"} onClick={()=>openVisit(activeGroup,reference.assetId)}>
                                编辑关联资产
                              </button>}
                              {!problem && selectedImage && reference.availableImages.length>1 && <VideoReferenceCopy
                                key={activeItem.id} source={activeItem} reference={reference} image={selectedImage}
                                report={report} choices={referenceImageIds}
                                apply={ids=>{
                                  const next = {...referenceImageIds};
                                  for (const id of ids) next[id]={...next[id],[reference.assetId]:selectedImage.id};
                                  setLastCopy({previous:referenceImageIds,dirty,
                                    label:reference.name+" · "+selectedImage.label+" 已复用到 "+ids.length+" 组"});
                                  setReferenceImageIds(next);
                                  setDirty(true);
                                }}
                              />}
                            </div>
                          );
                        })}
                      </div>
                    ) : <p className="video-empty-reference">当前镜头没有可用的资产主参考图。</p>}
                  </section>

                  <section className="video-prompt-section">
                    <h3><ListVideo size={16} /> {activeClip ? `${quote?.template} · 本段 ${activeClip.seconds} 秒 · 预计 ¥${(activeClip.priceFen/100).toFixed(2)}` :
                      "分镜原稿 · "+sourceLabel(activeItem,plan)}</h3>
                    {!activeClip && <small>{isComfyVideo ? "H3 提交后另行编译。" : activeGroup?.selected ? "当前显示原稿，尚无分段预检。" : "此组未选中。"}</small>}
                    <pre>{activeClip?.prompt ?? plan.promptSources[activeItem.id].text}</pre>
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
          ) : tunnel?.provider==="asset-library" && projectId ? (
            libraryUnavailable ? <p role="status">平台素材库尚未就绪，请联系管理员。你仍可编辑并保存制作清单。</p> : missingMedia ? <p role="status">请先在上方准备本批素材，完成后即可生成。</p> : null
          ) : (
            <p>参考素材由平台统一处理。</p>
          )}

          <footer className="video-next-step">
            <Film size={21} />
            <div>
              <strong>{videoModelConfigured ? "视频模型已配置" : "视频服务暂不可用"}</strong>
              <p>{videoModelConfigured
                ? isComfyVideo
                  ? `${sequenceLabel}，将顺序提交 ${requestCount} 条按实际分镜时长制作的 H3 视频。`
                  : libraryUnavailable ? "请联系管理员核对平台素材库。" : quoteError || quoteSummary || `已选 ${selectedIds.length} 个分镜组，预计提交 ${requestCount} 条视频。`
                : "请联系管理员检查视频服务。"}</p>
            </div>
          </footer>
          </details>
        </>
      )}
    </main>
  );
}
