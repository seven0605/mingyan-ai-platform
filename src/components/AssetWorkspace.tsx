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
  getProjectTasks,
  getScreenplay,
  getStoryboards,
  queueAssetBatchPlan,
  saveAssetLibrary,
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
  compileAssetPrompt,
  type CompiledAssetPrompt,
} from "../lib/assetPromptCompiler";
import type {
  AssetAutomation,
  AssetBatchPlan,
  AssetItem,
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
  project: Project | null;
  onBack: () => void;
  onOpenScreenplay: () => void;
  onOpenApiSettings: () => void;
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
  if (isCollectiveCharacter(item.kind, item.name)) {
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
  return item.promptStandardSignature === assetStandardSignature(settings);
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

export function AssetWorkspace({
  project,
  onBack,
  onOpenScreenplay,
  onOpenApiSettings,
  onAssetsReady,
  imageModelConfigured,
}: AssetWorkspaceProps) {
  const [screenplay, setScreenplay] = useState<Screenplay | null>(null);
  const [storyboards, setStoryboards] = useState<Storyboard[]>([]);
  const [library, setLibrary] = useState<AssetLibrary | null>(null);
  const [savedSignature, setSavedSignature] = useState("");
  const [kind, setKind] = useState<AssetKind>("character");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [extracting, setExtracting] = useState(false);
  const [enriching, setEnriching] = useState(false);
  const [saving, setSaving] = useState(false);
  const [generatingId, setGeneratingId] = useState<string | null>(null);
  const [previewImageId, setPreviewImageId] = useState<string | null>(null);
  const [lightboxOpen, setLightboxOpen] = useState(false);
  const [settingPrimary, setSettingPrimary] = useState(false);
  const [buildingIdentityMaster, setBuildingIdentityMaster] = useState(false);
  const [stateLabel, setStateLabel] = useState("");
  const [statePrompt, setStatePrompt] = useState("");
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
  const automationStartLock = useRef(false);
  const [automationPollingError, setAutomationPollingError] = useState<string | null>(null);
  const projectScope = useRef(project?.id);
  projectScope.current = project?.id;
  const automationActive = automation?.status === "preparing" || automation?.status === "generating";
  const automationBusy = automationActive || automationStarting;


  useEffect(() => {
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
        setSelectedId(libraryResult?.items[0]?.id ?? null);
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
  }, [project]);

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
  const filteredItems = useMemo(
    () => library?.items.filter((item) => item.kind === kind) ?? [],
    [kind, library],
  );
  const selectedItem = filteredItems.find((item) => item.id === selectedId) ?? filteredItems[0] ?? null;
  const primaryImage = selectedItem?.referenceImages.find(
    (image) => image.id === selectedItem.primaryReferenceImageId,
  ) ?? selectedItem?.referenceImages[0] ?? null;
  const previewImage = selectedItem?.referenceImages.find(
    (image) => image.id === previewImageId,
  ) ?? primaryImage;
  const previewVersion = previewImage
    ? (selectedItem?.referenceImages.findIndex((image) => image.id === previewImage.id) ?? -1) + 1
    : 0;
  const selectedIsCollective = selectedItem
    ? isCollectiveCharacter(selectedItem.kind, selectedItem.name)
    : false;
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
        && !isCollectiveCharacter(item.kind, item.name)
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
  const latestBatchId = batchTasks.find((task) => task.batchId)?.batchId;
  const latestBatchTasks = latestBatchId
    ? batchTasks.filter((task) => task.batchId === latestBatchId)
    : [];
  const latestBatchCompleted = latestBatchTasks.filter((task) => task.status === "completed").length;
  const latestBatchActive = latestBatchTasks.filter((task) => task.status === "queued" || task.status === "running").length;
  const latestBatchNeedsAction = latestBatchTasks.length - latestBatchCompleted - latestBatchActive;
  const libraryCurrent = Boolean(
    library
    && screenplay
    && library.screenplayUpdatedAt === screenplay.updatedAt
    && library.storyboardUpdatedAt === currentStoryboardUpdatedAt,
  );

  const handleExtract = async () => {
    if (!project) return;
    setExtracting(true);
    setError(null);
    setNotice(null);
    try {
      const result = await extractAssetLibrary(project.id);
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
      items: library.items.map((item) => ({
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
    if (!project || !library) return;
    setSaving(true);
    setError(null);
    try {
      const result = await saveAssetLibrary(project.id, library);
      setLibrary(result);
      setSavedSignature(editableLibrarySignature(result));
      setBatchPlan((current) => current ? { ...current, current: false } : current);
      setNotice("资产卡已保存，可以逐项确认后进入生图预检。");
    } catch (saveError) {
      setError(saveError instanceof Error ? saveError.message : "资产保存失败");
    } finally {
      setSaving(false);
    }
  };

  const handleGenerate = async () => {
    if (!project || !selectedItem) return;
    if (!imageModelConfigured) {
      setError("请先在 API 设置中配置并测试图像生成模型");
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
    if (!project || !selectedItem || !previewImage || selectedIsCollective) return;
    setBuildingIdentityMaster(true);
    setError(null);
    try {
      const imageData = await cropIdentityPortrait(previewImage.url);
      const result = await createAssetIdentityMaster(
        project.id,
        selectedItem.id,
        previewImage.id,
        imageData,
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
      setStateLabel("");
      setStatePrompt("");
      await onAssetsReady();
    } catch (generationError) {
      setError(generationError instanceof Error ? generationError.message : "剧情状态图生成失败");
    } finally {
      setGeneratingId(null);
    }
  };

  const handleSetPrimary = async () => {
    if (!project || !selectedItem || !previewImage) return;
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
      );
      setLibrary(result);
      setSavedSignature(editableLibrarySignature(result));
      setBatchPlan((current) => current ? { ...current, current: false } : current);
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
      setBatchTasks((current) => [...queuedTasks, ...current]);
      setBatchAcknowledged(false);
      setBatchOpen(false);
    } catch (queueError) {
      setError(queueError instanceof Error ? queueError.message : "生成队列创建失败");
    } finally {
      setBatchQueueing(false);
    }
  };

  const handleOneClickAssets = async () => {
    if (!project || automationBusy || automationStartLock.current) return;
    automationStartLock.current = true;
    const projectId = project.id;
    setAutomationStarting(true); setError(null); setNotice(null);
    try {
      let saved = library;
      if (saved && dirty) saved = await saveAssetLibrary(projectId, saved);
      // Synchronizing a new screenplay/storyboard is local preparation and part
      // of the same user-authorized click. Keep existing images and manual cards.
      if (!saved || !libraryCurrent) saved = await extractAssetLibrary(projectId);
      if (projectScope.current !== projectId) return;
      setLibrary(saved); setSavedSignature(editableLibrarySignature(saved));
      const state = await startAssetAutomation(projectId, saved.updatedAt);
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
  const missingImages = library?.items.filter((item) => item.referenceImages.length === 0).length ?? 0;
  const resumeAutomation = automation && ['failed', 'interrupted', 'paused'].includes(automation.status);

  return (
    <main className="asset-page">
      <header className="asset-page-heading">
        <div>
          <button className="text-action" type="button" onClick={onBack}>
            <ArrowLeft size={15} /> 返回创作空间
          </button>
          <h1>一致性资产工作台</h1>
          <p>{project?.name ?? "未选择项目"} · 从已确认剧本整理角色、场景与物品视觉规范</p>
        </div>
        <div className={`asset-page-status ${screenplay?.status === "approved" ? "ready" : ""}`}>
          <CheckCircle2 size={16} />
          {screenplay?.status === "approved" ? "剧本已确认" : "等待剧本确认"}
        </div>
      </header>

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
          <p>一次启动后自动整理、补齐、编译并生成本批参考图。会消耗已配置的文本和图片额度，无需逐项确认。</p>
          <button className="button primary" type="button" disabled={extracting || automationStarting} onClick={() => void handleOneClickAssets()}>
            {extracting ? <LoaderCircle className="spinning" size={17} /> : <Boxes size={17} />}
            {automationStarting ? "正在启动…" : "一键整理并生成全部资产（消耗文本和图片额度）"}
          </button>
          {error ? <div className="form-error">{error}</div> : null}
        </section>
      ) : (
        <>
          <section className="asset-auto-panel" aria-label="一键资产制作">
            <div><h2>一键制作本批资产</h2><p>自动补齐资料 → 编译提示词 → 保存生产清单 → 批量生图。已有图片保留，无需逐项确认。资料格式异常会自动补试最多2次，消耗文本额度；仍有异常时，其余就绪资产继续生图。{!libraryCurrent ? " 将先自动同步当前剧本与分镜。" : ""}</p></div>
            <div className="asset-auto-actions"><button className="button primary" disabled={automationBusy || loading || extracting || saving || enriching || (!missingImages && libraryCurrent)}
              onClick={() => void handleOneClickAssets()}>
              {automationBusy ? '正在整批制作…' : !libraryCurrent ? '一键同步并制作全部缺图（消耗文本和图片额度）' : !missingImages ? '本批参考图已齐全' : resumeAutomation ? '一键继续剩余资产（消耗文本和图片额度）' : `一键补齐并生成全部缺图（${missingImages}项，消耗文本和图片额度）`}
            </button>
            {automationActive ? <button className="button secondary" disabled={automation?.pauseRequested} onClick={() => void handlePauseAutomation()}>{automation?.pauseRequested ? '当前请求完成后暂停' : '暂停（当前请求完成后生效）'}</button> : null}
            {!imageModelConfigured || error?.includes("一键制作需要先配置") ? <button className="text-action" onClick={onOpenApiSettings}>补齐模型配置</button> : null}</div>
            {error ? <p role="alert" className="form-error asset-error">{error}</p> : null}
            {automation ? <div className="asset-auto-progress" role="status">
              <strong>{automation.status === 'completed' ? '本批资产已完成' : automation.status === 'preparing' ? '正在自动补齐资产资料' : automation.status === 'generating' ? '正在批量生成参考图' : automation.status === 'paused' ? '已暂停，进度已保存' : '本次制作已停止，已完成内容保留'}</strong>
              {automationActive && automation.progressMessage ? <p>{automation.progressMessage}</p> : null}
              {automationActive && automation.activeAssetNames?.length ? <small>当前处理：{automation.activeAssetNames.join('、')}。正在等待模型回复，无需再点继续。</small> : null}
              <label>资料就绪 {automation.prepared}/{automation.total}<progress max={automation.total || 1} value={automation.prepared} /></label>
              <label>参考图完成 {automation.completed}/{automation.total}<progress max={automation.total || 1} value={automation.completed} /></label>
              <small>保留已有图片资产 {automation.existingKept} 项 · 正在生成 {automation.running} 项 · 排队/可恢复 {automation.queued} 项 · 失败 {automation.failed} 项</small>
              {automation.error ? <p>{automation.error}</p> : null}
              {automation.preparationProblems?.length ? <details><summary>查看 {automation.pendingPreparation} 项资料问题</summary><ul>{automation.preparationProblems.map((item, index) => <li key={index}>{item.name}：{item.reason}</li>)}</ul></details> : null}
              {automationPollingError ? <p>{automationPollingError} 已保存进度会在连接恢复后刷新。</p> : null}
            </div> : <small>本次缺图 {missingImages} 项，保留已有图片资产 {generatedCount} 项。文字与图片按你的服务商计费；图片并发沿用API设置。</small>}
          </section>
          <section className="asset-toolbar" inert={automationBusy}>
            <div className="asset-kind-tabs" role="tablist" aria-label="资产类型">
              {(Object.entries(KIND_META) as [AssetKind, (typeof KIND_META)[AssetKind]][]).map(([id, meta]) => {
                const Icon = meta.icon;
                const count = library.items.filter((item) => item.kind === id).length;
                return (
                  <button
                    className={kind === id ? "active" : ""}
                    type="button"
                    role="tab"
                    aria-selected={kind === id}
                    onClick={() => {
                      setKind(id);
                      setSelectedId(library.items.find((item) => item.kind === id)?.id ?? null);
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
            <details className="asset-manual-actions"><summary>高级：单项编辑与手动生产</summary>
            <div className="asset-toolbar-actions">
              <span className={libraryCurrent ? "asset-version current" : "asset-version stale"}>
                {libraryCurrent ? "与当前剧本/分镜同步" : "剧本或分镜已变化，请重新整理"}
              </span>
              <button className="button secondary compact" type="button" disabled={extracting || dirty} onClick={handleExtract}>
                {extracting ? <LoaderCircle className="spinning" size={15} /> : <RefreshCw size={15} />}
                重新整理
              </button>
              <button
                className="button secondary compact"
                type="button"
                disabled={enriching || !library.items.length}
                onClick={() => void handleEnrichAllAssets()}
                title="调用文本模型完善全部角色、场景和道具资产卡；所有资产恢复待确认，参考图保留，不会调用生图模型"
              >
                {enriching ? <LoaderCircle className="spinning" size={15} /> : <Sparkles size={15} />}
                {enriching ? `AI 正在完善 ${library.items.length} 项…` : `AI 完善全部资产卡 ${library.items.length}`}
              </button>
              <button
                className="button secondary compact"
                type="button"
                disabled={!stalePromptCount}
                onClick={handleApplyAllPrompts}
                title="按当前视觉标准和朝代重编人物、场景与物品提示词；所有资产会恢复为待确认"
              >
                <Sparkles size={15} />
                {stalePromptCount ? `重编全部提示词 ${stalePromptCount}` : "提示词已是当前标准"}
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
              <button className="button primary compact" type="button" disabled={!dirty || saving} onClick={handleSave}>
                {saving ? <LoaderCircle className="spinning" size={15} /> : <Save size={15} />}
                {saving ? "保存中" : "保存资产"}
              </button>
            </div>
            </details>
          </section>

          <section inert={automationBusy} className="asset-standard-panel" aria-labelledby="asset-standard-title">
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
            <footer>一键制作会先自动保存当前画风与时代设置；已有图片保留，单项调整可在高级操作中进行。</footer>
          </section>

          <section className="asset-summary">
            <div><span>资产总数</span><strong>{library.items.length}</strong></div>
            <div><span>已就绪</span><strong>{confirmedCount}</strong></div>
            <div><span>待完善</span><strong>{library.items.length - confirmedCount}</strong></div>
            <div><span>已有参考图</span><strong>{generatedCount}</strong></div>
            <p>
              {latestBatchTasks.length
                ? `最近批次 ${latestBatchTasks.length} 项：已完成 ${latestBatchCompleted}，执行中 ${latestBatchActive}，待处理 ${latestBatchNeedsAction}。`
                : batchPlan?.current
                ? `已确认 ${batchPlan.items.length} 项生产清单；当前阶段尚未排队或消耗额度。`
                : batchPlan
                  ? "已有生产清单因资产发生变化而过期，请重新审查确认。"
                  : imageModelConfigured
                    ? "图像模型已配置；点击上方一键按钮即可自动准备并生成，无需逐项确认。"
                    : "图像模型尚未配置，请先前往 API 设置。"}
            </p>
          </section>


          {notice ? <div className="asset-notice">{notice}</div> : null}

          <section className="asset-workspace" inert={automationBusy}>
            <aside className="asset-catalog" aria-label={`${KIND_META[kind].label}资产列表`}>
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
            </aside>

            {selectedItem ? (
              <article className="asset-editor">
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
                  {previewImage ? (
                    <button
                      className="asset-reference-preview"
                      type="button"
                      aria-label={`打开${selectedItem.name}参考图版本 ${previewVersion} 大图预览`}
                      onClick={() => setLightboxOpen(true)}
                    >
                      <img src={previewImage.url} alt={`${selectedItem.name}参考图版本 ${previewVersion}`} />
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
                        {selectedItem.referenceImages.length} 个版本 · {previewImage.aspectRatio} · {previewImage.resolution}
                        {selectedItem.identityMasters.some(
                          (master) => master.id === previewImage.identityReferenceImageId,
                        ) ? " · 继承身份母版" : ""}
                        {previewImage.cost === null ? "" : ` · 费用记录 ${previewImage.cost}`}
                      </p>
                    ) : (
                      <p>{selectedIsCollective
                        ? "群演模式将生成一张 16:9 全身群像，不套用单人资产卡。"
                        : "确认文字规范并保存后，可调用 TT Image 2.5 生成第一版参考图。"}</p>
                    )}
                    {!selectedIsCollective && selectedItem.referenceImages.length ? (
                      <p>{identityMaster
                        ? "身份链已锁定：所有后续剧情状态图只继承这张单人正脸母版。"
                        : "身份链未建立：整张资产卡包含多张脸，不能继续作为身份参考。请先从当前版本建立正脸母版。"}</p>
                    ) : null}
                    {identityMaster ? (
                      <div className="asset-identity-master">
                        <img src={identityMaster.url} alt={`${selectedItem.name}身份母版`} />
                        <span><b>当前身份母版</b><small>来源 V{selectedItem.referenceImages.findIndex((image) => image.id === identityMaster.sourceImageId) + 1} · 单张正脸</small></span>
                      </div>
                    ) : null}
                    {selectedItem.referenceImages.length ? (
                      <div className="asset-version-history" aria-label="参考图历史版本">
                        {selectedItem.referenceImages.map((image, index) => {
                          const isPrimary = image.id === primaryImage?.id;
                          const isActive = image.id === previewImage?.id;
                          return (
                            <button
                              className={isActive ? "active" : ""}
                              type="button"
                              aria-label={`查看版本 ${index + 1}${isPrimary ? "（主参考图）" : ""}`}
                              onClick={() => {
                                setPreviewImageId(image.id);
                                setLightboxOpen(true);
                              }}
                              key={image.id}
                            >
                              <img src={image.url} alt="" loading="lazy" />
                              <span>V{index + 1}</span>
                              {isPrimary ? <Crown size={11} /> : null}
                            </button>
                          );
                        })}
                      </div>
                    ) : null}
                  </div>
                  <div className="asset-generation-actions">
                    {!selectedIsCollective && previewImage ? (
                      <button
                        className="button secondary compact"
                        type="button"
                        disabled={dirty || buildingIdentityMaster || Boolean(generatingId)}
                        onClick={() => void handleCreateIdentityMaster()}
                        title="只在本机裁切当前版本左上正脸，不调用模型、不消耗额度"
                      >
                        {buildingIdentityMaster ? <LoaderCircle className="spinning" size={15} /> : <ShieldCheck size={15} />}
                        {buildingIdentityMaster ? "正在建立…" : identityMaster ? "重建身份母版" : "建立身份母版"}
                      </button>
                    ) : null}
                    {previewImage && previewImage.id !== primaryImage?.id ? (
                      <button
                        className="button secondary compact"
                        type="button"
                        disabled={dirty || settingPrimary}
                        onClick={handleSetPrimary}
                      >
                        {settingPrimary ? <LoaderCircle className="spinning" size={15} /> : <Crown size={15} />}
                        {settingPrimary ? "正在设置…" : "设为主参考图"}
                      </button>
                    ) : null}
                    {!canGenerateAssetCard ? (
                      <small>单人角色资产卡只生成一次；后续统一走下方剧情状态图，避免重新选角。</small>
                    ) : !imageModelConfigured ? (
                      <button className="button secondary compact" type="button" onClick={onOpenApiSettings}>
                        <ImageIcon size={15} /> 配置图像模型
                      </button>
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
                {!selectedIsCollective && (identityMaster || (selectedItem.kind !== "character" && selectedItem.referenceImages.length > 0)) ? (
                  <section className="asset-state-builder" aria-label="剧情状态图生成">
                    <div>
                      <strong>生成新的剧情状态版本，保留旧图</strong>
                      <p>人物继承身份母版；场景、道具继承基准图，只改变本次指定状态。</p>
                    </div>
                    {selectedItem.plannedStates?.length ? <label><span>当前批已登记的状态</span><select aria-label="选择已登记状态" defaultValue="" onChange={(event) => {
                      const planned = selectedItem.plannedStates?.find((item) => item.id === event.target.value);
                      if (planned) { setStateLabel(planned.label); setStatePrompt(planned.description); }
                    }}><option value="">请选择，尚未开始生图</option>{selectedItem.plannedStates.map((planned) => <option key={planned.id} value={planned.id}>{planned.label}</option>)}</select></label> : null}
                    <label>
                      <span>状态名称</span>
                      <input
                        value={stateLabel}
                        maxLength={80}
                        placeholder="例如：寝衣重生状态"
                        onChange={(event) => setStateLabel(event.target.value)}
                      />
                    </label>
                    <label>
                      <span>只描述需要变化的状态</span>
                      <textarea
                        value={statePrompt}
                        maxLength={4000}
                        placeholder="例如：素白寝衣、长发凌乱、病后虚弱，眼神从惊愕转为冷冽，完整全身像"
                        onChange={(event) => setStatePrompt(event.target.value)}
                      />
                    </label>
                    <button
                      className="button primary compact"
                      type="button"
                      disabled={!imageModelConfigured || Boolean(generatingId) || dirty || !stateLabel.trim() || !statePrompt.trim()}
                      onClick={() => void handleGenerateState()}
                      title={!imageModelConfigured ? "请先配置图像模型" : "本操作会消耗一次生图额度"}
                    >
                      {generatingId === selectedItem.id ? <LoaderCircle className="spinning" size={15} /> : <Sparkles size={15} />}
                      {generatingId === selectedItem.id ? "正在生成…" : "生成状态图（消耗额度）"}
                    </button>
                  </section>
                ) : null}
                {promptPreview?.assetId === selectedItem.id ? (
                  <div
                    className="asset-prompt-preview"
                    role="dialog"
                    aria-modal="true"
                    aria-labelledby="asset-prompt-preview-title"
                    onClick={() => setPromptPreview(null)}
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
                        <button type="button" aria-label="关闭提示词预览" onClick={() => setPromptPreview(null)} autoFocus>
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
                  </div>
                ) : null}
                {lightboxOpen && previewImage ? (
                  <div
                    className="asset-image-lightbox"
                    role="dialog"
                    aria-modal="true"
                    aria-label={`${selectedItem.name}参考图大图预览`}
                    onClick={() => setLightboxOpen(false)}
                  >
                    <div className="asset-image-lightbox-panel" onClick={(event) => event.stopPropagation()}>
                      <header>
                        <div>
                          <strong>{selectedItem.name} · {previewImage.role === "state" ? previewImage.stateLabel : `资产卡 V${previewVersion}`}</strong>
                          <span>{previewImage.aspectRatio} · {previewImage.resolution} · {previewImage.role === "state" ? "剧情状态图" : "资产卡"}{previewImage.id === primaryImage?.id ? " · 主参考图" : ""}</span>
                        </div>
                        <button type="button" aria-label="关闭大图预览" onClick={() => setLightboxOpen(false)} autoFocus>
                          <X size={20} />
                        </button>
                      </header>
                      <img src={previewImage.url} alt={`${selectedItem.name}参考图版本 ${previewVersion} 大图`} />
                    </div>
                  </div>
                ) : null}
              </article>
            ) : (
              <div className="asset-no-selection"><Boxes size={28} />当前分类没有资产</div>
            )}
          </section>
          {batchOpen ? (
            <div
              className="asset-batch-dialog"
              role="dialog"
              aria-modal="true"
              aria-labelledby="asset-batch-title"
              onClick={() => setBatchOpen(false)}
            >
              <div className="asset-batch-panel" onClick={(event) => event.stopPropagation()}>
                <header>
                  <div>
                    <strong id="asset-batch-title">批量资产生产预检</strong>
                    <span>选择资产、逐项审查提示词并保存生产清单；本步骤不会生成图片。</span>
                  </div>
                  <button type="button" aria-label="关闭批量生产预检" onClick={() => setBatchOpen(false)} autoFocus>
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
                            && !isCollectiveCharacter(item.kind, item.name)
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
                    <button className="button secondary compact" type="button" onClick={() => setBatchOpen(false)}>关闭</button>
                    {!imageModelConfigured ? (
                      <button className="button secondary compact" type="button" onClick={onOpenApiSettings}>配置图像模型</button>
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
            </div>
          ) : null}
        </>
      )}
    </main>
  );
}
