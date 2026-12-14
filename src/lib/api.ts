import type {
  H3PromptTemplate,
  AssetTunnelStatus,
  AssetBatchPlan,
  AssetItem,
  AssetLibrary,
  AssetStandardSettings,
  ComfyUIVideoSettings,
  ImageModelSettings,
  Project,
  ProjectStage,
  ProjectTask,
  Screenplay,
  ScreenplayMode,
  Storyboard,
  StoryboardAspectRatio,
  StoryboardTargetModel,
  ScriptPlan,
  SourceDocument,
  StoryAnalysis,
  SyncStatus,
  TextModelConnection,
  TextModelSettings,
  VideoModelSettings,
  VideoBackendSettings,
  VideoProductionPlan,
} from "../types";

interface NewProjectInput {
  name: string;
  description: string;
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...init?.headers,
    },
  });

  if (!response.ok) {
    const payload = (await response.json().catch(() => null)) as { detail?: string } | null;
    throw new Error(payload?.detail ?? `本地服务请求失败（${response.status}）`);
  }

  return response.json() as Promise<T>;
}

export function listProjects() {
  return request<Project[]>("/api/projects");
}

export function createProject(input: NewProjectInput) {
  return request<Project>("/api/projects", {
    method: "POST",
    body: JSON.stringify(input),
  });
}

export function updateProjectStage(projectId: string, stage: ProjectStage) {
  return request<Project>(`/api/projects/${projectId}/stage`, {
    method: "PATCH",
    body: JSON.stringify({ stage }),
  });
}

export function getProjectSource(projectId: string) {
  return request<SourceDocument | null>(`/api/projects/${projectId}/source`);
}

export function saveProjectSource(projectId: string, title: string, content: string) {
  return request<SourceDocument>(`/api/projects/${projectId}/source`, {
    method: "PUT",
    body: JSON.stringify({ title, content }),
  });
}

export function getProjectAnalysis(projectId: string) {
  return request<StoryAnalysis | null>(`/api/projects/${projectId}/analysis`);
}

export function analyzeProject(projectId: string, scope: { startChapter: number; chapterCount: number } = { startChapter: 1, chapterCount: 10 }) {
  return request<StoryAnalysis>(`/api/projects/${projectId}/analysis`, {
    method: "POST", body: JSON.stringify(scope),
  });
}

export function getTextModelSettings() {
  return request<TextModelSettings>("/api/settings/text-model");
}

export function saveTextModelSettings(input: {
  baseUrl: string;
  model: string;
  apiKey?: string;
}) {
  return request<TextModelSettings>("/api/settings/text-model", {
    method: "PUT",
    body: JSON.stringify(input),
  });
}

export function testTextModelConnection() {
  return request<TextModelConnection>("/api/settings/text-model/test", {
    method: "POST",
  });
}

export function getImageModelSettings() {
  return request<ImageModelSettings>("/api/settings/image-model");
}

export function saveImageModelSettings(input: {
  baseUrl: string;
  model: string;
  concurrency: number;
  apiKey?: string;
}) {
  return request<ImageModelSettings>("/api/settings/image-model", {
    method: "PUT",
    body: JSON.stringify(input),
  });
}

export function testImageModelConnection() {
  return request<TextModelConnection>("/api/settings/image-model/test", {
    method: "POST",
  });
}

export function getVideoModelSettings() {
  return request<VideoModelSettings>("/api/settings/video-model");
}

export function saveVideoModelSettings(input: {
  baseUrl: string;
  model: string;
  concurrency: number;
  apiKey?: string;
}) {
  return request<VideoModelSettings>("/api/settings/video-model", {
    method: "PUT",
    body: JSON.stringify(input),
  });
}

export function testVideoModelConnection() {
  return request<TextModelConnection>("/api/settings/video-model/test", {
    method: "POST",
  });
}

export function getComfyUIVideoSettings() {
  return request<ComfyUIVideoSettings>("/api/settings/comfyui-video");
}

