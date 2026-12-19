import { inspectCard, wrongPortrait } from "../lib/cardLayout";
import {DirectorAssetRecall} from "./DirectorAssetRecall";
import type {DirectorHold} from "../lib/directorReturn";
import type {AssetVisit,PhotoChoice} from "../lib/videoAssetReturn";
import { Modal } from "./Modal";
import { DirectorAssets, imageAdvice } from "./DirectorAssets";
import { readReview, type ImageCheck } from "./directorData";
import {
  ArrowLeft,
  Boxes,
  BookOpenText,
  Calculator,
  Check,
  CheckCircle2,
  Crown,
  Cuboid,
  Image as ImageIcon,
  ImageOff,
  ListChecks,
  LoaderCircle,
  Map as MapIcon,
  Palette,
  RefreshCw,
  Save,
  ShieldCheck,
  Sparkles,
  UserRound,
  X,
} from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import {
  getAssetAutomation, startAssetAutomation, pauseAssetAutomation,
  confirmAssetBatchPlan,
  createAssetIdentityMaster,
  enrichAssetLibrary,
  extractAssetLibrary,
  generateAssetReferenceImage,
  getAssetBatchPlan,
  getAssetLibrary,
  request,
  getProjectTasks,
  getScreenplay,
  getStoryboards,
  queueAssetBatchPlan,
  saveAssetLibrary,saveVideoAssetCard,
  setPrimaryAssetReferenceImage,
} from "../lib/api";
import {
  assetAspectRatio,
  assetStandardSignature,
  COSTUME_ERA_OPTIONS,
  DEFAULT_ASSET_STANDARD,
  isCollectiveCharacter,
  VISUAL_STANDARD_OPTIONS,
} from "../lib/assetStandards";
import {
  assetTemplate,
  compileAssetPrompt,
  type CompiledAssetPrompt,
} from "../lib/assetPromptCompiler";
import type {
  AssetAutomation,
  AssetBatchPlan,
  AssetItem, EpisodeFocus,
  AssetKind,
  AssetLibrary,
  AssetVisualStandard,
  CostumeEra,
  Project,
  ProjectTask,
  Screenplay,
  Storyboard,
} from "../types";

interface AssetWorkspaceProps {
  visit?:AssetVisit;
  recall?:DirectorHold;
  onChoosePhoto?:(choice:PhotoChoice)=>void;
  focus?: EpisodeFocus;
  showFull?:()=>void;
  director?: boolean;
  project: Project | null;
  onBack: () => void;
  onOpenScreenplay: () => void;
  onOpenVideo?: () => void;
  onOpenBoards?: () => void;
  onAssetsReady: () => Promise<void>;
  imageModelConfigured: boolean;
}

const KIND_META: Record<AssetKind, { label: string; icon: typeof UserRound }> = {
  character: { label: "角色", icon: UserRound },
  scene: { label: "场景", icon: MapIcon },
  prop: { label: "物品", icon: Cuboid },
};

function latestStoryboardTime(storyboards: Storyboard[]) {
  return storyboards.reduce<string | null>(
    (latest, item) => (!latest || item.updatedAt > latest ? item.updatedAt : latest),
    null,
  );
}

function itemReady(item: AssetItem) {
  if (isCollectiveCharacter(item.kind, item.name, item.visualAnchor)) {
    return Boolean(item.referencePrompt.trim());
  }
  return Boolean(
    item.description.trim()
    && item.visualAnchor.trim()
    && item.continuityNotes.trim()
    && item.referencePrompt.trim(),
  );
}

function promptUsesCurrentStandard(item: AssetItem, settings: AssetLibrary["standard"]) {
  return item.promptStandardSignature === assetStandardSignature(settings)
    && item.referencePrompt.includes(assetTemplate(item, settings))
    && (item.kind !== "character" || isCollectiveCharacter(item.kind, item.name, item.visualAnchor)
      || !wrongPortrait.test(item.referencePrompt));
}

function editableLibrarySignature(library: AssetLibrary | null) {
  return JSON.stringify(library ? {
    items: library.items,
    standard: library.standard ?? DEFAULT_ASSET_STANDARD,
  } : null);
}

function formatCost(value: number) {
  return value.toLocaleString("zh-CN", { maximumFractionDigits: 4 });
}

async function cropIdentityPortrait(imageUrl: string) {
  const response = await fetch(imageUrl);
  if (!response.ok) throw new Error("身份母版来源图读取失败");
  const bitmap = await createImageBitmap(await response.blob());
  const legacyMultiPanel = bitmap.width / bitmap.height >= 0.7;
  const analysisCanvas = document.createElement("canvas");
  analysisCanvas.width = bitmap.width;
  analysisCanvas.height = bitmap.height;
  const analysisContext = analysisCanvas.getContext("2d", {
    willReadFrequently: true,
  });
  if (!analysisContext) {
    bitmap.close();
    throw new Error("当前浏览器无法分析身份母版来源图");
  }
  analysisContext.drawImage(bitmap, 0, 0);
  const firstRowBoundary = Math.round(bitmap.height / 3);
  const seamWidth = Math.round(bitmap.width * 2 / 3);
  const rowAbove = analysisContext.getImageData(
    0,
    firstRowBoundary - 2,
    seamWidth,
    1,
  ).data;
  const rowBelow = analysisContext.getImageData(
    0,
    firstRowBoundary + 2,
    seamWidth,
    1,
  ).data;
  let seamDifference = 0;
  for (let index = 0; index < rowAbove.length; index += 4) {
    seamDifference += Math.abs(rowAbove[index] - rowBelow[index]);
    seamDifference += Math.abs(rowAbove[index + 1] - rowBelow[index + 1]);
    seamDifference += Math.abs(rowAbove[index + 2] - rowBelow[index + 2]);
  }
  const twoColumnThreeRowGrid = legacyMultiPanel
    && seamDifference / (seamWidth * 3) > 20;
  const panelWidth = bitmap.width * (
    twoColumnThreeRowGrid ? 1 / 2 : legacyMultiPanel ? 2 / 3 : 1 / 2
  );
  const panelHeight = bitmap.height * (
    twoColumnThreeRowGrid ? 1 / 3 : legacyMultiPanel ? 2 / 3 : 1 / 2
  );
  const cropSize = Math.min(
    panelWidth * (twoColumnThreeRowGrid ? 0.72 : legacyMultiPanel ? 0.72 : 0.88),
    panelHeight * (twoColumnThreeRowGrid ? 0.81 : 0.58),
  );
  const centerX = panelWidth * (twoColumnThreeRowGrid ? 0.64 : 0.5);
  const centerY = panelHeight * (
    twoColumnThreeRowGrid ? 0.48 : legacyMultiPanel ? 0.36 : 0.34
  );
  const sourceX = Math.max(0, Math.min(bitmap.width - cropSize, centerX - cropSize / 2));
  const sourceY = Math.max(0, Math.min(bitmap.height - cropSize, centerY - cropSize / 2));
  const canvas = document.createElement("canvas");
  canvas.width = 640;
  canvas.height = 640;
  const context = canvas.getContext("2d");
  if (!context) {
    bitmap.close();
    throw new Error("当前浏览器无法创建身份母版");
  }
  context.drawImage(
    bitmap,
    sourceX,
    sourceY,
    cropSize,
    cropSize,
    0,
    0,
    canvas.width,
    canvas.height,
  );
  bitmap.close();
  return canvas.toDataURL("image/png");
}

function useReviewedImages(projectId?: string, updatedAt?: string) {
  const [check, setCheck] = useState<{id: string; stamp: string; version?: string; message?: string; checks?: ImageCheck[]}>();
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    setCheck(undefined);
    if (!projectId || !updatedAt) return;
    let live = true;
    const scope = {id: projectId, stamp: updatedAt};
    readReview(projectId, true).then(review => {
      if (!live) return;
      const step = review.steps[3];
      if (step.viewed !== updatedAt) {
        setCheck({...scope, message: "资产清单已更新，请刷新页面后重新核对。"});
      } else {
        setCheck({...scope, version: step.version, message: step.imageWarning, checks: step.imageChecks});
      }
    }).catch(() => {
      if (live) setCheck({...scope, message: "暂时无法读取本机参考图，请重试。"});
    });
    return () => { live = false; };
  }, [projectId, updatedAt, attempt]);
  const current = check && check.id === projectId && check.stamp === updatedAt ? check : undefined;
  const preview = (url: string) => current?.version
    ? url + (url.includes("?") ? "&" : "?") + "review=" + current.version
    : url;
  return {current, preview, retry: () => setAttempt(n => n + 1)};
}

