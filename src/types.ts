export type PageId =
  | "film"
  | "director"
  | "canvas"
  | "workspace"
  | "projects"
  | "overview"
  | "source"
  | "storyboard"
  | "skills"
  | "assets"
  | "video"
  | "prompts"
  | "tasks"
  | "plugins"
  | "api"
  | "sync"
  | "library"
  | "export";

export type ProjectStage = "text" | "script" | "storyboard" | "assets" | "video";

export interface Project {
  id: string;
  name: string;
  description: string;
  stage: ProjectStage;
  createdAt: string;
  updatedAt: string;
}

export interface SourceDocument {
  projectId: string;
  title: string;
  content: string;
  charCount: number;
  chapterCount: number;
  updatedAt: string;
}

export interface AnalysisCandidate {
  name: string;
  mentions: number;
  chapters: number[];
  evidence?: string;
}

export interface PlotNode {
  index: number;
  title: string;
  charCount: number;
  opening: string;
  closing: string;
}

export interface StoryAnalysis {
  projectId: string;
  engine: string;
  sourceUpdatedAt: string;
  updatedAt: string;
  characters: AnalysisCandidate[];
  scenes: AnalysisCandidate[];
  plotNodes: PlotNode[];
  coverage?: { processedCharacters: number; totalCharacters: number; processedChapters: number; totalChapters: number;
    chapterStart: number; chapterEnd: number; semanticAnalysis: false; candidateLimit: null } | null;
}

export interface TextModelSettings {
  provider: "openai-compatible";
  baseUrl: string;
  model: string;
  hasCredential: boolean;
  configured: boolean;
  updatedAt: string | null;
}

export interface TextModelConnection {
  connected: boolean;
  model: string;
  latencyMs: number;
  message: string;
}

export interface ImageModelSettings {
  provider: "openai-compatible";
  baseUrl: string;
  model: string;
  hasCredential: boolean;
  configured: boolean;
  concurrency: number;
  updatedAt: string | null;
}

export interface VideoModelSettings {
  provider: "openai-compatible";
  baseUrl: string;
  model: string;
  hasCredential: boolean;
  configured: boolean;
  concurrency: number;
  updatedAt: string | null;
}

export interface ComfyUIVideoSettings {
  provider: "comfyui-h3";
  baseUrl: string;
  model: "MiniMax H3";
  workflowName: string;
  workflowJson: string;
  allowInsecureTls: boolean;
  workflowConfigured: boolean;
  configured: boolean;
  updatedAt: string | null;
}

export interface VideoBackendSettings {
  activeBackend: "api" | "comfyui";
  configured: boolean;
  apiConfigured: boolean;
  comfyuiConfigured: boolean;
  updatedAt: string | null;
}

export type SyncState = "disabled" | "ready" | "syncing" | "conflict" | "error";

export interface SyncStatus {
  enabled: boolean;
  folderPath: string;
  deviceId: string;
  deviceName: string;
  state: SyncState;
  dirty: boolean;
  lastSyncedAt: string | null;
  latestDeviceName: string;
  latestUpdatedAt: string | null;
  suggestedFolders: Array<{ label: string; path: string }>;
  error: string;
}

export interface ScriptCharacter {
  name: string;
  identity: string;
  goal: string;
  obstacle: string;
  arc: string;
}

export interface ScriptRelationship {
  fromCharacter: string;
  toCharacter: string;
  publicRelation: string;
  trueAttitude: string;
  tension: string;
}

export interface ScriptScene {
  index: number;
  chapter: string;
  heading: string;
  characters: string[];
  objective: string;
  conflict: string;
  turn: string;
  outcome: string;
}

export interface ScriptPlan {
  projectId: string;
  model: string;
  sourceUpdatedAt: string;
  updatedAt: string;
  title: string;
  format: string;
  logline: string;
  coreConflict: string;
  characters: ScriptCharacter[];
  relationships: ScriptRelationship[];
  scenes: ScriptScene[];
  adaptationNotes: string[];
}