export function saveComfyUIVideoSettings(input: {
  baseUrl: string;
  workflowName: string;
  workflowJson: string;
  allowInsecureTls: boolean;
}) {
  return request<ComfyUIVideoSettings>("/api/settings/comfyui-video", {
    method: "PUT",
    body: JSON.stringify(input),
  });
}

export function testComfyUIVideoConnection() {
  return request<TextModelConnection>("/api/settings/comfyui-video/test", {
    method: "POST",
  });
}

export function getVideoBackendSettings() {
  return request<VideoBackendSettings>("/api/settings/video-backend");
}

export function saveVideoBackend(activeBackend: "api" | "comfyui") {
  return request<VideoBackendSettings>("/api/settings/video-backend", {
    method: "PUT",
    body: JSON.stringify({ activeBackend }),
  });
}

export function getSyncStatus() {
  return request<SyncStatus>("/api/sync/status");
}

export function saveSyncSettings(input: {
  folderPath: string;
  deviceName: string;
  enabled: boolean;
}) {
  return request<SyncStatus>("/api/sync/settings", {
    method: "PUT",
    body: JSON.stringify(input),
  });
}

export function pushSyncSnapshot(force = false) {
  return request<SyncStatus>("/api/sync/push", {
    method: "POST",
    body: JSON.stringify({ force }),
  });
}

export function pullSyncSnapshot(force = false) {
  return request<SyncStatus>("/api/sync/pull", {
    method: "POST",
    body: JSON.stringify({ force }),
  });
}

export function getScriptPlan(projectId: string) {
  return request<ScriptPlan | null>(`/api/projects/${projectId}/script-plan`);
}

export function generateScriptPlan(projectId: string) {
  return request<ScriptPlan>(`/api/projects/${projectId}/script-plan`, {
    method: "POST",
  });
}

export function getScreenplay(projectId: string) {
  return request<Screenplay | null>(`/api/projects/${projectId}/screenplay`);
}

export function generateScreenplay(
  projectId: string,
  input: {
    adaptationMode: ScreenplayMode;
    targetSeconds: 60 | 90 | 120 | 180;
    episodeCount: number;
  },
) {
  return request<Screenplay>(`/api/projects/${projectId}/screenplay`, {
    method: "POST",
    body: JSON.stringify(input),
  });
}

export function saveScreenplay(projectId: string, screenplay: Screenplay) {
  const {
    adaptationMode,
    targetSeconds,
    episodeCount,
    episodes,
    continuityNotes,
  } = screenplay;
  return request<Screenplay>(`/api/projects/${projectId}/screenplay`, {
    method: "PUT",
    body: JSON.stringify({
      adaptationMode,
      targetSeconds,
      episodeCount,
      episodes,
      continuityNotes,
    }),
  });
}

export function approveScreenplay(projectId: string, options?: { acceptCurrentDraft: boolean; expectedUpdatedAt: string }) {
  return request<Screenplay>(`/api/projects/${projectId}/screenplay/approve`, {
    method: "POST",
    body: JSON.stringify(options ?? {}),
  });
}

export function refineScreenplayEpisode(projectId: string, episodeNumber: number) {
  return request<Screenplay>(
    `/api/projects/${projectId}/screenplay/episodes/${episodeNumber}/refine`,
    { method: "POST" },
  );
}

export function getStoryboards(projectId: string) {
  return request<Storyboard[]>(`/api/projects/${projectId}/storyboards`);
}

export function generateStoryboard(
  projectId: string,
  episodeNumber: number,
  input: { targetModel: StoryboardTargetModel; aspectRatio: StoryboardAspectRatio },
) {
  return request<Storyboard>(`/api/projects/${projectId}/storyboards/${episodeNumber}`, {
    method: "POST",
    body: JSON.stringify(input),
  });
}

export function saveStoryboard(projectId: string, episodeNumber: number, storyboard: Storyboard) {
  const { episodeTitle, styleBible, groups, continuityNotes } = storyboard;
  return request<Storyboard>(`/api/projects/${projectId}/storyboards/${episodeNumber}`, {
    method: "PUT",
    body: JSON.stringify({
      episodeNumber,
      episodeTitle,
      styleBible,
      groups,
      continuityNotes,
    }),
  });
}