export function AssetWorkspace({
  director = false, focus, showFull, visit, onChoosePhoto, recall,
  project,
  onBack,
  onOpenScreenplay,
  onAssetsReady,
  onOpenVideo,
  onOpenBoards,
  imageModelConfigured,
}: AssetWorkspaceProps) {
  const [screenplay, setScreenplay] = useState<Screenplay | null>(null);
  const [storyboards, setStoryboards] = useState<Storyboard[]>([]);
  const [library, setLibrary] = useState<AssetLibrary | null>(null);
  const [savedSignature, setSavedSignature] = useState("");
  const [kind, setKind] = useState<AssetKind>("character");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [visitError,setVisitError]=useState("");
  const [loading, setLoading] = useState(true);
  const [extracting, setExtracting] = useState(false);
  const [enriching, setEnriching] = useState(false);
  const [saving, setSaving] = useState(false);
  const [generatingId, setGeneratingId] = useState<string | null>(null);
  const [previewImageId, setPreviewImageId] = useState<string | null>(null);
  const [lightboxOpen, setLightboxOpen] = useState(false);
  const [settingPrimary, setSettingPrimary] = useState(false);
  const [buildingIdentityMaster, setBuildingIdentityMaster] = useState(false);
  const [stateDrafts, setStateDrafts] = useState<Record<string,{label:string;prompt:string}>>({});
  const [promptPreview, setPromptPreview] = useState<{
    assetId: string;
    compiled: CompiledAssetPrompt;
  } | null>(null);
  const [batchPlan, setBatchPlan] = useState<AssetBatchPlan | null>(null);
  const [batchTasks, setBatchTasks] = useState<ProjectTask[]>([]);
  const [batchOpen, setBatchOpen] = useState(false);
  const [batchSelectedIds, setBatchSelectedIds] = useState<string[]>([]);
  const [batchReviewId, setBatchReviewId] = useState<string | null>(null);
  const [batchReviewedIds, setBatchReviewedIds] = useState<string[]>([]);
  const [batchAcknowledged, setBatchAcknowledged] = useState(false);
  const [batchSaving, setBatchSaving] = useState(false);
  const [batchQueueing, setBatchQueueing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [automation, setAutomation] = useState<AssetAutomation | null>(null);
  const [automationStarting, setAutomationStarting] = useState(false);
  const [confirmBatch, setConfirmBatch] = useState<{
    projectId:string; version:string; items:AssetItem[]; label:string; episode?:number;
  } | null>(null);
  const automationStartLock = useRef(false);
  const [automationPollingError, setAutomationPollingError] = useState<string | null>(null);
  const projectScope = useRef(project?.id);
  projectScope.current = project?.id;
  const automationActive = automation?.status === "preparing" || automation?.status === "generating";
  const automationBusy = automationActive || automationStarting;
  const images = useReviewedImages(!automationBusy && screenplay?.status === "approved" ? project?.id : undefined, library?.updatedAt);
  const checks = useMemo(() => new Map(images.current?.checks?.map(c=>[c.assetId,c])),[images.current?.checks]);
  const editor = useRef<HTMLElement>(null);
  const gallery = useRef<HTMLDivElement>(null);
  const writing = automationStarting || extracting || enriching || saving || !!generatingId
    || settingPrimary || buildingIdentityMaster || batchSaving || batchQueueing;


  useEffect(() => {
    setConfirmBatch(null);
    if (!project) {
      setLoading(false);
      setScreenplay(null);
      setStoryboards([]);
      setLibrary(null);
      setBatchPlan(null);
      setBatchTasks([]);
      setAutomation(null);
      return;
    }
    let active = true;
    setAutomationStarting(false);
    automationStartLock.current = false;
    setAutomation(null);
    setLoading(true);
    setError(null);
    Promise.all([
      getScreenplay(project.id),
      getStoryboards(project.id),
      getAssetLibrary(project.id),
      getAssetBatchPlan(project.id),
      getProjectTasks(project.id),
      getAssetAutomation(project.id),
    ])
      .then(([screenplayResult, storyboardResult, libraryResult, batchPlanResult, taskResult, automationResult]) => {
        if (!active) return;
        setScreenplay(screenplayResult);
        setStoryboards(storyboardResult);
        setLibrary(libraryResult);
        setSavedSignature(editableLibrarySignature(libraryResult));
        if(visit){
          const matching=libraryResult?.items.filter(a=>a.id===visit.assetId)??[];
          const target=matching[0];
          const board=storyboardResult.find(b=>b.episodeNumber===visit.episodeNumber);
          if(visit.projectId!==project.id || board?.projectId!==project.id ||
            board.contentVersion!==visit.contentVersion || board.screenplayUpdatedAt!==screenplayResult?.updatedAt ||
            !board.groups.some(g=>g.index===visit.groupIndex)){
            setVisitError("原镜头的分镜版本已变化，请返回视频预检重新核对。");
          }else if(!libraryResult || libraryResult.projectId!==project.id || libraryResult.updatedAt!==visit.libraryVersion){
            setVisitError("资产库已更新，请返回视频预检核对变化后重新打开。");
          }else if(matching.length!==1||target.name!==visit.name||target.kind!==visit.kind){
            setVisitError("无法唯一确定这个资产，未打开其他同名项。");
          }else{
            setKind(target.kind);
            setSelectedId(target.id);
            setPreviewImageId(visit.imageId||null);
          }
        }else setSelectedId(libraryResult?.items[0]?.id ?? null);
        setBatchPlan(batchPlanResult);
        setBatchTasks(taskResult);
        setAutomation(automationResult);
      })
      .catch((loadError: unknown) => {
        if (active) {
          setError(loadError instanceof Error ? loadError.message : "资产工作台读取失败");
        }
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [project?.id,visit]);

  useEffect(() => {
    if (!project || !automationActive) return;
    let stopped = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const poll = async () => {
      try {
        const [state, currentLibrary, tasks] = await Promise.all([
          getAssetAutomation(project.id), getAssetLibrary(project.id), getProjectTasks(project.id),
        ]);
        if (stopped) return;
        const latestLibrary = state && !['preparing', 'generating'].includes(state.status)
          ? await getAssetLibrary(project.id) : currentLibrary;
        if (stopped) return;
        setAutomation(state); setBatchTasks(tasks); setAutomationPollingError(null);
        if (latestLibrary) { setLibrary(latestLibrary); setSavedSignature(editableLibrarySignature(latestLibrary)); }
      } catch (e: unknown) {
        if (!stopped) setAutomationPollingError(e instanceof Error ? e.message : '进度读取失败，后台任务会继续保存。');
      }
      if (!stopped) timer = setTimeout(poll, 1500);
    };
    void poll();
    return () => { stopped = true; clearTimeout(timer); };
  }, [project?.id, automationActive]);

  const currentStoryboardUpdatedAt = useMemo(
    () => latestStoryboardTime(storyboards.filter((item) => item.screenplayUpdatedAt === screenplay?.updatedAt)),
    [storyboards, screenplay?.updatedAt],
  );
  const focusedBoard = focus && storyboards.find(board=>board.projectId===focus.projectId &&
    board.episodeNumber===focus.episodeNumber && board.contentVersion===focus.contentVersion &&
    board.screenplayUpdatedAt===screenplay?.updatedAt && screenplay.status==="approved");
  // Scope browsing only. A write always preserves the full shared library.
  const visibleAssets = useMemo(()=>{
    const items=library?.items ?? [];
    if(visit)return items.filter(a=>a.id===visit.assetId&&a.kind===visit.kind&&a.name===visit.name);
    if(!focus)return items;
    if(!focusedBoard)return [];
    const bound = new Set(focusedBoard.groups.flatMap(g=>g.authoredAssetIds ?? []));
    return items.filter(item=>bound.has(item.id) || item.appearances.some(place=>
      Number(place.match(/第\s*(\d+)\s*集/)?.[1])===focus.episodeNumber));
  },[focus,focusedBoard,library,visit]);
  const filteredItems = useMemo(
    () => visibleAssets.filter((item) => item.kind === kind),
    [kind, visibleAssets],
  );
  const selectedItem = filteredItems.find((item) => item.id === selectedId) ?? filteredItems[0] ?? null;
  const stateDraft = selectedItem && stateDrafts[selectedItem.id];
  const stateLabel = stateDraft?.label ?? "";
  const statePrompt = stateDraft?.prompt ?? "";
  const hasDrafts = Object.keys(stateDrafts).length > 0;
  function editState(label:string, prompt:string) {
    if (!selectedItem) return;
    setStateDrafts(current => {
      const next = {...current};
      if (label || prompt) next[selectedItem.id] = {label,prompt};
      else delete next[selectedItem.id];
      return next;
    });
  }
  const primaryImage = selectedItem?.referenceImages.find(
    (image) => image.id === selectedItem.primaryReferenceImageId,
  ) ?? selectedItem?.referenceImages[0] ?? null;
  const newest = selectedItem?.referenceImages.at(-1);
  const pendingCard = selectedItem?.status === "draft" && newest?.role === "asset-card"
    && newest.taskId && library && newest.prompt === compileAssetPrompt(selectedItem, library.standard).prompt
    ? newest : null;
  const previewImage = selectedItem?.referenceImages.find(
    (image) => image.id === previewImageId,
  ) ?? pendingCard ?? primaryImage;
  const previewVersion = previewImage
    ? (selectedItem?.referenceImages.findIndex((image) => image.id === previewImage.id) ?? -1) + 1
    : 0;
  const selectedIsCollective = selectedItem
    ? isCollectiveCharacter(selectedItem.kind, selectedItem.name, selectedItem.visualAnchor)
    : false;
  const singleCharacter = selectedItem?.kind === "character" && !selectedIsCollective;
  const imageCheck = selectedItem && checks.get(selectedItem.id);
  const checking = !imageCheck || !images.current?.version;
  const missingPrimary = imageCheck?.primary === "missing";
  const unavailable = checking || (previewImage && imageCheck?.missingHistory?.includes(previewImage.id))
    || (missingPrimary && previewImage?.id === primaryImage?.id);
  const missingMaster = imageCheck?.activeMasterMissing
    || (imageCheck?.master === "missing" && imageCheck.masterId === selectedItem?.identityMasterId);
  const identityMaster = selectedItem?.identityMasters.find(
    (master) => master.id === selectedItem.identityMasterId,
  ) ?? null;
  const canGenerateAssetCard = Boolean(
    selectedItem
    && (
      selectedItem.kind !== "character"
      || selectedIsCollective
      || selectedItem.referenceImages.length === 0
    ),
  );
  const dirty = Boolean(library && editableLibrarySignature(library) !== savedSignature);
  const activeStandard = library?.standard ?? DEFAULT_ASSET_STANDARD;
  const [report, setReport] = useState<{id:string; warn:boolean; text:string} | null>(null);
  const layout = singleCharacter && previewImage?.role === "asset-card" && report?.id === previewImage.id ? report : null;
  const acceptTemplate = !visit && selectedItem?.status === "draft"
    && previewImage?.role === "asset-card" && !!previewImage.taskId
    && previewImage.prompt === compileAssetPrompt(selectedItem, activeStandard).prompt;
  const [repair, setRepair] = useState<{pid:string; aid:string; id:string} | null>(null);
  useEffect(() => {
    setRepair(null);
    setGeneratingId(null);
  }, [project?.id]);
  useEffect(() => {
    if (!repair || repair.pid !== project?.id) return;
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout>;
    async function check(job: NonNullable<typeof repair>) {
      try {
        const tasks = await getProjectTasks(job.pid);
        if (cancelled) return;
        setBatchTasks(tasks);
        const task = tasks.find(t => t.id === job.id);
        if (!task) throw new Error("请在任务中心核对重绘记录，避免重复提交");
        if (task.status === "queued" || task.status === "running") {
          timer = setTimeout(() => void check(job), 3000);
          return;
        }
        if (task.status !== "completed") throw new Error(task.error || "重绘未完成，原图已保留");
        const result = await getAssetLibrary(job.pid);
        if (cancelled) return;
        const image = result?.items.find(a => a.id === job.aid)?.referenceImages.find(img => img.id === job.id);
        if (dirty || !result || !image) throw new Error("重绘已完成，请核对未保存的修改后重新打开资产页查看新版本");
        setLibrary(result);
        setSavedSignature(editableLibrarySignature(result));
        setBatchPlan(current => current ? { ...current, current: false } : current);
        if (selectedItem?.id === job.aid) setPreviewImageId(image.id);
        setNotice("重绘完成，请检查新版。采用前保留原主图。");
      } catch (e) {
        if (cancelled) return;
        setNotice(null);
        setError(e instanceof Error ? e.message : "请在任务中心查看重绘进度");
      }
      setRepair(null);
      setGeneratingId(null);
    }
    void check(repair);
    return () => { cancelled = true; clearTimeout(timer); };
  }, [repair, project?.id, selectedItem?.id, dirty]);
  async function repairCard() {
    if (!project || !library || !selectedItem || writing || dirty || automationBusy || !selectedItem.primaryReferenceImageId) return;
    setGeneratingId(selectedItem.id);
    setError(null);
    setNotice(null);
    try {
      const [task] = await request<ProjectTask[]>(`/api/projects/${project.id}/assets/recast`, {
        method: "POST",
        body: JSON.stringify({ requestId: crypto.randomUUID(), expectedUpdatedAt: library.updatedAt,
          sourceImages: { [selectedItem.id]: selectedItem.primaryReferenceImageId },
          reason: "按项目固定模板纠正资产卡版式", repairLayout: true }),
      });
      if (projectScope.current !== project.id) return;
      setRepair({pid: project.id, aid: selectedItem.id, id: task.id});
      setNotice("已提交重绘，可在任务中心查看进度。");
    } catch (e) {
      if (projectScope.current !== project.id) return;
      setGeneratingId(null);
      setError(e instanceof Error ? e.message : "请先在任务中心核对是否已提交");
    }
  }
  const selectedStandard = VISUAL_STANDARD_OPTIONS.find(
    (option) => option.id === activeStandard.visualStandard,
  ) ?? VISUAL_STANDARD_OPTIONS[0];
  const selectedCostumeEra = COSTUME_ERA_OPTIONS.find(
    (option) => option.id === activeStandard.costumeEra,
  ) ?? COSTUME_ERA_OPTIONS[0];
  const confirmedCount = library?.items.filter((item) => item.status === "confirmed").length ?? 0;
  const generatedCount = library?.items.filter((item) => item.referenceImages.length > 0).length ?? 0;
  const stalePromptCount = library?.items.filter(
    (item) => !promptUsesCurrentStandard(item, activeStandard),
  ).length ?? 0;
  const eligibleBatchItems = useMemo(
    () => library?.items.filter((item) => (
      item.status === "confirmed"
      && itemReady(item)
      && promptUsesCurrentStandard(item, activeStandard)
      && !(
        item.kind === "character"
        && !isCollectiveCharacter(item.kind, item.name, item.visualAnchor)
        && item.referenceImages.length > 0
      )
    )) ?? [],
    [activeStandard, library],
  );
  const selectedBatchItems = useMemo(() => {
    const selected = new Set(batchSelectedIds);
    return library?.items.filter((item) => selected.has(item.id)) ?? [];
  }, [batchSelectedIds, library]);
  const batchReviewItem = library?.items.find((item) => item.id === batchReviewId) ?? selectedBatchItems[0] ?? null;
  const batchCostSamples = useMemo(
    () => library?.items.flatMap((item) => item.referenceImages)
      .map((image) => image.cost)
      .filter((cost): cost is number => cost !== null) ?? [],
    [library],
  );
  const estimatedUnitCost = batchCostSamples.length
    ? batchCostSamples.reduce((total, cost) => total + cost, 0) / batchCostSamples.length
    : null;
  const estimatedTotalCost = estimatedUnitCost === null
    ? null
    : estimatedUnitCost * selectedBatchItems.length;
  const reviewedSet = useMemo(() => new Set(batchReviewedIds), [batchReviewedIds]);
  const allSelectedReviewed = selectedBatchItems.length > 0
    && selectedBatchItems.every((item) => reviewedSet.has(item.id));
  const batchSelectionMatchesPlan = Boolean(
    batchPlan?.current
    && batchPlan.items.length === selectedBatchItems.length
    && batchPlan.items.every((item) => batchSelectedIds.includes(item.assetId)),
  );
  const latestBatchId = batchTasks.find((task) => task.type === "asset-image" && task.batchId)?.batchId;
  const latestBatchTasks = latestBatchId
    ? batchTasks.filter((task) => task.batchId === latestBatchId)
    : [];
  const latestBatchCompleted = latestBatchTasks.filter((task) => task.status === "completed").length;
  const latestBatchActive = latestBatchTasks.filter((task) => task.status === "queued" || task.status === "running").length;
  const latestBatchNeedsAction = latestBatchTasks.length - latestBatchCompleted - latestBatchActive;
  // Manually selected batches do not enter the one-click automation loop.
  // Fetch tasks first, then read the committed versions. Never overwrite edits.
  const [batchReadError, setBatchReadError] = useState(false);
  const watchBatch = latestBatchActive > 0 && !automationBusy && !writing && !dirty && !hasDrafts && !loading;
  useEffect(() => {
    if (!project || !watchBatch || !latestBatchId) return;
    const pid = project.id;
    let stopped = false;
    let timer: ReturnType<typeof setTimeout>;
    const poll = async () => {
      try {
        const tasks = await getProjectTasks(pid);
        if (stopped) return;
        const group = tasks.filter(t => t.type === "asset-image" && t.batchId === latestBatchId);
        if (!group.length) throw Error("未找到当前批次");
        if (group.filter(t => t.status === "completed").length !== latestBatchCompleted ||
            !group.some(t => t.status === "queued" || t.status === "running")) {
          const [current, plan] = await Promise.all([getAssetLibrary(pid), getAssetBatchPlan(pid)]);
          if (stopped) return;
          if (current) {
            setLibrary(current);
            setSavedSignature(editableLibrarySignature(current));
            setBatchPlan(plan);
          }
        }
        setBatchReadError(false);
        setBatchTasks(tasks);
      } catch {
        if (!stopped) setBatchReadError(true);
      }
      if (!stopped) timer = setTimeout(poll, 2500);
    };
    timer = setTimeout(poll, 1200);
    return () => { stopped = true; clearTimeout(timer); };
  }, [project?.id, watchBatch, latestBatchId, latestBatchCompleted]);
  const libraryCurrent = Boolean(
    library
    && screenplay
    && library.screenplayUpdatedAt === screenplay.updatedAt
    && library.storyboardUpdatedAt === currentStoryboardUpdatedAt,
  );

  const handleExtract = async () => {
    if (!project || !screenplay || dirty || hasDrafts || writing || automationBusy) return;
    setExtracting(true);
    setError(null);
    setNotice(null);
    try {
      const result = await extractAssetLibrary(project.id, library?.updatedAt, screenplay.updatedAt, currentStoryboardUpdatedAt);
      if (result.updatedAt === library?.updatedAt) {
        setNotice("清单已是最新，已保留确认记录和原有制作清单。");
        return;
      }
      setPromptPreview(null);
      setPreviewImageId(null);
      setLibrary(result);
      setSavedSignature(editableLibrarySignature(result));
      const firstCharacter = result.items.find((item) => item.kind === "character");
      setKind(firstCharacter?.kind ?? result.items[0]?.kind ?? "character");
      setSelectedId(firstCharacter?.id ?? result.items[0]?.id ?? null);
      setBatchPlan((current) => current ? { ...current, current: false } : current);
      await onAssetsReady();
    } catch (extractError) {
      setError(extractError instanceof Error ? extractError.message : "资产整理失败");
    } finally {
      setExtracting(false);
    }
  };

  const updateSelected = (field: keyof AssetItem, value: string) => {
    if (!selectedItem) return;
    setPromptPreview(null);
    setNotice(null);
    setLibrary((current) => current ? {
      ...current,
      items: current.items.map((item) => (
        item.id === selectedItem.id
          ? {
              ...item,
              [field]: value,
              ...(["description", "visualAnchor", "continuityNotes", "referencePrompt"].includes(field)
                ? { promptStandardSignature: "" }
                : {}),
            }
          : item
      )),
    } : current);
  };

  const updateStandard = (
    field: "visualStandard" | "costumeEra",
    value: AssetVisualStandard | CostumeEra,
  ) => {
    setPromptPreview(null);
    setNotice(null);
    setLibrary((current) => current ? {
      ...current,
      standard: { ...(current.standard ?? DEFAULT_ASSET_STANDARD), [field]: value },
    } : current);
    setError(null);
  };

  const handlePreviewPrompt = () => {
    if (!selectedItem) return;
    setError(null);
    setPromptPreview({
      assetId: selectedItem.id,
      compiled: compileAssetPrompt(selectedItem, activeStandard),
    });
  };

  const handleApplyPrompt = () => {
    if (!selectedItem || promptPreview?.assetId !== selectedItem.id) return;
    setLibrary((current) => current ? {
      ...current,
      items: current.items.map((item) => (
        item.id === selectedItem.id
          ? {
              ...item,
              referencePrompt: promptPreview.compiled.prompt,
              promptStandardSignature: assetStandardSignature(activeStandard),
              status: "draft",
            }
          : item
      )),
    } : current);
    setPromptPreview(null);
    setError(null);
  };

  const handleApplyAllPrompts = () => {
    if (!library || !stalePromptCount) return;
    const signature = assetStandardSignature(activeStandard);
    setLibrary({
      ...library,
      items: library.items.map((item) => promptUsesCurrentStandard(item, activeStandard) ? item : ({
        ...item,
        referencePrompt: compileAssetPrompt(item, activeStandard).prompt,
        promptStandardSignature: signature,
        status: "draft",
      })),
    });
    setPromptPreview(null);
    setBatchPlan((current) => current ? { ...current, current: false } : current);
    setError(null);
    setNotice("已按当前标准重编全部过期提示词；请检查后保存资产。");
  };

  const handleEnrichAllAssets = async () => {
    if (!project || !library) return;
    setEnriching(true);
    setError(null);
    setNotice(null);
    try {
      const result = await enrichAssetLibrary(project.id, activeStandard);
      const enrichedById = new Map(result.items.map((item) => [item.id, item]));
      const signature = assetStandardSignature(activeStandard);
      setLibrary((current) => current ? {
        ...current,
        standard: activeStandard,
        items: current.items.map((item) => {
          const enriched = enrichedById.get(item.id);
          if (!enriched) return item;
          const detailed = {
            ...item,
            description: enriched.description,
            visualAnchor: enriched.visualAnchor,
            continuityNotes: enriched.continuityNotes,
            status: "draft" as const,
          };
          return {
            ...detailed,
            referencePrompt: compileAssetPrompt(detailed, activeStandard).prompt,
            promptStandardSignature: signature,
          };
        }),
      } : current);
      setPromptPreview(null);
      setBatchPlan((current) => current ? { ...current, current: false } : current);
      setNotice(`AI 已完善并重编 ${result.items.length} 项资产卡；请抽查后点击“保存资产”。`);
    } catch (enrichError) {
      setError(enrichError instanceof Error ? enrichError.message : "AI 资产卡完善失败");
    } finally {
      setEnriching(false);
    }
  };

  const toggleConfirmation = () => {
    if (!selectedItem) return;
    if (selectedItem.status === "draft") {
      if (!itemReady(selectedItem)) {
        setError("请先补全说明、视觉锚点、连续性约束和生图提示词，再确认资产");
        return;
      }
      if (!promptUsesCurrentStandard(selectedItem, activeStandard)) {
        setError("请先预览并应用当前资产标准生成的完整提示词，再确认资产");
        return;
      }
    }
    setError(null);
    updateSelected(
      "status",
      selectedItem.status === "confirmed" ? "draft" : "confirmed",
    );
  };

  const handleSave = async () => {
    if (!project || !library || (visit&&selectedItem?.id!==visit.assetId)) return;
    setSaving(true);
    setError(null);
    try {
      const result = visit&&selectedItem ? await saveVideoAssetCard(project.id,library,selectedItem,visit)
        : await saveAssetLibrary(project.id, library);
      setLibrary(result);
      setSavedSignature(editableLibrarySignature(result));
      setBatchPlan((current) => current ? { ...current, current: false } : current);
      setNotice(visit?"资产卡已保存，返回视频预检时将核对受影响的镜头。":"资产卡已保存，可以逐项确认后进入生图预检。");
    } catch (saveError) {
      setError(saveError instanceof Error ? saveError.message : "资产保存失败");
    } finally {
      setSaving(false);
    }
  };

  const handleGenerate = async () => {
    if (!project || !selectedItem) return;
    if (!imageModelConfigured) {
      setError("请联系管理员启用图像服务");
      return;
    }
    if (dirty) {
      setError("生图前请先保存当前资产文字修改");
      return;
    }
    if (selectedItem.status !== "confirmed") {
      setError("请先确认资产文字规范再生成参考图");
      return;
    }
    if (!canGenerateAssetCard) {
      setError("单人角色只生成一张初始资产卡，后续请从身份母版生成剧情状态图");
      return;
    }
    setGeneratingId(selectedItem.id);
    setError(null);
    try {
      const result = await generateAssetReferenceImage(project.id, selectedItem.id);
      setLibrary(result);
      setSavedSignature(editableLibrarySignature(result));
      setBatchPlan((current) => current ? { ...current, current: false } : current);
      const updatedItem = result.items.find((item) => item.id === selectedItem.id);
      setPreviewImageId(updatedItem?.referenceImages[updatedItem.referenceImages.length - 1]?.id ?? null);
    } catch (generationError) {
      setError(generationError instanceof Error ? generationError.message : "参考图生成失败");
    } finally {
      setGeneratingId(null);
    }
  };

  const handleCreateIdentityMaster = async () => {
    if (!project || !library || !selectedItem || !previewImage || !singleCharacter || unavailable) return;
    setBuildingIdentityMaster(true);
    setError(null);
    try {
      const imageData = await cropIdentityPortrait(images.preview(previewImage.url));
      const result = await createAssetIdentityMaster(
        project.id,
        selectedItem.id,
        previewImage.id,
        imageData,
        library.updatedAt,
      );
      setLibrary(result);
      setSavedSignature(editableLibrarySignature(result));
      setBatchPlan((current) => current ? { ...current, current: false } : current);
      await onAssetsReady();
    } catch (identityError) {
      setError(identityError instanceof Error ? identityError.message : "身份母版创建失败");
    } finally {
      setBuildingIdentityMaster(false);
    }
  };

  const handleGenerateState = async () => {
    if (!project || !selectedItem || (selectedItem.kind === "character" && !identityMaster)) return;
    if (!stateLabel.trim() || !statePrompt.trim()) {
      setError("请填写剧情状态名称和状态描述");
      return;
    }
    setGeneratingId(selectedItem.id);
    setError(null);
    try {
      const result = await generateAssetReferenceImage(project.id, selectedItem.id, {
        mode: "state",
        stateLabel: stateLabel.trim(),
        statePrompt: statePrompt.trim(),
      });
      setLibrary(result);
      setSavedSignature(editableLibrarySignature(result));
      setBatchPlan((current) => current ? { ...current, current: false } : current);
      const updatedItem = result.items.find((item) => item.id === selectedItem.id);
      setPreviewImageId(updatedItem?.referenceImages.at(-1)?.id ?? null);
      editState("", "");
      await onAssetsReady();
    } catch (generationError) {
      setError(generationError instanceof Error ? generationError.message : "剧情状态图生成失败");
    } finally {
      setGeneratingId(null);
    }
  };

  const handleSetPrimary = async () => {
    if (!project || !library || !selectedItem || !previewImage) return;
    if (dirty) {
      setError("请先保存资产文字修改，再切换主参考图");
      return;
    }
    setSettingPrimary(true);
    setError(null);
    try {
      const result = await setPrimaryAssetReferenceImage(
        project.id,
        selectedItem.id,
        previewImage.id,
        library.updatedAt,
        acceptTemplate,
      );
      setLibrary(result);
      setSavedSignature(editableLibrarySignature(result));
      setBatchPlan((current) => current ? { ...current, current: false } : current);
      setNotice(acceptTemplate ? "已确认新版资产卡并设为主图" : "已设置主参考图");
    } catch (primaryError) {
      setError(primaryError instanceof Error ? primaryError.message : "主参考图设置失败");
    } finally {
      setSettingPrimary(false);
    }
  };

  const openBatchPlan = () => {
    if (dirty) {
      setError("请先保存当前资产修改，再建立批量生产清单");
      return;
    }
    const savedIds = batchPlan?.current
      ? batchPlan.items.map((item) => item.assetId).filter((id) => eligibleBatchItems.some((item) => item.id === id))
      : [];
    const defaultIds = eligibleBatchItems
      .filter((item) => item.referenceImages.length === 0)
      .map((item) => item.id);
    const nextIds = savedIds.length ? savedIds : (defaultIds.length ? defaultIds : eligibleBatchItems.map((item) => item.id));
    setBatchSelectedIds(nextIds);
    setBatchReviewedIds(savedIds);
    setBatchReviewId(nextIds[0] ?? eligibleBatchItems[0]?.id ?? library?.items[0]?.id ?? null);
    setBatchAcknowledged(false);
    setBatchOpen(true);
    setError(null);
  };

  const toggleBatchSelection = (assetId: string) => {
    setBatchSelectedIds((current) => current.includes(assetId)
      ? current.filter((id) => id !== assetId)
      : [...current, assetId]);
    setBatchAcknowledged(false);
  };

  const selectBatchItems = (items: AssetItem[]) => {
    setBatchSelectedIds(items.map((item) => item.id));
    setBatchReviewId(items[0]?.id ?? null);
    setBatchAcknowledged(false);
  };

  const handleConfirmBatchPlan = async () => {
    if (!project || !selectedBatchItems.length || !allSelectedReviewed || !batchAcknowledged) return;
    setBatchSaving(true);
    setError(null);
    try {
      const result = await confirmAssetBatchPlan(project.id, selectedBatchItems.map((item) => item.id));
      setBatchPlan(result);
      setBatchSelectedIds(result.items.map((item) => item.assetId));
      setBatchReviewedIds(result.items.map((item) => item.assetId));
      setBatchAcknowledged(false);
    } catch (batchError) {
      setError(batchError instanceof Error ? batchError.message : "批量生产清单保存失败");
    } finally {
      setBatchSaving(false);
    }
  };

  const handleQueueBatchPlan = async () => {
    if (!project || !batchSelectionMatchesPlan || !batchAcknowledged) return;
    setBatchQueueing(true);
    setError(null);
    try {
      const queuedTasks = await queueAssetBatchPlan(project.id);
      if (projectScope.current !== project.id) return;
      setNotice(null);
      setBatchReadError(false);
      setBatchTasks((current) => [...queuedTasks, ...current]);
      setBatchAcknowledged(false);
      setBatchOpen(false);
    } catch (queueError) {
      setError(queueError instanceof Error ? queueError.message : "生成队列创建失败");
    } finally {
      setBatchQueueing(false);
    }
  };

  const disabledReason = !libraryCurrent ? "请先同步剧本与分镜，再选择要生成的资产。" :
    dirty || hasDrafts ? "请先保存资产修改或处理状态图草稿。" : "";
  const reviewGeneration = (items:AssetItem[], label:string, episode?:number) => {
    if (!project || !library || disabledReason || !items.length || writing || automationBusy) return;
    setConfirmBatch({projectId:project.id,version:library.updatedAt,items,label,episode});
  };
  const handleOneClickAssets = async () => {
    if (!project || !confirmBatch || disabledReason || writing || automationBusy || automationStartLock.current) return;
    setConfirmBatch(null);
    if (confirmBatch.projectId!==project.id || confirmBatch.version!==library?.updatedAt) {
      setError("清单已变化，请重新选择要生成的资产。");
      return;
    }
    automationStartLock.current = true;
    const projectId = project.id;
    setAutomationStarting(true); setError(null); setNotice(null);
    try {
      const state = await startAssetAutomation(projectId, confirmBatch.version,
        confirmBatch.items.map(item=>item.id), confirmBatch.episode);
      if (projectScope.current !== projectId) return;
      setAutomation(state);
    } catch (e: unknown) {
      if (projectScope.current === projectId) setError(e instanceof Error ? e.message : '一键制作未启动，已有资料保留。');
    } finally {
      if (projectScope.current === projectId) { setAutomationStarting(false); automationStartLock.current = false; }
    }
  };
  const handlePauseAutomation = async () => {
    if (!project) return;
    try { setAutomation(await pauseAssetAutomation(project.id)); }
    catch (e: unknown) { setError(e instanceof Error ? e.message : '暂停请求未保存'); }
  };
  function openAsset(item:AssetItem) {
    setKind(item.kind);
    setSelectedId(item.id);
    setPromptPreview(null);
    setPreviewImageId(null);
    setLightboxOpen(false);
    requestAnimationFrame(()=>{
      editor.current?.focus({preventScroll:true});
      editor.current?.scrollIntoView({block:"start"});
    });
  }
  const currentBoards = useMemo(()=>storyboards.filter(item=>item.screenplayUpdatedAt === screenplay?.updatedAt),[storyboards,screenplay?.updatedAt]);
  // The director review reports the entire project. Other episodes must not
  // appear as blockers for this episode, but keep version/read errors visible.
  const inspectHere=focus && images.current?.checks;
  const attention=inspectHere?visibleAssets.filter(item=>{
    const check=checks.get(item.id);
    return !check || imageAdvice(item,check) || check.activeMasterMissing;
  }):[];
  const imageWarning=inspectHere ? (attention.length ?
    "本集有 "+attention.length+" 项待核对，详情见图册。":"") : images.current?.message;
  const boardCount = currentBoards.length;
  const legacyCount = currentBoards.filter(item=>!item.directorSkill && !item.manuallyEdited
    && item.model.startsWith("local-screenplay-compiler")).length;
  const remainingRun = library?.items.filter(item=>!item.referenceImages.length && automation?.assetIds?.includes(item.id)) ?? [];
  const resumeAutomation = automation && ['failed', 'interrupted', 'paused'].includes(automation.status);

  function backToVideo(){
    if(writing)return;
    if((dirty||hasDrafts)&&!window.confirm("放弃当前资产未保存的修改和状态图草稿，返回视频预检吗？已经保存的内容和视频勾选会保留。"))return;
    onBack();
  }
  if(visit&&!loading&&(visitError||!libraryCurrent||!selectedItem||screenplay?.status!=="approved"||automationBusy)){
    return <main className="asset-page">
      <section className="ep-path" role="alert">
        <div><strong>{visit.name} · 暂时无法编辑</strong>
          <p>{visitError||error||(automationBusy?"项目正在制作资产，完成后再核对。":"剧本或资产库与分镜不一致，请先回资产工作台核对。")}</p>
        </div>
        <button className="button secondary compact" disabled={writing} onClick={backToVideo}>返回视频预检</button>
      </section>
    </main>;
  }

  if(focus && !loading && !focusedBoard)return <main className="asset-page">
    <section className="ep-path" role="alert">
      <div><strong>第 {focus.episodeNumber} 集分镜待核对</strong><p>{error || "剧本或分镜版本已变化。请返回分镜工作台重新打开本集。"}</p></div>
      <button className="button secondary compact" onClick={onOpenBoards}>返回分镜工作台</button>
    </section></main>;

  return (
    <main className="asset-page" data-edit-label={hasDrafts ? dirty?"资产资料和状态图草稿":"状态图草稿":"资产资料"} data-director-edit={dirty || hasDrafts} data-director-busy={writing} data-director-view={library?.updatedAt ?? ""} data-director-images={images.current?.version} data-director-pending={automationBusy || hasDrafts || dirty || loading || extracting || enriching || saving || !!generatingId || settingPrimary || buildingIdentityMaster}>
      {visit?<section className="ep-path av-toolbar" aria-label="镜头关联资产">
        <div>
          <strong>第 {visit.episodeNumber} 集第 {visit.groupIndex} 组 · {visit.name} · {KIND_META[visit.kind].label}</strong>
          <p>仅本组选图不改共用资产。保存资产、切换主图或重建母版会影响全剧引用它的镜头。</p>
          {visit.imageId&&selectedItem&&!selectedItem.referenceImages.some(i=>i.id===visit.imageId)&&
            <p role="alert">原选图版本已失效，当前仅展示主图。请返回视频预检重新选图。</p>}
        </div>
        <button className="button secondary compact" type="button" disabled={writing} onClick={backToVideo}>返回视频预检</button>
        <button className="button primary compact" type="button" disabled={!dirty||writing||automationBusy} onClick={handleSave}>
          {saving?"保存中…":"保存本项资产"}
        </button>
      </section>:<header className="asset-page-heading">
        <div>
          <button className="text-action" type="button" onClick={onBack}>
            <ArrowLeft size={15} /> 返回首页
          </button>
          <h1>一致性资产工作台</h1>
          <p>{project?.name ?? "未选择项目"} · 从已确认剧本整理角色、场景与物品视觉规范</p>
        </div>
        <div className={`asset-page-status ${screenplay?.status === "approved" ? "ready" : ""}`}>
          <CheckCircle2 size={16} />
          {screenplay?.status === "approved" ? "剧本已确认" : "等待剧本确认"}
        </div>
      </header>}

      {focus && !loading && <section className="ep-path" aria-label="本集资产">
        <div><strong>第 {focus.episodeNumber} 集 · 核对资产{library?" · "+visibleAssets.length+" 项":""}</strong>
          <p>{!library?"请先整理项目资产清单，整理后仅显示本集相关项。":
            !visibleAssets.length?"暂无本集出场记录。可打开完整资产库检查，视频预检会按镜头核对实际引用。":
            "按出场记录和导演指定的绑定筛选。修改共用资产会影响引用该资产的其他集。"}
            {automationBusy && " 资产正在制作中。"}</p></div>
        <button className="button secondary compact" disabled={writing} onClick={onOpenBoards}>返回分镜工作台</button>
        <button className="button secondary compact" disabled={writing} onClick={showFull}>完整资产库</button>
        <button className="button primary compact" disabled={!libraryCurrent || writing || automationBusy}
          onClick={onOpenVideo}>预检第 {focus.episodeNumber} 集视频</button>
      </section>}
      {!visit && library && screenplay?.status === "approved" && !automationBusy && <div className="dr-picture-check" data-warning={!!imageWarning}>
        <span role="status">{!focus && imageWarning && "全剧核对 · "}{imageWarning || (images.current
          ? (inspectHere ? "本集资产核对完成。视频预检会按每组镜头检查实际引用。" : "主参考图和身份母版已核对。请检查画面与角色是否一致。")
          : "正在核对本机图片…")}</span>
        <button type="button" className="text-action" onClick={images.retry} disabled={!images.current || writing}>
          <RefreshCw size={14} /> 重新核对图片
        </button>
        {!director && !libraryCurrent &&
          <button type="button" className="button secondary compact" disabled={writing || dirty || hasDrafts} onClick={handleExtract}>
            同步剧本与分镜（不消耗额度）
          </button>}
        {!director && !focus && libraryCurrent && boardCount > legacyCount &&
          <button type="button" className="button secondary compact" disabled={writing} onClick={onOpenVideo}>
            去视频预检
          </button>}
        {!director && !focus && (!boardCount || legacyCount > 0) && <div className="da-boards">
          <span>{legacyCount ? legacyCount+" 集仍是旧草稿，请先核对分镜版本。" : "还没有当前剧本的分镜。可先整理资产，再选择导演 Skill。"}</span>
          <button type="button" className="button secondary compact" disabled={writing} onClick={onOpenBoards}>
            去分镜工作台
          </button>
        </div>}
      </div>}
      {confirmBatch && <Modal className="dr-leave" aria-labelledby="asset-all-title" initialFocus=".secondary" onDismiss={()=>setConfirmBatch(null)}>
        <h2 id="asset-all-title">{confirmBatch.label} · {confirmBatch.items.length} 张</h2>
        <p>{confirmBatch.episode && "第 "+confirmBatch.episode+" 集 · "}只处理下列资产，已有图片保留。共用资产生成后可在其他集复用。</p>
        <div className="da-confirm-list">{confirmBatch.items.map(item=>
          <div key={item.id}>{KIND_META[item.kind].label} · {item.name}</div>)}</div>
        <p>自动完善缺失资料并生图，消耗文本和图片额度。资料格式异常时最多再请求两次。
          {estimatedUnitCost===null ? "暂无图片费用估算。" : "按历史均价估算，图片约 "+formatCost(estimatedUnitCost*confirmBatch.items.length)+"，另计文本费用。"}</p>
        <div className="dr-actions">
          <button type="button" className="button secondary" onClick={()=>setConfirmBatch(null)}>取消</button>
          <button type="button" className="button primary" disabled={writing || automationBusy || !!disabledReason}
            onClick={()=>void handleOneClickAssets()}>确认生成 {confirmBatch.items.length} 张并消耗额度</button>
        </div>
      </Modal>}
      {error && !library ? <p role="alert" className="form-error asset-error">{error}</p> : null}
      {loading ? (
        <section className="asset-gate"><LoaderCircle className="spinning" size={24} /> 正在读取资产工程…</section>
      ) : !project ? (
        <section className="asset-gate">
          <Boxes size={30} />
          <h2>请先选择项目</h2>
          <p>资产库会按项目分别保存在本机。</p>
        </section>
      ) : screenplay?.status !== "approved" ? (
        <section className="asset-gate">
          <Boxes size={30} />
          <h2>需要已确认剧本</h2>
          <p>角色、场景和物品必须以人工确认后的剧本为权威来源。</p>
          <button className="button primary" type="button" onClick={onOpenScreenplay}>返回确认剧本</button>
        </section>
      ) : !library ? (
        <section className="asset-gate asset-empty">
          <Sparkles size={32} />
          <h2>建立第一版一致性资产库</h2>
          <p>从已确认剧本{boardCount ? "和已有分镜" : ""}提取角色、场景与物品。可先检查分集清单和画风，再决定为哪些资产生图。</p>
          <button className="button primary" type="button" disabled={writing || automationBusy} onClick={handleExtract}>
            <Boxes size={17}/>{extracting ? "正在整理…" : "整理资产清单（不消耗额度）"}
          </button>
        </section>
      ) : (
        <>
          {!visit && <div ref={gallery} hidden={automationBusy} inert={writing || automationBusy}>
            {recall&&director&&<DirectorAssetRecall hold={recall} items={visibleAssets}
              checks={checks} open={openAsset} preview={images.preview}/>}
            <DirectorAssets key={project.id+":"+focus?.episodeNumber} initiallyOpen={!director || !!focus}
              boards={currentBoards} generate={reviewGeneration} disabledReason={disabledReason} items={visibleAssets} scopedEpisode={focus?.episodeNumber} checks={checks} selected={selectedItem?.id}
              open={openAsset} preview={images.preview} dirty={dirty}/>
          </div>}
          {error ? <p role="alert" className="form-error asset-error">{error}</p> : null}
          {!visit && (automation || automationStarting) && <section className="asset-auto-panel" aria-label="资产制作进度">
            <div className="asset-auto-actions">
            {automationStarting && <span>正在提交所选资产…</span>}
            {resumeAutomation && remainingRun.length>0 && (!focus || remainingRun.every(a=>visibleAssets.includes(a))) &&
              <button type="button" className="button primary" disabled={automationBusy || writing || !!disabledReason}
                onClick={()=>reviewGeneration(remainingRun,"继续上次任务",focus?.episodeNumber)}>
                继续上次任务 · 剩余 {remainingRun.length} 张
              </button>}
            {automationActive ? <button className="button secondary" disabled={automation?.pauseRequested} onClick={() => void handlePauseAutomation()}>{automation?.pauseRequested ? '当前请求完成后暂停' : '暂停（当前请求完成后生效）'}</button> : null}
            {!imageModelConfigured || error?.includes("一键制作需要先配置") ? <small>请联系管理员启用图像服务</small> : null}</div>
            {automation ? <div className="asset-auto-progress" role="status">
              <strong>{automation.status === 'completed' ? '本批资产已完成' : automation.status === 'preparing' ? '正在自动补齐资产资料' : automation.status === 'generating' ? '正在批量生成参考图' : automation.status === 'paused' ? '已暂停，进度已保存' : '本次制作已停止，已完成内容保留'}</strong>
              {automationActive && automation.progressMessage ? <p>{automation.progressMessage}</p> : null}
              {automationActive && automation.activeAssetNames?.length ? <small>当前处理：{automation.activeAssetNames.join('、')}。正在等待模型回复，无需再点继续。</small> : null}
              <label>资料就绪 {automation.prepared}/{automation.total}<progress max={automation.total || 1} value={automation.prepared} /></label>
              <label>参考图完成 {automation.completed}/{automation.total}<progress max={automation.total || 1} value={automation.completed} /></label>
              <small>正在生成 {automation.running} 项 · 排队/可恢复 {automation.queued} 项 · 失败 {automation.failed} 项</small>
              {automation.error ? <p>{automation.error}</p> : null}
              {automation.preparationProblems?.length ? <details><summary>查看 {automation.pendingPreparation} 项资料问题</summary><ul>{automation.preparationProblems.map((item, index) => <li key={index}>{item.name}：{item.reason}</li>)}</ul></details> : null}
              {automationPollingError ? <p>{automationPollingError} 已保存进度会在连接恢复后刷新。</p> : null}
            </div> : null}
          </section>}
          {!visit&&<section className="asset-toolbar" inert={automationBusy || writing}>
            <div className="asset-kind-tabs" role="tablist" aria-label="资产类型">
              {(Object.entries(KIND_META) as [AssetKind, (typeof KIND_META)[AssetKind]][]).map(([id, meta]) => {
                const Icon = meta.icon;
                const count = visibleAssets.filter((item) => item.kind === id).length;
                return (
                  <button
                    className={kind === id ? "active" : ""}
                    type="button"
                    role="tab"
                    aria-selected={kind === id}
                    onClick={() => {
                      setKind(id);
                      setSelectedId(visibleAssets.find((item) => item.kind === id)?.id ?? null);
                      setPromptPreview(null);
                      setPreviewImageId(null);
                      setLightboxOpen(false);
                    }}
                    key={id}
                  >
                    <Icon size={16} /> {meta.label}<span>{count}</span>
                  </button>
                );
              })}
            </div>
            <details className="asset-manual-actions" open><summary>核对清单与手动制作</summary>
            <div className="asset-toolbar-actions">
              <span className={libraryCurrent ? "asset-version current" : "asset-version stale"}>
                {libraryCurrent ? "与当前剧本/分镜同步" : "剧本或分镜已变化，请重新整理"}
              </span>
              <button className="button secondary compact" type="button" disabled={extracting || dirty || hasDrafts} onClick={handleExtract}>
                {extracting ? <LoaderCircle className="spinning" size={15} /> : <RefreshCw size={15} />}
                重新整理
              </button>
              {!focus&&<>
              <button
                className="button secondary compact"
                type="button"
                disabled={enriching || dirty || hasDrafts || !library.items.length}
                onClick={() => {
                  if (window.confirm("将调用文本模型重写全部资产的说明、特征、连续性约束和提示词，并恢复为待确认。会消耗文本额度，结果需要手动保存。继续吗？")) void handleEnrichAllAssets();
                }}
                title="调用文本模型完善全部角色、场景和道具资产卡；所有资产恢复待确认，参考图保留，不会调用生图模型"
              >
                {enriching ? <LoaderCircle className="spinning" size={15} /> : <Sparkles size={15} />}
                {enriching ? `AI 正在完善 ${library.items.length} 项…` : `AI 完善 ${library.items.length} 项资产卡（消耗文本额度）`}
              </button>
              <button
                className="button secondary compact"
                type="button"
                disabled={!stalePromptCount}
                onClick={() => {
                  if (window.confirm("将重编 " + stalePromptCount + " 项过期提示词，替换这些项目的手写提示词并恢复为待确认。当前标准下的其他提示词保持不变。继续吗？")) handleApplyAllPrompts();
                }}
                title="按当前视觉标准和朝代重编过期提示词，涉及的资产会恢复为待确认"
              >
                <Sparkles size={15} />
                {stalePromptCount ? `重编过期提示词 ${stalePromptCount}` : "提示词已是当前标准"}
              </button>
              <button
                className="button secondary compact"
                type="button"
                disabled={dirty || !eligibleBatchItems.length}
                onClick={openBatchPlan}
                title={dirty ? "请先保存资产修改" : "只保存生产清单，不会立即生成图片"}
              >
                <ListChecks size={15} />
                {batchPlan?.current ? `生产清单 ${batchPlan.items.length}` : "批量生产预检"}
              </button>
              </>}
              <button className="button primary compact" type="button" disabled={!dirty || saving} onClick={handleSave}>
                {saving ? <LoaderCircle className="spinning" size={15} /> : <Save size={15} />}
                {saving ? "保存中" : "保存资产"}
              </button>
            </div>
            </details>
          </section>}

          {!focus&&!visit&&<>
          <section inert={automationBusy || writing} className="asset-standard-panel" aria-labelledby="asset-standard-title">
            <header>
              <div>
                <Palette size={18} />
                <div>
                  <h2 id="asset-standard-title">资产生成标准</h2>
                  <p>视觉风格与历史服饰分层保存，后续可据此编译角色、场景和物品提示词。</p>
                </div>
              </div>
              <span>项目级配置</span>
            </header>
            <div className="asset-standard-options" role="radiogroup" aria-label="视觉资产标准">
              {VISUAL_STANDARD_OPTIONS.map((option) => (
                <button
                  className={option.id === activeStandard.visualStandard ? "active" : ""}
                  type="button"
                  role="radio"
                  aria-checked={option.id === activeStandard.visualStandard}
                  onClick={() => updateStandard("visualStandard", option.id)}
                  key={option.id}
                >
                  <strong>{option.shortLabel}</strong>
                  <span>{option.id === activeStandard.visualStandard ? "已选择" : "选择"}</span>
                </button>
              ))}
            </div>
            <div className="asset-standard-detail">
              <div className="asset-standard-description">
                <strong>{selectedStandard.label}</strong>
                <p>{selectedStandard.summary}</p>
                <small>{selectedStandard.layout}</small>
              </div>
              {selectedStandard.compatibleWithChineseCostume ? (
                <label className="asset-costume-selector">
                  <span><BookOpenText size={15} /> 中国古代服饰知识</span>
                  <select
                    value={activeStandard.costumeEra}
                    onChange={(event) => updateStandard("costumeEra", event.target.value as CostumeEra)}
                  >
                    {COSTUME_ERA_OPTIONS.map((option) => (
                      <option value={option.id} key={option.id}>{option.label}</option>
                    ))}
                  </select>
                  <small className={`asset-costume-coverage ${selectedCostumeEra.detail}`}>
                    {selectedCostumeEra.detail === "detailed"
                      ? "精细规则：含形制、阶级、配色、面料、头饰、配饰与禁忌。"
                      : selectedCostumeEra.detail === "foundation"
                        ? "基础占位：原资料未提供同等级完整字典，正式生成前需要继续补充。"
                        : "尚未指定朝代；不会自动套用具体朝代服饰。"}
                  </small>
                </label>
              ) : (
                <div className="asset-costume-independent">
                  <BookOpenText size={16} />
                  <p>该标准使用独立的西方时代规则，不叠加中国古代服饰知识。</p>
                </div>
              )}
            </div>
            <footer>修改画风或时代后请先保存，再在图册中选择要生成的资产。</footer>
          </section>

          <section className="asset-summary">
            <div><span>资产总数</span><strong>{library.items.length}</strong></div>
            <div><span>已就绪</span><strong>{confirmedCount}</strong></div>
            <div><span>待完善</span><strong>{library.items.length - confirmedCount}</strong></div>
            <div><span>已有参考图</span><strong>{generatedCount}</strong></div>
            <p>
              {watchBatch && batchReadError && "进度暂时不可用，正在重新读取，请勿重复生成。"}
              {latestBatchActive > 0 && (dirty || hasDrafts) && "有未保存的编辑，暂缓刷新图片。"}
              {latestBatchTasks.length
                ? `最近批次 ${latestBatchTasks.length} 项：已完成 ${latestBatchCompleted}，执行中 ${latestBatchActive}，待处理 ${latestBatchNeedsAction}。`
                : batchPlan?.current
                ? `已确认 ${batchPlan.items.length} 项生产清单；当前阶段尚未排队或消耗额度。`
                : batchPlan
                  ? "已有生产清单因资产发生变化而过期，请重新审查确认。"
                  : imageModelConfigured
                    ? "在分集资产总览中可单独生图、勾选多张或选择一集补图。"
                    : "图像服务暂不可用，请联系管理员。"}
            </p>
          </section>


          </>}
          {visit&&onChoosePhoto&&selectedItem&&selectedItem.referenceImages.length>0&&<section
            className="av-picker" aria-label="仅本组选图" inert={writing||automationBusy}>
            <div className="av-strip">
              {selectedItem.referenceImages.map((image,i)=>{
                const missing=imageCheck?.missingHistory?.includes(image.id)||(image.id===primaryImage?.id&&missingPrimary);
                const label="V"+(i+1)+" · "+(image.stateLabel||"资产卡");
                return <button type="button" key={image.id} disabled={checking||missing}
                  aria-pressed={previewImage?.id===image.id} onClick={()=>setPreviewImageId(image.id)}>
                  {checking||missing?<ImageOff size={22}/>:<img src={images.preview(image.url)} alt="" loading="lazy"/>}
                  <span>{label}</span>
                  <small>{missing?"文件缺失":checking?"核对中":image.id===visit.imageId?"本组原选":image.id===primaryImage?.id?"全剧主图":"可预览"}</small>
                </button>
              })}
            </div>
            <div className="av-actions">
              {previewImage&&!unavailable&&<button type="button" className="button secondary compact" onClick={()=>setLightboxOpen(true)}>放大查看</button>}
              {previewImage&&<button type="button" className="button primary compact"
                disabled={!!unavailable||selectedItem.status!=="confirmed"||dirty||hasDrafts||visit.imageId===previewImage.id}
                onClick={()=>onChoosePhoto({imageId:previewImage.id,label:"V"+previewVersion+" · "+(previewImage.stateLabel||"资产卡"),libraryVersion:library.updatedAt})}>
                仅本组选用 V{previewVersion} 并返回
              </button>}
              <span>{dirty||hasDrafts?"请先保存资产修改并处理状态图草稿。":selectedItem.status!=="confirmed"?"请先确认并保存该资产。":
                "仅更改视频页临时选图。"+(visit.selected?"":"本组保持未勾选。")}</span>
            </div>
          </section>}
          {notice ? <div className="asset-notice">{notice}</div> : null}

          {hasDrafts && <section className="asset-notice" inert={automationBusy || writing} aria-label="待处理的状态图草稿">
            <strong>本页暂存的状态图草稿</strong>
            <p>草稿仅供本次编辑。可切回对应资产继续填写，或清空草稿后进入下一步。</p>
            <div className="dr-actions">{library.items.filter(item=>stateDrafts[item.id]).map(item=>
              <button key={item.id} className="button secondary compact" onClick={()=>{
                setKind(item.kind); setSelectedId(item.id); setPreviewImageId(null); setPromptPreview(null);
                requestAnimationFrame(()=>document.querySelector<HTMLInputElement>(".asset-state-builder input")?.focus());
              }}>{item.name}</button>)}</div>
          </section>}
          <section className={visit?"asset-workspace av-only":"asset-workspace"} inert={automationBusy || writing}>
            {!visit&&<aside className="asset-catalog" aria-label={`${KIND_META[kind].label}资产列表`}>
              <header>
                <h2>{KIND_META[kind].label}资产</h2>
                <span>{filteredItems.length} 项</span>
              </header>
              <div className="asset-catalog-list">
                {filteredItems.map((item) => {
                  const Icon = KIND_META[item.kind].icon;
                  const active = selectedItem?.id === item.id;
                  return (
                    <button
                      className={active ? "asset-catalog-item active" : "asset-catalog-item"}
                      type="button"
                      onClick={() => {
                        setSelectedId(item.id);
                        setPromptPreview(null);
                        setPreviewImageId(null);
                        setLightboxOpen(false);
                      }}
                      key={item.id}
                    >
                      <span className="asset-catalog-icon"><Icon size={18} /></span>
                      <span><strong>{item.name}</strong><small>{item.appearances.length} 个出现场次</small></span>
                      {item.status === "confirmed" ? <Check size={15} className="confirmed" /> : <span className="draft-dot" />}
                    </button>
                  );
                })}
              </div>
            </aside>}

            {selectedItem ? (
              <article className="asset-editor" ref={editor} tabIndex={-1}>
                <header>
                  <div>
                    <span>{KIND_META[selectedItem.kind].label}资产</span>
                    <h2>{selectedItem.name}</h2>
                  </div>
                  <button
                    className={selectedItem.status === "confirmed" ? "asset-confirm confirmed" : "asset-confirm"}
                    type="button"
                    onClick={toggleConfirmation}
                  >
                    <CheckCircle2 size={16} />
                    {selectedItem.status === "confirmed" ? selectedItem.confirmationSource === "automation" ? "自动就绪" : "已确认" : "单项手动确认（可选）"}
                  </button>
                </header>

                {imageCheck && <div className="da-editor-hint">
                  <span>{imageAdvice(selectedItem,imageCheck)}</span>
                  {visit?<button type="button" className="text-action" onClick={images.retry}>重新核对图片</button>:
                  <button className="text-action" type="button" onClick={()=>{
                    gallery.current?.querySelector<HTMLButtonElement>(".da-toggle")?.focus({preventScroll:true});
                    gallery.current?.scrollIntoView({block:"start"});
                  }}>返回分集总览 ↑</button>}
                </div>}
                <div className="asset-source-strip">
                  <span>出现场次</span>
                  <p>{selectedItem.appearances.join("、") || "暂无"}</p>
                  <span>原文依据</span>
                  <p>{selectedItem.sourceRefs.join("、") || "暂无"}</p>
                </div>

                <div className="asset-editor-grid">
                  <label>
                    <span>剧本说明</span>
                    <textarea value={selectedItem.description} onChange={(event) => updateSelected("description", event.target.value)} />
                  </label>
                  <label>
                    <span>视觉锚点</span>
                    <textarea value={selectedItem.visualAnchor} onChange={(event) => updateSelected("visualAnchor", event.target.value)} placeholder="例如：年龄、脸型、发型、服装层级、材质、标志性细节" />
                  </label>
                  <label>
                    <span>连续性约束</span>
                    <textarea value={selectedItem.continuityNotes} onChange={(event) => updateSelected("continuityNotes", event.target.value)} />
                  </label>
                  <div className="asset-prompt-field">
                    <div className="asset-prompt-heading">
                      <label htmlFor={`asset-prompt-${selectedItem.id}`}>生图基础提示词</label>
                      <span>{promptUsesCurrentStandard(selectedItem, activeStandard) ? "已按当前标准编译" : "待按当前标准重编"}</span>
                      <button type="button" onClick={handlePreviewPrompt}>
                        <Sparkles size={14} /> 预览标准化提示词
                      </button>
                    </div>
                    <textarea
                      id={`asset-prompt-${selectedItem.id}`}
                      value={selectedItem.referencePrompt}
                      onChange={(event) => updateSelected("referencePrompt", event.target.value)}
                    />
                  </div>
                </div>

                <footer className="asset-generation-state">
                  {previewImage && !unavailable ? (
                    <button
                      className="asset-reference-preview"
                      type="button"
                      aria-label={`打开${selectedItem.name}参考图版本 ${previewVersion} 大图预览`}
                      onClick={() => setLightboxOpen(true)}
                    >
                      <img key={previewImage.id} src={images.preview(previewImage.url)} alt={`${selectedItem.name}参考图版本 ${previewVersion}`}
                        onLoad={event => {
                          if (singleCharacter && previewImage.role === "asset-card") {
                            setReport({id: previewImage.id, ...inspectCard(event.currentTarget)});
                          }
                        }} />
                      <span className={previewImage.id === primaryImage?.id ? "primary" : ""}>
                        {previewImage.id === primaryImage?.id ? "主参考图" : `版本 V${previewVersion}`}
                      </span>
                    </button>
                  ) : (
                    <div className="asset-image-placeholder"><ImageOff size={24} /></div>
                  )}
                  <div className="asset-generation-copy">
                    <strong>{previewImage
                      ? previewImage.role === "state"
                        ? `剧情状态 · ${previewImage.stateLabel}`
                        : `资产卡版本 V${previewVersion}`
                      : "参考图尚未生成"}</strong>
                    {previewImage ? (
                      <p>
                        {selectedItem.referenceImages.length} 个版本 · {previewImage.taskId ? previewImage.model : "本地图片"} · {previewImage.aspectRatio} · {previewImage.resolution}
                        {selectedItem.identityMasters.some(
                          (master) => master.id === previewImage.identityReferenceImageId,
                        ) ? " · 继承身份母版" : ""}
                        {previewImage.cost === null ? "" : ` · 费用记录 ${previewImage.cost}`}
                      </p>
                    ) : (
                      <p>{selectedIsCollective
                        ? "群演模式将生成一张 16:9 全身群像，不套用单人资产卡。"
                        : "确认文字规范并保存后，可调用已配置的图像模型生成第一版参考图。"}</p>
                    )}
                    {singleCharacter && selectedItem.referenceImages.length ? (
                      <p>{missingMaster ? "当前身份母版文件丢失，请先恢复或重建。" : identityMaster
                        ? "身份链已锁定：所有后续剧情状态图只继承这张单人正脸母版。"
                        : "尚未设置身份母版。生成同一人物的其他状态前，请确认当前图左上区域是清晰正脸，再建立母版。"}</p>
                    ) : null}
                    {singleCharacter && identityMaster && !checking && !missingMaster ? (
                      <div className="asset-identity-master">
                        <img src={images.preview(identityMaster.url)} alt={`${selectedItem.name}身份母版`} />
                        <span><b>当前身份母版</b><small>来源 V{selectedItem.referenceImages.findIndex((image) => image.id === identityMaster.sourceImageId) + 1} · 单张正脸</small></span>
                      </div>
                    ) : null}
                    {!!imageCheck?.missingHistory?.length && <p>有 {imageCheck.missingHistory.length} 个历史版本文件丢失，已停用对应缩略图。</p>}
                    {selectedItem.referenceImages.length ? (
                      <div className="asset-version-history" aria-label="参考图历史版本">
                        {selectedItem.referenceImages.map((image, index) => {
                          const isPrimary = image.id === primaryImage?.id;
                          const isActive = image.id === previewImage?.id;
                          const absent = (isPrimary && missingPrimary) || imageCheck?.missingHistory?.includes(image.id);
                          return (
                            <button
                              className={isActive ? "active" : ""}
                              disabled={checking || absent}
                              title={absent ? "本地文件丢失" : undefined}
                              type="button"
                              aria-label={`查看版本 ${index + 1}${isPrimary ? "（主参考图）" : ""}`}
                              onClick={() => {
                                setPreviewImageId(image.id);
                                setLightboxOpen(true);
                              }}
                              key={image.id}
                            >
                              {checking || absent ? <ImageOff size={16}/> :
                                <img src={images.preview(image.url)} alt="" loading="lazy" />}
                              <span>V{index + 1}</span>
                              {isPrimary ? <Crown size={11} /> : null}
                            </button>
                          );
                        })}
                      </div>
                    ) : null}
                    {selectedItem.kind === "character" && previewImage?.role !== "state" && <small>{singleCharacter
                      ? "9:16 单人四宫格 · 上 45% 正面与右向 90° 侧面头像 · 下 55% 正背服装，去头留鞋 · 中性灰底"
                      : "16:9 群体卡 · 同框全身群像"}</small>}
                    {layout && !unavailable && <strong role="status" style={{color:layout.warn ? "#ffbb91" : undefined}}>
                      {wrongPortrait.test(previewImage?.prompt ?? "") ? "旧版要求单张全身照，请按模板重绘。" : layout.text}
                    </strong>}
                  </div>
                  <div className="asset-generation-actions">
                    {!visit && selectedItem.primaryReferenceImageId && !selectedItem.identityMasters.length && (!acceptTemplate || singleCharacter)
                      && (singleCharacter || !promptUsesCurrentStandard(selectedItem, activeStandard)) && (
                      <button className="button secondary compact" type="button"
                        disabled={dirty || writing || automationBusy || !imageModelConfigured}
                        title="按已保存的资料重新生成，不引用原图。检查后再决定是否采用。"
                        onClick={() => void repairCard()}>
                        {generatingId === selectedItem.id ? "重绘中…" : "按模板重绘（消耗 1 张）"}
                      </button>
                    )}
                    {singleCharacter && previewImage && !unavailable && !wrongPortrait.test(previewImage.prompt) && !acceptTemplate ? (
                      <button
                        className="button secondary compact"
                        type="button"
                        disabled={dirty || buildingIdentityMaster || Boolean(generatingId)}
                        onClick={()=>{
                          if(!visit||window.confirm("将使用当前版本重建该人物的共用身份母版，可能影响其他镜头。继续吗？"))void handleCreateIdentityMaster();
                        }}
                        title="只在本机裁切当前版本左上正脸，不调用模型、不消耗额度"
                      >
                        {buildingIdentityMaster ? <LoaderCircle className="spinning" size={15} /> : <ShieldCheck size={15} />}
                        {buildingIdentityMaster ? "正在建立…" : identityMaster ? "重建身份母版" : "建立身份母版"}
                      </button>
                    ) : null}
                    {previewImage && !unavailable && previewImage.id !== primaryImage?.id ? (
                      <button
                        className="button secondary compact"
                        type="button"
                        disabled={dirty || writing}
                        onClick={()=>{
                          if(!visit||window.confirm("将修改全剧共用主图，可能使原生产清单过期。只调整本组可用上方的「仅本组选用」。确定设为全剧主图吗？"))void handleSetPrimary();
                        }}
                      >
                        {settingPrimary ? <LoaderCircle className="spinning" size={15} /> : <Crown size={15} />}
                        {settingPrimary ? "正在设置…" : visit?"设为全剧主参考图":acceptTemplate?(layout?.warn?"仍采用此版并确认":"采用此版并确认"):"设为主参考图"}
                      </button>
                    ) : null}
                    {!canGenerateAssetCard ? (
                      <small>{acceptTemplate ? "请逐格检查，采用后将更新全剧主图。" : "更换服装或表情请用下方剧情状态图。"}</small>
                    ) : !imageModelConfigured ? (
                      <small>请联系管理员启用图像服务</small>
                    ) : (
                      <button
                        className="button primary compact"
                        type="button"
                        disabled={Boolean(generatingId) || settingPrimary || dirty || selectedItem.status !== "confirmed" || !promptUsesCurrentStandard(selectedItem, activeStandard)}
                        onClick={handleGenerate}
                        title={dirty
                          ? "请先保存资产修改"
                          : selectedItem.status !== "confirmed"
                            ? "请先确认资产"
                            : !promptUsesCurrentStandard(selectedItem, activeStandard)
                              ? "请先按当前资产标准重编提示词"
                              : "本操作会消耗一次生图额度"}
                      >
                        {generatingId === selectedItem.id ? <LoaderCircle className="spinning" size={15} /> : <Sparkles size={15} />}
                        {generatingId === selectedItem.id
                          ? "正在生成…"
                          : selectedItem.referenceImages.length
                            ? "重新生成（消耗额度）"
                            : "生成参考图（消耗额度）"}
                      </button>
                    )}
                    {generatingId === selectedItem.id ? <small>通常需要 20 秒—2 分钟，请勿重复点击</small> : null}
                  </div>
                </footer>
                {!selectedIsCollective && ((!missingMaster && identityMaster) || (selectedItem.kind !== "character" && selectedItem.referenceImages.length > 0)) ? (
                  <section key={selectedItem.id} className="asset-state-builder" aria-label="剧情状态图生成">
                    <div>
                      <strong>生成新的剧情状态版本，保留旧图</strong>
                      <p>人物继承身份母版；场景、道具继承基准图，只改变本次指定状态。</p>
                    </div>
                    {selectedItem.plannedStates?.length ? <label><span>当前批已登记的状态</span><select aria-label="选择已登记状态" defaultValue="" onChange={(event) => {
                      const planned = selectedItem.plannedStates?.find((item) => item.id === event.target.value);
                      if (planned) editState(planned.label, planned.description);
                      event.target.value = "";
                    }}><option value="">请选择，尚未开始生图</option>{selectedItem.plannedStates.map((planned) => <option key={planned.id} value={planned.id}>{planned.label}</option>)}</select></label> : null}
                    <label>
                      <span>状态名称</span>
                      <input
                        value={stateLabel}
                        maxLength={80}
                        placeholder="例如：寝衣重生状态"
                        onChange={(event) => editState(event.target.value, statePrompt)}
                      />
                    </label>
                    <label>
                      <span>只描述需要变化的状态</span>
                      <textarea
                        value={statePrompt}
                        maxLength={4000}
                        placeholder="例如：素白寝衣、长发凌乱、病后虚弱，眼神从惊愕转为冷冽，完整全身像"
                        onChange={(event) => editState(stateLabel, event.target.value)}
                      />
                    </label>
                    {stateDraft && <button className="button secondary compact" onClick={()=>editState("", "")}>清空本项草稿</button>}
                    <button
                      className="button primary compact"
                      type="button"
                      disabled={checking || (singleCharacter ? missingMaster : missingPrimary) || !imageModelConfigured || Boolean(generatingId) || dirty || !stateLabel.trim() || !statePrompt.trim()}
                      onClick={() => void handleGenerateState()}
                      title={!imageModelConfigured ? "请联系管理员启用图像服务" : "本操作会消耗一次生图额度"}
                    >
                      {generatingId === selectedItem.id ? <LoaderCircle className="spinning" size={15} /> : <Sparkles size={15} />}
                      {generatingId === selectedItem.id ? "正在生成…" : "生成状态图（消耗额度）"}
                    </button>
                  </section>
                ) : null}
                {promptPreview?.assetId === selectedItem.id ? (
                  <Modal
                    className="asset-prompt-preview"
                    aria-labelledby="asset-prompt-preview-title"
                    onDismiss={() => setPromptPreview(null)}
                  >
                    <div className="asset-prompt-preview-panel" onClick={(event) => event.stopPropagation()}>
                      <header>
                        <div>
                          <strong id="asset-prompt-preview-title">{selectedItem.name} · 标准化提示词预览</strong>
                          <span>
                            {promptPreview.compiled.standardLabel}
                            {promptPreview.compiled.eraLabel ? ` · ${promptPreview.compiled.eraLabel}` : ""}
                          </span>
                        </div>
                        <button type="button" aria-label="关闭提示词预览" onClick={() => setPromptPreview(null)}>
                          <X size={20} />
                        </button>
                      </header>
                      {promptPreview.compiled.warnings.length ? (
                        <div className="asset-prompt-warnings">
                          {promptPreview.compiled.warnings.map((warning) => <p key={warning}>{warning}</p>)}
                        </div>
                      ) : null}
                      <div className="asset-prompt-comparison">
                        <section>
                          <h3>当前提示词</h3>
                          <pre>{selectedItem.referencePrompt || "当前没有提示词"}</pre>
                        </section>
                        <section>
                          <h3>标准化预览</h3>
                          <pre>{promptPreview.compiled.prompt}</pre>
                        </section>
                      </div>
                      <footer>
                        <p>应用只会替换本资产的提示词，并撤销“已确认”状态；参考图不会改变，仍需手动保存。</p>
                        <div>
                          <button className="button secondary compact" type="button" onClick={() => setPromptPreview(null)}>关闭</button>
                          <button className="button primary compact" type="button" onClick={handleApplyPrompt}>
                            <Check size={15} /> 应用到本资产
                          </button>
                        </div>
                      </footer>
                    </div>
                  </Modal>
                ) : null}
                {lightboxOpen && previewImage && !unavailable ? (
                  <Modal
                    className="asset-image-lightbox"
                    aria-label={`${selectedItem.name}参考图大图预览`}
                    onDismiss={() => setLightboxOpen(false)}
                  >
                    <div className="asset-image-lightbox-panel" onClick={(event) => event.stopPropagation()}>
                      <header>
                        <div>
                          <strong>{selectedItem.name} · {previewImage.role === "state" ? previewImage.stateLabel : `资产卡 V${previewVersion}`}</strong>
                          <span>{previewImage.aspectRatio} · {previewImage.resolution} · {previewImage.role === "state" ? "剧情状态图" : "资产卡"}{previewImage.id === primaryImage?.id ? " · 主参考图" : ""}</span>
                        </div>
                        <button type="button" aria-label="关闭大图预览" onClick={() => setLightboxOpen(false)}>
                          <X size={20} />
                        </button>
                      </header>
                      <img src={images.preview(previewImage.url)} alt={`${selectedItem.name}参考图版本 ${previewVersion} 大图`} />
                    </div>
                  </Modal>
                ) : null}
                {visit&&<div className="av-footer">
                  <button className="button secondary compact" type="button" onClick={backToVideo}>返回原镜头</button>
                  {dirty&&<button className="button primary compact" type="button" onClick={handleSave}>保存修改</button>}
                </div>}
              </article>
            ) : (
              <div className="asset-no-selection"><Boxes size={28} />当前分类没有资产</div>
            )}
          </section>
          {batchOpen ? (
            <Modal
              className="asset-batch-dialog"
              aria-labelledby="asset-batch-title"
              onDismiss={() => { if(!batchSaving && !batchQueueing) setBatchOpen(false); }}
            >
              <div className="asset-batch-panel" onClick={(event) => event.stopPropagation()}>
                <header>
                  <div>
                    <strong id="asset-batch-title">批量资产生产预检</strong>
                    <span>选择资产、逐项审查提示词并保存生产清单；本步骤不会生成图片。</span>
                  </div>
                  <button type="button" aria-label="关闭批量生产预检" disabled={batchSaving || batchQueueing} onClick={() => setBatchOpen(false)}>
                    <X size={20} />
                  </button>
                </header>

                <section className="asset-batch-summary" aria-label="批量生产估算">
                  <div><ListChecks size={17} /><span>已选择</span><strong>{selectedBatchItems.length} 项</strong></div>
                  <div><Sparkles size={17} /><span>预计消耗</span><strong>{selectedBatchItems.length} 次</strong></div>
                  <div>
                    <Calculator size={17} />
                    <span>预计费用记录</span>
                    <strong>{estimatedTotalCost === null ? "暂无估算" : formatCost(estimatedTotalCost)}</strong>
                  </div>
                  <p>
                    {estimatedUnitCost === null
                      ? "项目尚无可用费用样本；清单仍可保存，实际费用以服务商任务结果为准。"
                      : `基于 ${batchCostSamples.length} 条本机历史记录，平均每张 ${formatCost(estimatedUnitCost)}；实际费用以服务商返回为准。`}
                  </p>
                </section>

                {batchSelectionMatchesPlan ? (
                  <div className="asset-batch-saved">
                    <ShieldCheck size={16} />
                    当前 {batchPlan?.items.length} 项清单已确认并保存；尚未进入生成队列，也未消耗额度。
                  </div>
                ) : null}

                <div className="asset-batch-body">
                  <section className="asset-batch-list" aria-label="资产生产选择">
                    <header>
                      <div>
                        <strong>资产选择</strong>
                        <span>{eligibleBatchItems.length} 项已确认可加入清单</span>
                      </div>
                      <div>
                        <button type="button" onClick={() => selectBatchItems(eligibleBatchItems.filter((item) => !item.referenceImages.length))}>仅选未生成</button>
                        <button type="button" onClick={() => selectBatchItems(eligibleBatchItems)}>选择全部</button>
                      </div>
                    </header>
                    <div className="asset-batch-rows">
                      {library.items.map((item) => {
                        const eligible = item.status === "confirmed"
                          && itemReady(item)
                          && promptUsesCurrentStandard(item, activeStandard)
                          && !(
                            item.kind === "character"
                            && !isCollectiveCharacter(item.kind, item.name, item.visualAnchor)
                            && item.referenceImages.length > 0
                          );
                        const selected = batchSelectedIds.includes(item.id);
                        const reviewed = reviewedSet.has(item.id);
                        return (
                          <div
                            className={`asset-batch-row${batchReviewItem?.id === item.id ? " active" : ""}${eligible ? "" : " disabled"}`}
                            key={item.id}
                          >
                            <input
                              type="checkbox"
                              checked={selected}
                              disabled={!eligible}
                              aria-label={`${selected ? "从生产清单移除" : "加入生产清单"}${item.name}`}
                              onChange={() => toggleBatchSelection(item.id)}
                            />
                            <button type="button" onClick={() => setBatchReviewId(item.id)}>
                              <span><strong>{item.name}</strong><small>{KIND_META[item.kind].label} · {item.referenceImages.length} 个现有版本</small></span>
                              <em>
                                {!eligible
                                  ? item.status === "confirmed" && !promptUsesCurrentStandard(item, activeStandard)
                                    ? "提示词待重编"
                                    : "待确认"
                                  : selected ? (reviewed ? "已审查" : "待审查") : "未选择"}
                              </em>
                            </button>
                          </div>
                        );
                      })}
                    </div>
                  </section>

                  <section className="asset-batch-review" aria-label="提示词审查">
                    {batchReviewItem ? (
                      <>
                        <header>
                          <div>
                            <strong>{batchReviewItem.name}</strong>
                            <span>{KIND_META[batchReviewItem.kind].label}资产 · {assetAspectRatio(activeStandard.visualStandard, batchReviewItem.kind, batchReviewItem.name, batchReviewItem.visualAnchor)} · 1K</span>
                          </div>
                          <span className={reviewedSet.has(batchReviewItem.id) ? "reviewed" : ""}>
                            {reviewedSet.has(batchReviewItem.id) ? "已完成审查" : "等待审查"}
                          </span>
                        </header>
                        <div className="asset-batch-prompt">
                          <span>将要保存的生图提示词快照</span>
                          <pre>{batchReviewItem.referencePrompt || "当前没有提示词"}</pre>
                        </div>
                        <footer>
                          <p>请确认人物身份、服饰、材质、空间关系与禁止项准确；保存清单后仍不会自动生图。</p>
                          <button
                            className="button secondary compact"
                            type="button"
                            disabled={!batchSelectedIds.includes(batchReviewItem.id)}
                            onClick={() => setBatchReviewedIds((current) => current.includes(batchReviewItem.id) ? current : [...current, batchReviewItem.id])}
                          >
                            <Check size={15} />
                            {reviewedSet.has(batchReviewItem.id) ? "已标记审查" : "标记为已审查"}
                          </button>
                        </footer>
                      </>
                    ) : (
                      <div className="asset-batch-empty"><ListChecks size={26} />请选择一项资产审查提示词</div>
                    )}
                  </section>
                </div>

                <footer className="asset-batch-footer">
                  <div>
                    <label>
                      <input
                        type="checkbox"
                        checked={batchAcknowledged}
                        disabled={!allSelectedReviewed}
                        onChange={(event) => setBatchAcknowledged(event.target.checked)}
                      />
                      {batchSelectionMatchesPlan
                        ? `我确认现在开始执行 ${selectedBatchItems.length} 项生图任务，预计消耗 ${selectedBatchItems.length} 次图像生成额度。`
                        : `我已逐项审查以上提示词，并确认后续排队将消耗 ${selectedBatchItems.length} 次图像生成额度。`}
                    </label>
                    <small>
                      {selectedBatchItems.length === 0
                        ? "请至少选择一项已确认资产。"
                        : allSelectedReviewed
                          ? batchSelectionMatchesPlan
                            ? "清单已保存；点击开始后任务会按顺序执行，并可在任务中心查看。"
                            : "审查已完成，可以保存生产清单。"
                          : `还有 ${selectedBatchItems.filter((item) => !reviewedSet.has(item.id)).length} 项提示词未标记审查。`}
                    </small>
                    {error ? <span className="asset-batch-error">{error}</span> : null}
                  </div>
                  <div>
                    <button className="button secondary compact" type="button" disabled={batchSaving || batchQueueing} onClick={() => setBatchOpen(false)}>关闭</button>
                    {!imageModelConfigured ? (
                      <small>请联系管理员启用图像服务</small>
                    ) : (
                      <button
                        className="button primary compact"
                        type="button"
                        disabled={!batchAcknowledged || !allSelectedReviewed || batchSaving || batchQueueing}
                        onClick={batchSelectionMatchesPlan ? handleQueueBatchPlan : handleConfirmBatchPlan}
                      >
                        {batchSaving || batchQueueing
                          ? <LoaderCircle className="spinning" size={15} />
                          : batchSelectionMatchesPlan ? <Sparkles size={15} /> : <ShieldCheck size={15} />}
                        {batchQueueing
                          ? "正在创建队列…"
                          : batchSaving
                            ? "正在保存…"
                            : batchSelectionMatchesPlan
                              ? `开始批量生成（消耗 ${selectedBatchItems.length} 次额度）`
                              : "确认清单（暂不生成）"}
                      </button>
                    )}
                  </div>
                </footer>
              </div>
            </Modal>
          ) : null}
        </>
      )}
    </main>
  );
}