export type ScreenplayMode = "faithful" | "commercial";
export type ScreenplayBeatKind = "action" | "dialogue" | "voiceover";
export type ScreenplayOrigin = "source" | "translation" | "suggestion";
export type ScreenplayStatus = "draft" | "approved";
export type ScreenplayFidelityStatus = "unchecked" | "passed" | "review";

export interface ScreenplayBeat {
  kind: ScreenplayBeatKind;
  speaker: string;
  text: string;
  sourceRef: string;
  origin: ScreenplayOrigin;
  estimatedSeconds: number;
}

export interface ScreenplayScene {
  index: number;
  heading: string;
  characters: string[];
  props: string[];
  objective: string;
  obstacle: string;
  estimatedSeconds: number;
  sourceRefs: string[];
  beats: ScreenplayBeat[];
  result: string;
}

export interface ScreenplayEpisode {
  episodeNumber: number;
  title: string;
  sourceRange: string;
  objective: string;
  centralConflict: string;
  stateChange: string;
  targetSeconds: number;
  estimatedSeconds: number;
  scenes: ScreenplayScene[];
  endingState: string;
  hook: string;
  qualityNotes: string[];
  fidelityStatus: ScreenplayFidelityStatus;
  fidelityNotes: string[];
}

export interface Screenplay {
  sourceScopeIssue?: string | null;
  approvalBasis?: "human" | "automatic" | "ai-assisted" | null;
  projectId: string;
  model: string;
  sourceUpdatedAt: string;
  planUpdatedAt: string;
  updatedAt: string;
  status: ScreenplayStatus;
  approvedAt: string | null;
  adaptationMode: ScreenplayMode;
  targetSeconds: number;
  episodeCount: number;
  episodes: ScreenplayEpisode[];
  continuityNotes: string[];
}

export type StoryboardTargetModel = string;
export type StoryboardAspectRatio = "16:9" | "9:16";

export interface StoryboardSegment {
  startSeconds: number;
  endSeconds: number;
  camera: string;
  action: string;
  motionVisual: string;
  expression: string;
  environment: string;
  effects: string;
  sound: string;
}

export interface StoryboardGroup {
  takeSkill?:import("./lib/directorSkills").Skill;
  authoredAssetIds?:string[] | null;
  index: number;
  sceneIndex: number;
  startSeconds: number;
  endSeconds: number;
  durationSeconds: number;
  purpose: string;
  hookType: string;
  metadata: string;
  sceneDescription: string;
  firstFrameLock: string;
  segments: StoryboardSegment[];
  qualityBase: string;
  visualStyle: string;
  subjects: string[];
  spatialRelations: string;
  actionTimeline: string;
  cameraLanguage: string;
  emotionalTurn: string;
  keyDialogue: string;
  negativePrompt: string;
  generationParams: string;
  videoPrompt: string;
}

export interface Storyboard {
  segmentationVersion?: "semantic-v2"|"legacy-fixed-v1";
  contentVersion: string;
  editedPromptIndices?: number[];
  directorSkill?: {id:string; name:string; version:string; builtin:boolean} | null;
  manuallyEdited?: boolean;
  projectId: string;
  model: string;
  targetModel: StoryboardTargetModel;
  aspectRatio: StoryboardAspectRatio;
  fps: number;
  totalSeconds: number;
  screenplayUpdatedAt: string;
  updatedAt: string;
  episodeNumber: number;
  episodeTitle: string;
  styleBible: string;
  groups: StoryboardGroup[];
  continuityNotes: string[];
}

export type AssetKind = "character" | "scene" | "prop";
export type AssetStatus = "draft" | "confirmed";
export type AssetVisualStandard =
  | "live-action"
  | "guofeng-3d"
  | "handpainted-3d2d"
  | "western-dark-medieval"
  | "victorian-gothic";
export type CostumeEra =
  | "auto"
  | "xia"
  | "shang"
  | "zhou"
  | "qin"
  | "han"
  | "three-kingdoms"
  | "jin"
  | "northern-southern"
  | "sui"
  | "tang"
  | "five-dynasties"
  | "song"
  | "yuan"
  | "ming"
  | "qing";