export function getAssetLibrary(projectId: string) {
  return request<AssetLibrary | null>(`/api/projects/${projectId}/assets`);
}

export function getAssetBatchPlan(projectId: string) {
  return request<AssetBatchPlan | null>(`/api/projects/${projectId}/assets/batch-plan`);
}

export function confirmAssetBatchPlan(projectId: string, assetIds: string[]) {
  return request<AssetBatchPlan>(`/api/projects/${projectId}/assets/batch-plan`, {
    method: "POST",
    body: JSON.stringify({ assetIds }),
  });
}

export function queueAssetBatchPlan(projectId: string) {
  return request<ProjectTask[]>(`/api/projects/${projectId}/assets/batch-plan/queue`, {
    method: "POST",
  });
}

export function getProjectTasks(projectId: string) {
  return request<ProjectTask[]>(`/api/projects/${projectId}/tasks`);
}

export function retryProjectTask(projectId: string, taskId: string) {
  return request<ProjectTask>(`/api/projects/${projectId}/tasks/${taskId}/retry`, {
    method: "POST",
  });
}

export function resumeProjectTasks(projectId: string) {
  return request<ProjectTask[]>(`/api/projects/${projectId}/tasks/resume`, {
    method: "POST",
  });
}

export function extractAssetLibrary(projectId: string) {
  return request<AssetLibrary>(`/api/projects/${projectId}/assets/extract`, {
    method: "POST",
  });
}

export function enrichAssetLibrary(
  projectId: string,
  standard: AssetStandardSettings,
) {
  return request<{ items: AssetItem[] }>(`/api/projects/${projectId}/assets/enrich`, {
    method: "POST",
    body: JSON.stringify(standard),
  });
}

export function saveAssetLibrary(projectId: string, library: AssetLibrary) {
  return request<AssetLibrary>(`/api/projects/${projectId}/assets`, {
    method: "PUT",
    body: JSON.stringify({ items: library.items, standard: library.standard }),
  });
}

export function generateAssetReferenceImage(
  projectId: string,
  assetId: string,
  options?: {
    mode: "asset-card" | "state";
    stateLabel?: string;
    statePrompt?: string;
  },
) {
  return request<AssetLibrary>(`/api/projects/${projectId}/assets/${assetId}/images`, {
    method: "POST",
    body: options ? JSON.stringify(options) : undefined,
  });
}

export function createAssetIdentityMaster(
  projectId: string,
  assetId: string,
  sourceImageId: string,
  imageData: string,
) {
  return request<AssetLibrary>(
    `/api/projects/${projectId}/assets/${assetId}/identity-masters`,
    {
      method: "POST",
      body: JSON.stringify({ sourceImageId, imageData }),
    },
  );
}

export function setPrimaryAssetReferenceImage(
  projectId: string,
  assetId: string,
  imageId: string,
) {
  return request<AssetLibrary>(
    `/api/projects/${projectId}/assets/${assetId}/images/${imageId}/primary`,
    { method: "PUT" },
  );
}

export function getVideoProductionPlan(projectId: string) {
  return request<VideoProductionPlan>(`/api/projects/${projectId}/video-plan`);
}

export function confirmVideoProductionPlan(
  projectId: string,
  itemIds: string[],
  referenceImageIds: Record<string, Record<string, string>>,
) {
  return request<VideoProductionPlan>(`/api/projects/${projectId}/video-plan`, {
    method: "POST",
    body: JSON.stringify({ itemIds, referenceImageIds }),
  });
}

export function queueVideoProductionPlan(projectId: string, preparation?: {
  autoPrepare: true;
  replaceRejectedBatch?: string;
  testClipCount?: 0 | 1 | 2;
  autoExport?: boolean;
  continuation?: { sourceBatchId: string; sourceFingerprint: string; acceptSourceClips: true };
  storyboardUpdatedAt: string;
  assetLibraryUpdatedAt: string;
  itemIds?: string[];
  referenceImageIds: Record<string, Record<string, string>>;
}) {
  return request<ProjectTask[]>(`/api/projects/${projectId}/video-plan/queue`, {
    method: "POST",
    body: preparation ? JSON.stringify(preparation) : undefined,
  });
}

export function getAssetTunnelStatus() {
  return request<AssetTunnelStatus>("/api/settings/asset-tunnel");
}

export function startAssetTunnel(projectId: string) {
  return request<AssetTunnelStatus>(`/api/projects/${projectId}/asset-tunnel`, {
    method: "POST",
  });
}

export function stopAssetTunnel(projectId: string) {
  return request<AssetTunnelStatus>(`/api/projects/${projectId}/asset-tunnel`, {
    method: "DELETE",
  });
}

export function getLongform(projectId: string) {
  return request<import("../types").LongformRun | null>(`/api/projects/${projectId}/longform`);
}
export function setupLongform(projectId: string, settings: import("../types").LongformSettings) {
  return request<import("../types").LongformRun>(`/api/projects/${projectId}/longform`, {
    method: "POST", body: JSON.stringify(settings),
  });
}
export function switchLongformToDirect(projectId: string, run: import("../types").LongformRun) {
  return request<import("../types").LongformRun>(`/api/projects/${projectId}/longform/direct-mode`, {
    method: "POST", body: JSON.stringify({ runId: run.runId, revision: run.revision }),
  });
}
export function quickBuildStoryboards(projectId: string, screenplayUpdatedAt: string, targetModel: string, aspectRatio: string) {
  return request<Storyboard[]>(`/api/projects/${projectId}/storyboards/quick-build/all`, {
    method: "POST", body: JSON.stringify({ screenplayUpdatedAt, targetModel, aspectRatio }),
  });
}
export function advanceLongform(projectId: string, run: import("../types").LongformRun, batch = false, localOnly = false) {
  return request<import("../types").LongformRun>(`/api/projects/${projectId}/longform/advance`, {
    method: "POST", body: JSON.stringify({ runId: run.runId, revision: run.revision, batch, localOnly }),
  });
}
export function confirmLongformOutline(projectId: string, run: import("../types").LongformRun,
  bible: import("../types").StoryDigest, episodes: import("../types").SeriesOutline[]) {
  return request<import("../types").LongformRun>(`/api/projects/${projectId}/longform/outline`, {
    method: "PUT", body: JSON.stringify({ runId: run.runId, revision: run.revision, bible, episodes }),
  });
}
export function confirmLongformEpisode(projectId: string, run: import("../types").LongformRun,
  episode: import("../types").ScreenplayEpisode, continuity: import("../types").EpisodeContinuity, approve = true) {
  return request<import("../types").LongformRun>(`/api/projects/${projectId}/longform/episodes/${episode.episodeNumber}`, {
    method: "PUT", body: JSON.stringify({ runId: run.runId, revision: run.revision, episode, continuity, approve }),
  });
}
export function reviseLongformEpisode(projectId: string, run: import("../types").LongformRun, number: number) {
  return request<import("../types").LongformRun>(`/api/projects/${projectId}/longform/episodes/${number}/revise`, {
    method: "POST", body: JSON.stringify({ runId: run.runId, revision: run.revision }),
  });
}
export function publishLongform(projectId: string, run: import("../types").LongformRun, asDraft = false) {
  return request<import("../types").LongformRun>(`/api/projects/${projectId}/longform/publish`, {
    method: "POST", body: JSON.stringify({ runId: run.runId, revision: run.revision, asDraft }),
  });
}

export function forkLongform(projectId: string, run: import("../types").LongformRun) {
  return request<import("../types").LongformRun>(`/api/projects/${projectId}/longform/fork`, {
    method: "POST", body: JSON.stringify({ runId: run.runId, revision: run.revision }),
  });
}
export function getLongformHistory(projectId: string) {
  return request<{ runId: string; updatedAt: string; settings: import("../types").LongformSettings;
    episodes: import("../types").LongformRun["episodes"]; revisions: unknown[]; archivedEpisodes: import("../types").ScreenplayEpisode[]; outline: import("../types").SeriesOutline[] }[]>(`/api/projects/${projectId}/longform/history`);
}