export interface AssetStandardSettings {
  visualStandard: AssetVisualStandard;
  costumeEra: CostumeEra;
}

export interface AssetImageVersion {
  id: string;
  url: string;
  prompt: string;
  model: string;
  taskId: string;
  aspectRatio: string;
  resolution: string;
  cost: number | null;
  identityReferenceImageId: string;
  role: "asset-card" | "state";
  stateLabel: string;
  createdAt: string;
}

export interface AssetIdentityMaster {
  id: string;
  url: string;
  sourceImageId: string;
  createdAt: string;
}

export interface AssetItem {
  confirmationSource?: "manual" | "automation";
  id: string;
  kind: AssetKind;
  name: string;
  status: AssetStatus;
  appearances: string[];
  sourceRefs: string[];
  description: string;
  visualAnchor: string;
  continuityNotes: string;
  referencePrompt: string;
  promptStandardSignature: string;
  referenceImages: AssetImageVersion[];
  primaryReferenceImageId: string | null;
  identityMasters: AssetIdentityMaster[];
  identityMasterId: string | null;
  plannedStates?: { id: string; label: string; description: string }[];
}

export interface AssetLibrary {
  projectId: string;
  screenplayUpdatedAt: string;
  storyboardUpdatedAt: string | null;
  updatedAt: string;
  standard: AssetStandardSettings;
  items: AssetItem[];
}

export interface AssetBatchPlanItem {
  assetId: string;
  assetKind: AssetKind;
  name: string;
  prompt: string;
  aspectRatio: string;
  existingVersionCount: number;
}

export interface AssetBatchPlan {
  projectId: string;
  items: AssetBatchPlanItem[];
  estimatedUnitCost: number | null;
  estimatedTotalCost: number | null;
  costSampleCount: number;
  assetLibraryUpdatedAt: string;
  confirmedAt: string;
  current: boolean;
  updatedAt: string;
}

export interface VideoPlanAssetReference {
  requiresStateSelection?: boolean;
  assetId: string;
  kind: AssetKind;
  name: string;
  imageId: string;
  imageUrl: string;
  direct: boolean;
  availableImages: Array<{
    id: string;
    url: string;
    label: string;
    identityReferenceImageId: string;
    identityMasterId: string;
    identityMasterUrl: string;
  }>;
  identityMasterId: string;
  identityMasterUrl: string;
}

export interface VideoClipPreview {
  ids:string[];
  seconds:number;
  priceFen:number;
  prompt:string;
  slots:{
    slot:string; name:string; label:string; ids:string[];
    image?:{reference:number; option:number; master:boolean};
  }[];
}
export interface VideoQuote {
  quoteVersion:string;
  firstTest?:VideoClipPreview & {itemId:string; quoteVersion:string};
  clips:VideoClipPreview[];
  model:string;
  template:string;
  library?:{total:number; missing:number; voices:number; automatic?:boolean}|null;
}

export interface VideoProductionPlanItem {
  manualPrompt?:boolean;
  skillDirected?:boolean;
  authored?:boolean;
  id: string;
  episodeNumber: number;
  episodeTitle: string;
  groupIndex: number;
  sceneIndex: number;
  durationSeconds: number;
  aspectRatio: StoryboardAspectRatio;
  targetModel: StoryboardTargetModel;
  purpose: string;
  prompt: string;
  assetReferences: VideoPlanAssetReference[];
  blockingReasons: string[];
  ready: boolean;
}

export type EpisodeFocus = Pick<Storyboard,"projectId"|"episodeNumber"|"contentVersion">;
export type OpenEpisode = (page:"storyboard"|"assets"|"video", focus:EpisodeFocus)=>void;

export type VideoAssetIssue = Pick<VideoPlanAssetReference,"assetId"|"name"|"kind"> & {
  code:"unconfirmed"|"noImage"|"missingFile"|"missingMaster"|"noState"|"invalidState";
  message:string;
};

export interface VideoSegment {
  ids:string[];
  seconds:number;
  priceFen:number|null;
}

export interface VideoProductionPlan {
  segments?:VideoSegment[];
  sourceNotes?:Record<string,string[]>;
  assetIssues?:Record<string,VideoAssetIssue[]>;
  episodeVersions: Record<number,string>;
  episodeFocus?:EpisodeFocus;
  promptSources:Record<string,{text:string; skill:string; local:boolean; edited:boolean}>;
  legacyEpisodeNumbers?:number[];
  unavailableImages?: Record<string,Record<string,string>>;
  h3BlockedStarts?: string[];
  directorRevision?:number | null;
  directorAudio?:boolean;
  batchItemIds: string[];
  batchIssue: string;
  batchSubmitted: boolean;
  continuation: {
    sourceBatchId: string;
    sourceFingerprint: string;
    episodeNumber: number;
    reusedCount: number;
    remainingCount: number;
    remainingSeconds: number;
    totalSeconds: number;
    remainingItemIds: string[];
  } | null;
  projectId: string;
  items: VideoProductionPlanItem[];
  selectedItemIds: string[];
  referenceImageIds: Record<string, Record<string, string>>;
  storyboardUpdatedAt: string;
  assetLibraryUpdatedAt: string;
  current: boolean;
  confirmedAt: string | null;
}

export interface AssetTunnelStatus {
  provider: "cloudflare-quick-tunnel" | "asset-library";
  installed: boolean;
  running: boolean;
  projectId: string | null;
  publicUrl: string | null;
  exposedAssetCount: number;
  error: string;
  warning: string;
}

export type ProjectTaskStatus = "queued" | "running" | "completed" | "failed" | "interrupted";

export interface ProjectTask {
  recoveryBlock?: "" | "unknown" | "refund" | "predecessor" | "history";
  holdReason?: string;
  id: string;
  projectId: string;
  type: "asset-image" | "video";
  status: ProjectTaskStatus;
  title: string;
  assetId: string;
  assetKind: AssetKind | "video";
  providerTaskId: string;
  model: string;
  resultUrl: string;
  cost: number | null;
  batchId: string;
  error: string;
  attemptCount: number;
  createdAt: string;
  updatedAt: string;
}

export interface StoryDigest {
  summary: string;
  characters: string[];
  relationships: string[];
  timeline: string[];
  openThreads: string[];
  worldRules: string[];
}
export interface SeriesOutline {
  episodeNumber: number;
  title: string;
  objective: string;
  conflict: string;
  turn: string;
  hook: string;
}
export interface EpisodeContinuity {
  timeAndPlace: string;
  characterStates: string[];
  relationships: string[];
  knownInformation: string[];
  props: string[];
  unresolvedThreads: string[];
}
export interface LongformSettings {
  sourceKind?: "novel" | "script";
  generationMode?: "detailed" | "direct";
  workflow?: "whole-book" | "chapter-batches";
  chaptersPerBatch?: number;
  episodeCount: number;
  targetSeconds: 60 | 90 | 120 | 180;
  adaptationMode: ScreenplayMode;
  inputBudget: number;
}
export interface EvidenceCharacter {
  name: string; aliases: string[]; description: string; evidence: string[];
}
export interface EvidenceAsset {
  kind: AssetKind; name: string; state: string; evidence: string[];
}
export interface EvidenceReview {
  deferred?: boolean;
  importPreview?: { characters: number; assets: number; heldCharacters: number; heldAssets: number };
  canNormalizeQuotes?: boolean;
  normalizedCount?: number;
  suggestion?: { category: "characters" | "assets"; index: number; quoteIndex: number; text: string };
  reviewId: string; reviewVersion: number; charactersOnly: boolean; assetsOnly?: boolean;
  chunk: { index: number; title: string }; source: string;
  data: { characters: EvidenceCharacter[]; assets?: EvidenceAsset[] };
  issues: { category: "characters" | "assets"; index: number; name: string; label: string; field: string; message: string }[];
}
export interface LongformRun {
  replyRecovery?: { replyId: string; status: string; errorCode: string; finishReason: string | null;
    characters: number; canReparse: boolean; savedAt: string };
  sourceScopeIssue?: string | null;
  repairedFromRunId?: string | null;
  batchGeneration?: boolean; batchReviewPending?: boolean;
  bibleProgress?: { completed: number; total: number } | null;
  pendingReview?: EvidenceReview | null;
  pendingReviewCount?: number;
  reviewQueue?: { reviewId: string; title: string; index: number; characters: number; assets: number }[];
  chapterStart?: number; chapterEnd?: number; totalSourceChapters?: number; episodeOffset?: number;
  characterBatches?: number; characterNames?: number; characterFindings?: number;
  runId: string;
  projectId: string;
  revision: number;
  sourceUpdatedAt: string;
  settings: LongformSettings;
  stale: boolean;
  phase: "analysis" | "bible" | "outline" | "outline_review" | "episodes" | "batch_review" | "complete";
  analyzedBatches: number;
  batches: { index: number; title: string; start: number; end: number; part: number; summary: string | null }[];
  chapters: { index: number; title: string; start: number; end: number }[];
  ranges: { episodeNumber: number; start: number; end: number; sourceRange: string; sourceRefs: string[] }[];
  bible: StoryDigest | null;
  outline: SeriesOutline[];
  outlineApproved: boolean;
  episodes: { episode: ScreenplayEpisode; continuity: EpisodeContinuity; approved: boolean }[];
  historyCount: number;
  publishedAt?: string;
  updatedAt: string;
}