export function getCharacterCatalog(projectId: string, search = "", page = 1) {
  return request<import("../types").CharacterCatalogPage>(`/api/projects/${projectId}/longform/characters?search=${encodeURIComponent(search)}&page=${page}`);
}
export function getCharacterDetail(projectId: string, name: string, page = 1) {
  return request<import("../types").CharacterCatalogDetail>(`/api/projects/${projectId}/longform/characters/detail?name=${encodeURIComponent(name)}&page=${page}`);
}
export function advanceCharacters(projectId: string, run: import("../types").LongformRun) {
  return request<import("../types").LongformRun>(`/api/projects/${projectId}/longform/characters/advance`, {
    method: "POST", body: JSON.stringify({runId: run.runId, revision: run.revision}),
  });
}
export function getBatchAssets(projectId: string) {
  return request<import("../types").BatchAssetList>(`/api/projects/${projectId}/longform/batch-assets`);
}
export function chooseBatchAsset(projectId: string, run: import("../types").LongformRun, id: string,
  choice: { action: "inherit" | "new" | "changed" | "bind"; assetId: string; imageId: string; state: string }) {
  return request<import("../types").LongformRun>(`/api/projects/${projectId}/longform/batch-assets/${id}`, {
    method: "PUT", body: JSON.stringify({runId: run.runId, revision: run.revision, ...choice}),
  });
}
export function nextChapterBatch(projectId: string, run: import("../types").LongformRun, episodeCount: number, productionConfirmed: boolean) {
  return request<import("../types").LongformRun>(`/api/projects/${projectId}/longform/next-batch`, {
    method: "POST", body: JSON.stringify({runId: run.runId, revision: run.revision, episodeCount, productionConfirmed}),
  });
}

export function reviewLongformEvidence(projectId: string, run: import("../types").LongformRun,
  review: import("../types").EvidenceReview, characters: import("../types").EvidenceCharacter[], assets: import("../types").EvidenceAsset[]) {
  return request<import("../types").LongformRun>(`/api/projects/${projectId}/longform/evidence-review`, {
    method: "PUT", body: JSON.stringify({ runId: run.runId, revision: run.revision,
      reviewId: review.reviewId, reviewVersion: review.reviewVersion, characters, assets }),
  });
}

export function getAssetAutomation(projectId: string) {
  return request<import("../types").AssetAutomation | null>(`/api/projects/${projectId}/assets/automation`);
}
export function startAssetAutomation(projectId: string, expectedUpdatedAt: string) {
  return request<import("../types").AssetAutomation>(`/api/projects/${projectId}/assets/automation`, {
    method: "POST", body: JSON.stringify({ expectedUpdatedAt }),
  });
}
export function pauseAssetAutomation(projectId: string) {
  return request<import("../types").AssetAutomation>(`/api/projects/${projectId}/assets/automation/pause`, { method: "POST" });
}

export function repairLongformSourceScope(projectId: string, run: import("../types").LongformRun) {
  return request<import("../types").LongformRun>(`/api/projects/${projectId}/longform/repair-source-scope`, {
    method: "POST", body: JSON.stringify({ runId: run.runId, revision: run.revision }),
  });
}

export function getTextChannelAvailability(refresh = false) {
  return request<{ supported: boolean; available: boolean | null; message: string; code?: string; detail?: string }>(
    `/api/settings/text-model/availability${refresh ? "?refresh=true" : ""}`,
  );
}


export function getH3PromptTemplate() {
  return request<H3PromptTemplate>("/api/prompt-templates/h3");
}

export function getSemanticPreview(projectId: string) {
  return request<import("../components/SemanticPreview").SemanticPreviewData>(`/api/projects/${projectId}/storyboards/semantic-preview`);
}