export interface CharacterCatalogPage {
  runId: string; total: number; page: number; pageSize: number;
  characterBatches: number; characterNames: number; characterFindings: number; totalBatches: number;
  items: { name: string; findingCount: number; chapterCount: number; aliases: string[]; description: string; firstChapter: string; evidence: string[] }[];
}
export interface CharacterCatalogDetail {
  runId: string; name: string; total: number; page: number; pageSize: number;
  items: { batch: number; chapter: string; aliases: string[]; description: string; evidence: string[] }[];
}
export interface BatchAssetList {
  runId: string;
  items: { id: string; kind: AssetKind; name: string; state: string; sources: { batch: number; chapter: string; evidence: string[] }[];
    decision: { action: string; assetId: string; imageId: string; state: string; stateLabel?: string } | null }[];
  assets: { id: string; kind: AssetKind; name: string; status: AssetStatus; images: { id: string; label: string; url: string }[] }[];
}

export interface AssetAutomation {
  assetIds: string[];
  id?: string; projectId: string; status: "preparing" | "generating" | "completed" | "failed" | "interrupted" | "paused";
  total: number; prepared: number; completed: number; existingKept: number; failed: number; running: number; queued: number;
  error: string; pauseRequested?: boolean; updatedAt?: string; batchId?: string;
  progressMessage?: string; activeAssetNames?: string[]; requestStartedAt?: string | null;
  pendingPreparation?: number; preparationProblems?: { name: string; reason: string }[];
}


export interface H3PromptTemplate {
  id: string;
  name: string;
  sourceFilename: string;
  source: string;
  visualStandard: "live-action";
  enabled: boolean;
  sha256: string;
  content: string;
}

export interface LocalExportBatch {
  batchId: string;
  createdAt: string;
  clipCount: number;
  completedCount: number;
  reusedClipCount: number;
  newClipCount: number;
  ready: boolean;
  autoExportRequested: boolean;
  autoExportPending: boolean;
  autoExportError: string;
  reasons: string[];
  clips: { id: string; planItemId: string; title: string }[];
}

export interface LocalVideoExport {
  id: string;
  projectId: string;
  batchId: string;
  status: "queued" | "running" | "completed" | "failed" | "interrupted";
  createdAt: string;
  updatedAt: string;
  stage: string;
  completedClips: number;
  clipCount: number;
  completedSteps: number;
  stepCount: number;
  error: string;
  retryOf: string | null;
  result: { durationSeconds: number; width: number; height: number; fps: number } | null;
  episodes?: Array<{ episodeNumber: number; clipCount: number; durationSeconds: number; downloadUrl: string }>;
  downloadUrl: string | null;
}