export function adoptSemanticBoards(projectId: string, versions: { screenplayUpdatedAt: string; storyboardUpdatedAt: string }) {
  return request(`/api/projects/${projectId}/storyboards/adopt-semantic`, { method: "POST", body: JSON.stringify(versions) });
}
export function listStoryboardRevisions(projectId: string) {
  return request<import("../components/SemanticPreview").StoryboardRevision[]>(`/api/projects/${projectId}/storyboards/revisions`);
}
export function restoreStoryboardRevision(projectId: string, revisionId: string, versions: { screenplayUpdatedAt: string; storyboardUpdatedAt: string }) {
  return request(`/api/projects/${projectId}/storyboards/revisions/${revisionId}/restore`, { method: "POST", body: JSON.stringify(versions) });
}

export function getLocalExportBatches(projectId: string) {
  return request<import("../types").LocalExportBatch[]>(`/api/projects/${projectId}/exports/batches`);
}
export function getLocalExports(projectId: string) {
  return request<import("../types").LocalVideoExport[]>(`/api/projects/${projectId}/exports`);
}
export function startLocalExport(projectId: string, batchId: string) {
  return request<import("../types").LocalVideoExport>(`/api/projects/${projectId}/exports`, {
    method: "POST", body: JSON.stringify({ batchId }),
  });
}
export function retryLocalExport(projectId: string, exportId: string) {
  return request<import("../types").LocalVideoExport>(`/api/projects/${projectId}/exports/${exportId}/retry`, { method: "POST" });
}

export type FilmProfile = { baseUrl:string; model:string; template:string; minSeconds:number; maxSeconds:number; maxImages:number; perClipFen:number; perSecondFen:number };
export type FilmState = {options?:{sourceUpdatedAt:string;kind:string;ratio:string;seconds:number;episodes:number;textFen:number;imageFen:number};scriptVersion?:string;assetVersion?:string;boardVersion?:string;status:string;stage:number;message:string;done?:number;total?:number;batchId?:string};
export const filmCatalog = () => request<{models:FilmProfile[];limitFen:number;reservedFen:number}>("/api/settings/video-catalog");
export type ProductionStatus = {
  batchId:string; total:number; done:number; active:number; running:number; queued:number; unsent:number; unsentFen:number;
  failed:number; interrupted:number; unknown:number; etaSeconds:number|null;
  estimateFen:number; completedFen:number; retrySeconds:number; message:string;
};
export const resumeProduction = (id:string, batch:ProductionStatus) =>
  request<{resumed:number}>(`/api/projects/${id}/film/production/${batch.batchId}/resume`,{
    method:"POST",body:JSON.stringify({expectedFen:batch.unsentFen,expectedCount:batch.interrupted})
  });
export const getProduction = (id:string) => request<ProductionStatus|null>(`/api/projects/${id}/film/production`);
export const getFilm = (id:string) => request<FilmState|null>(`/api/projects/${id}/film`);
export const startFilm = (id:string,options:object) => request<FilmState>(`/api/projects/${id}/film`,{method:"POST",body:JSON.stringify(options)});
export const previewApi = (id:string,selectedItemIds:string[],referenceImageIds:Record<string,Record<string,string>>) =>
  request<{clips:{ids:string[];seconds:number;priceFen:number;prompt:string}[];model:string;template:string}|null>(
    `/api/projects/${id}/video-plan/preview-api`,{method:"POST",body:JSON.stringify({selectedItemIds,referenceImageIds})});

export const getSourceSummary = (id:string) =>
  request<Pick<SourceDocument,"title"|"charCount"|"updatedAt">|null>(`/api/projects/${id}/source-summary`);

export type FilmCut = {
  fingerprint:string; model:string; active:boolean; busyElsewhere:boolean; pendingExport:boolean;
  exportId:string|null; retryBatch:string|null;
  clips:{ids:string[]; seconds:number; priceFen:number; prompt:string; takeId:string|null}[];
};
export const getFilmCut = (id:string) => request<FilmCut>(`/api/projects/${id}/film/cut`);
export const finishFilm = (id:string,fingerprint:string,acceptCharges:boolean) =>
  request<{batchId:string;local:boolean;exportId?:string}>(`/api/projects/${id}/film/finish`,{
    method:"POST",body:JSON.stringify({fingerprint,acceptCharges})});
