from __future__ import annotations

import base64
import binascii
import hashlib
import json
import os
import re
import sqlite3
import subprocess
import threading
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager, contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlparse
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

import httpx
import imageio_ffmpeg
from fastapi import BackgroundTasks, FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from keyring.errors import KeyringError
from fastapi.staticfiles import StaticFiles
from server import device_settings, operator_access
from pydantic import (
    UUID4,
    BaseModel,
    Field,
    StringConstraints,
    ValidationError,
    field_validator,
    model_validator,
)

from server import film_cut
from server import production
from contextlib import ExitStack
from server import reference_delivery as delivery, video_providers as providers
from server import prepared_film, hosted_assets, asset_library_routes, project_cover
from server.local_export import initialize_local_exports,interrupt_local_exports,register_local_exports,request_auto_export
from server.asset_card_generation import build_asset_card_messages
from server.asset_tunnel import TemporaryAssetTunnel
from server.credential_store import CredentialStore, SystemCredentialStore
from server.script_planning import build_script_messages, extract_json_object
from server.screenplay_generation import (
    build_screenplay_episode_messages,
    build_screenplay_refinement_messages,
    canonical_source_reference,
)
from server.batch_assets import apply_batch_reference_choices
from server import happywan, canvas_models
from server.video_submission import queue_digest, queue_receipt, record_queue_receipt, quote_version
from server.video_submission import initialize_video_submissions, current_batch_scope, submission_fingerprint, find_video_submission
from server.creative_canvas import CanvasHost
from server.video_continuation import initialize_video_continuations,latest_continuation,source_context,reused_jobs
from server import source_import
from server.chapters import chapter_index, recognized_chapter_count, require_narrative, episode_ranges
from server.asset_automation import (initialize_asset_automation, interrupt_asset_automation, register_asset_automation_routes, assert_asset_automation_idle)
from server.asset_recast import initialize_asset_recast, register_asset_recast
from server.h3_prompting import build_h3_reference_messages
from server.h3_user_template import USER_LIVE_ACTION_TEMPLATE, user_h3_template_info
from server.h3_references import (reference_capacity, complete_reference_selection, reference_audit, references_from_items, expand_reference_workflow, reference_asset_contracts, authoritative_subject_definitions, bind_prompt_subjects)
from server.h3_execution import exact_dialogue, validate_speech_execution
from server.h3_reply import normalize_h3_prompt, validate_h3_sections, validate_h3_times, normalize_source_dialogue
from server.model_reply import retain_chat_response
from server.text_parameters import provider_error_summary, inspect_text_availability
from server import director, media_library, project_media
from server.longform import (initialize_longform, register_longform_routes, retain_source, published_episode_range, approve_published_batch, published_scope_issue)
from server.quick_storyboard import group_source_literals
from server.storyboard_revisions import (RevisionRequest, board_version, protect_candidate,
                                         initialize_storyboard_revisions, register_storyboard_revisions)
from server.semantic_storyboard import semantic_blueprints,visible_scene_characters,visible_body_findings,VERSION as SEMANTIC_VERSION
from server.story_analysis import analyze_story
from server.storyboard_generation import build_storyboard_messages
from server.director_boards import register_director_boards, model_group
from server.director_skills import SkillStamp, builtin
from server.sync_service import CrossDeviceSync, SyncConflictError, SyncNotReadyError

ProjectStage = Literal["text", "script", "storyboard", "assets", "video"]
ProjectName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
ModelIdentifier = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]
SourceTitle = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]
SourceContent = Annotated[str, StringConstraints(min_length=1, max_length=20_000_000)]
VIDEO_REQUEST_SECONDS = 30
H3_REQUEST_SECONDS = 15
COMFYUI_PLACEHOLDER = re.compile(r"\{\{([a-z0-9_]+)\}\}")
H3_DIRECTOR_STORYBOARD_SKILL = (
    Path(__file__).parent / "prompts" / "h3-director-storyboard-skill-zh.txt"
).read_text(encoding="utf-8")


class ProjectCreate(BaseModel):
    creationId: UUID4 | None = None
    name: ProjectName
    description: str = ""


class ProjectStageUpdate(BaseModel):
    stage: ProjectStage


class SourcePreview(BaseModel):
    content: SourceContent


class SourceUpsert(BaseModel):
    expectedUpdatedAt: str | None = None
    title: SourceTitle
    content: SourceContent


class ProjectOut(BaseModel):
    id: str
    name: str
    description: str
    stage: ProjectStage
    createdAt: str
    updatedAt: str


class SourceOut(BaseModel):
    projectId: str
    title: str
    content: str
    charCount: int
    chapterCount: int
    updatedAt: str


class AnalysisCandidate(BaseModel):
    name: str
    mentions: int
    chapters: list[int]
    evidence: str = ""


class AnalysisRequest(BaseModel):
    expectedSourceUpdatedAt: str | None = Field(default=None, max_length=80)
    expectedAnalysisUpdatedAt: str | None = Field(default=None, max_length=80)
    startChapter: int = Field(default=1, ge=1)
    chapterCount: int = Field(default=10, ge=1, le=30)


class AnalysisCoverage(BaseModel):
    processedCharacters: int
    totalCharacters: int
    processedChapters: int
    totalChapters: int
    chapterStart: int
    chapterEnd: int
    semanticAnalysis: Literal[False] = False
    candidateLimit: None = None


class PlotNode(BaseModel):
    index: int
    title: str
    charCount: int
    opening: str
    closing: str


class StoryAnalysisOut(BaseModel):
    projectId: str
    engine: str
    sourceUpdatedAt: str
    updatedAt: str
    characters: list[AnalysisCandidate]
    scenes: list[AnalysisCandidate]
    plotNodes: list[PlotNode]
    coverage: AnalysisCoverage | None = None


class TextModelSettingsUpdate(BaseModel):
    baseUrl: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
    model: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]
    apiKey: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)] | None = None

    @field_validator("baseUrl")
    @classmethod
    def validate_base_url(cls, value: str) -> str:
        try:
            parsed = urlparse(value)
            valid = (parsed.scheme in {"http", "https"} and parsed.hostname
                     and parsed.username is None and parsed.password is None
                     and not parsed.query and not parsed.fragment and not parsed.params
                     and not any(c.isspace() or c in "\\?#" for c in value)
                     and parsed.port != 0)
        except ValueError:
            valid = False
        if not valid:
            raise ValueError("请填写不含账号、密钥或查询参数的服务根地址")
        return value.rstrip("/")


class TextModelSettingsOut(BaseModel):
    provider: Literal["openai-compatible"]
    baseUrl: str
    model: str
    hasCredential: bool
    configured: bool
    updatedAt: str | None


class TextModelConnectionOut(BaseModel):
    connected: bool
    model: str
    latencyMs: int
    message: str


def imported_after(stamp: str, created: str) -> bool:
    try:
        return datetime.fromisoformat(stamp) > datetime.fromisoformat(created)
    except (TypeError, ValueError):
        return False


def image_token(value: str) -> str:
    # Some providers display a full Authorization value next to the API key.
    token = re.sub(r"^Bearer[ \t]+", "", value.strip(), flags=re.I)
    if not token or token.lower() == "bearer" or not re.fullmatch(r"[!-~]+", token):
        raise ValueError("请仅填写图像服务商提供的 API 密钥")
    return token


def image_service_error(action: str, status: int) -> str:
    if status in (401, 403):
        reason = "鉴权失败" if status == 401 else "拒绝访问"
        return (f"图像服务{action}{reason}（HTTP {status}）。请在管理中心检查图像 API 密钥和模型权限，"
                "保存后点「免生图测试连接」。")
    return f"图像服务{action}失败（HTTP {status}）"


class ImageModelSettingsUpdate(TextModelSettingsUpdate):
    @field_validator("apiKey")
    @classmethod
    def validate_image_key(cls, value: str | None) -> str | None:
        return image_token(value) if value is not None else None

    concurrency: int = Field(default=3, ge=1, le=8)


class ImageModelSettingsOut(BaseModel):
    provider: Literal["openai-compatible"]
    baseUrl: str
    model: str
    hasCredential: bool
    configured: bool
    concurrency: int
    updatedAt: str | None


MAX_VIDEO_CONCURRENCY = 200
VIDEO_RECEIPT_WAIT_SECONDS = 5 * 60
VIDEO_POLL_READ_SECONDS = 40 * 60


class VideoModelSettingsUpdate(TextModelSettingsUpdate):
    concurrency: int = Field(default=3, ge=1, le=MAX_VIDEO_CONCURRENCY)


class VideoModelSettingsOut(BaseModel):
    provider: Literal["openai-compatible"]
    baseUrl: str
    model: str
    hasCredential: bool
    configured: bool
    concurrency: int
    updatedAt: str | None


class SyncSettingsUpdate(BaseModel):
    folderPath: Annotated[
        str, StringConstraints(strip_whitespace=True, max_length=2000)
    ]
    deviceName: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)
    ]
    enabled: bool


class SyncActionRequest(BaseModel):
    force: bool = False


class SyncFolderOption(BaseModel):
    label: str
    path: str


class SyncStatusOut(BaseModel):
    enabled: bool
    folderPath: str
    deviceId: str
    deviceName: str
    state: Literal["disabled", "ready", "syncing", "conflict", "error"]
    dirty: bool
    lastSyncedAt: str | None
    latestDeviceName: str
    latestUpdatedAt: str | None
    suggestedFolders: list[SyncFolderOption]
    error: str


class ComfyUIVideoSettingsUpdate(BaseModel):
    baseUrl: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
    workflowName: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)
    ]
    workflowJson: Annotated[str, StringConstraints(min_length=2, max_length=20_000_000)]
    allowInsecureTls: bool = False

    @field_validator("baseUrl")
    @classmethod
    def validate_base_url(cls, value: str) -> str:
        parsed = urlparse(value)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("ComfyUI 地址必须是有效的 http 或 https 地址")
        return value.rstrip("/")

    @field_validator("workflowJson")
    @classmethod
    def validate_workflow_json(cls, value: str) -> str:
        try:
            workflow = json.loads(value)
        except ValueError as error:
            raise ValueError("工作流必须是有效的 API 格式 JSON") from error
        if not isinstance(workflow, dict) or not workflow:
            raise ValueError("工作流必须是非空的 API 格式 JSON 对象")
        placeholders = comfyui_workflow_placeholders(workflow)
        if "prompt" not in placeholders:
            raise ValueError("工作流缺少 {{prompt}} 提示词占位符")
        if "reference_1" not in placeholders:
            raise ValueError("工作流缺少 {{reference_1}} 首张参考图占位符")
        unsupported = {
            item
            for item in placeholders
            if item not in {"prompt", "seconds", "width", "height", "seed"}
            and not re.fullmatch(r"reference_[1-9][0-9]*", item)
        }
        if unsupported:
            raise ValueError(f"工作流包含不支持的占位符：{', '.join(sorted(unsupported))}")
        return json.dumps(workflow, ensure_ascii=False)


class ComfyUIVideoSettingsOut(BaseModel):
    provider: Literal["comfyui-h3"]
    baseUrl: str
    model: Literal["MiniMax H3"]
    workflowName: str
    workflowJson: str
    allowInsecureTls: bool
    workflowConfigured: bool
    configured: bool
    updatedAt: str | None


class VideoBackendUpdate(BaseModel):
    activeBackend: Literal["api", "comfyui"]


class VideoBackendOut(BaseModel):
    activeBackend: Literal["api", "comfyui"]
    configured: bool
    apiConfigured: bool
    comfyuiConfigured: bool
    updatedAt: str | None


class ScriptCharacter(BaseModel):
    name: str
    identity: str
    goal: str
    obstacle: str
    arc: str


class ScriptRelationship(BaseModel):
    fromCharacter: str
    toCharacter: str
    publicRelation: str
    trueAttitude: str
    tension: str


class ScriptScene(BaseModel):
    index: int
    chapter: str
    heading: str
    characters: list[str]
    objective: str
    conflict: str
    turn: str
    outcome: str


class ScriptPlanPayload(BaseModel):
    title: str
    format: str
    logline: str
    coreConflict: str
    characters: list[ScriptCharacter]
    relationships: list[ScriptRelationship]
    scenes: list[ScriptScene]
    adaptationNotes: list[str]


class ScriptPlanOut(ScriptPlanPayload):
    projectId: str
    model: str
    sourceUpdatedAt: str
    updatedAt: str


class ScreenplayGenerateRequest(BaseModel):
    adaptationMode: Literal["faithful", "commercial"]
    targetSeconds: Literal[60, 90, 120, 180]
    episodeCount: int

    @field_validator("episodeCount")
    @classmethod
    def validate_episode_count(cls, value: int) -> int:
        if value < 1 or value > 5:
            raise ValueError("分集数必须在 1 到 5 之间")
        return value


class ScreenplayBeat(BaseModel):
    kind: Literal["action", "dialogue", "voiceover"]
    speaker: str
    text: str
    sourceRef: str
    origin: Literal["source", "translation", "suggestion"]
    estimatedSeconds: int


class ScreenplayScene(BaseModel):
    index: int
    heading: str
    characters: list[str]
    props: list[str]
    objective: str
    obstacle: str
    estimatedSeconds: int
    sourceRefs: list[str]
    beats: list[ScreenplayBeat]
    result: str


class ScreenplayEpisode(BaseModel):
    episodeNumber: int
    title: str
    sourceRange: str
    objective: str
    centralConflict: str
    stateChange: str
    targetSeconds: int
    estimatedSeconds: int
    scenes: list[ScreenplayScene]
    endingState: str
    hook: str
    qualityNotes: list[str]
    fidelityStatus: Literal["unchecked", "passed", "review"] = "unchecked"
    fidelityNotes: list[str] = Field(default_factory=list)


class ScreenplayRefinementResult(BaseModel):
    episode: ScreenplayEpisode
    fidelityStatus: Literal["passed", "review"] = "review"
    fidelityNotes: list[str] = Field(default_factory=list)
    revisionNotes: list[str] = Field(default_factory=list)


class ScreenplayPayload(BaseModel):
    adaptationMode: Literal["faithful", "commercial"]
    targetSeconds: int
    episodeCount: int
    episodes: list[ScreenplayEpisode]
    continuityNotes: list[str]
    approvalBasis: Literal["human", "ai-assisted", "automatic"] | None = None


class ScreenplayApprovalRequest(BaseModel):
    automatic: bool = False
    acceptCurrentDraft: bool = False
    expectedUpdatedAt: str | None = None


class ScreenplayOut(ScreenplayPayload):
    sourceScopeIssue: str | None = None
    projectId: str
    model: str
    sourceUpdatedAt: str
    planUpdatedAt: str
    updatedAt: str
    status: Literal["draft", "approved"]
    approvedAt: str | None


class StoryboardGenerateRequest(BaseModel):
    segmentationVersion: Literal["legacy-fixed-v1", "semantic-v2"] = "semantic-v2"
    targetModel: ModelIdentifier
    aspectRatio: Literal["16:9", "9:16"] = "16:9"


class StoryboardSegment(BaseModel):
    model_config = {"allow_inf_nan": False}
    startSeconds: float
    endSeconds: float
    camera: str
    action: str
    motionVisual: str
    expression: str
    environment: str
    effects: str
    sound: str


class StoryboardGroup(BaseModel):
    # Set only for an alternate take made with a different director.
    takeSkill: SkillStamp | None = Field(default=None, exclude_if=lambda v: v is None)
    model_config = {"allow_inf_nan": False}
    index: int
    sceneIndex: int
    startSeconds: float
    endSeconds: float
    durationSeconds: float
    purpose: str
    hookType: str
    metadata: str
    sceneDescription: str
    firstFrameLock: str
    segments: list[StoryboardSegment]
    qualityBase: str
    visualStyle: str
    subjects: list[str]
    spatialRelations: str
    actionTimeline: str
    cameraLanguage: str
    emotionalTurn: str
    keyDialogue: str
    negativePrompt: str
    generationParams: str
    videoPrompt: str
    # Optional, ordered bindings supplied with a finished director script.
    authoredAssetIds: list[str] | None = None


class StoryboardPayload(BaseModel):
    editedPromptIndices: list[int] = Field(default_factory=list, exclude_if=lambda v: not v)
    directorSkill: dict[str, str | bool] | None = None
    manuallyEdited: bool = False
    segmentationVersion: Literal["legacy-fixed-v1", "semantic-v2"] = "legacy-fixed-v1"
    episodeNumber: int
    episodeTitle: str
    styleBible: str
    groups: list[StoryboardGroup]
    continuityNotes: list[str]


class StoryboardEdit(StoryboardPayload):
    expectedContentVersion: str | None = None
    expectedUpdatedAt: str | None = None


class StoryboardOut(StoryboardPayload):
    contentVersion: str
    projectId: str
    model: str
    targetModel: str
    aspectRatio: str
    fps: int
    totalSeconds: int
    screenplayUpdatedAt: str
    updatedAt: str


class AssetImageVersion(BaseModel):
    id: str
    url: str
    prompt: str
    model: str
    taskId: str
    aspectRatio: str
    resolution: str
    cost: float | None = None
    identityReferenceImageId: str = ""
    role: Literal["asset-card", "state"] = "asset-card"
    stateLabel: str = ""
    createdAt: str


class AssetIdentityMaster(BaseModel):
    id: str
    url: str
    sourceImageId: str
    createdAt: str


class AssetItem(BaseModel):
    id: str
    kind: Literal["character", "scene", "prop"]
    name: str
    status: Literal["draft", "confirmed"] = "draft"
    confirmationSource: Literal["manual", "automation"] = "manual"
    appearances: list[str] = Field(default_factory=list)
    sourceRefs: list[str] = Field(default_factory=list)
    description: str = ""
    visualAnchor: str = ""
    continuityNotes: str = ""
    referencePrompt: str = ""
    promptStandardSignature: str = ""
    referenceImages: list[AssetImageVersion] = Field(default_factory=list)
    primaryReferenceImageId: str | None = None
    identityMasters: list[AssetIdentityMaster] = Field(default_factory=list)
    identityMasterId: str | None = None
    plannedStates: list[dict[str, str]] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_primary_reference_image(self) -> "AssetItem":
        image_ids = {image.id for image in self.referenceImages}
        if self.primaryReferenceImageId and self.primaryReferenceImageId not in image_ids:
            raise ValueError("主参考图必须来自当前资产的历史版本")
        if self.referenceImages and not self.primaryReferenceImageId:
            self.primaryReferenceImageId = self.referenceImages[0].id
        identity_master_ids = {master.id for master in self.identityMasters}
        if self.identityMasterId and self.identityMasterId not in identity_master_ids:
            raise ValueError("身份母版必须来自当前角色的母版历史")
        if self.identityMasters and not self.identityMasterId:
            self.identityMasterId = self.identityMasters[0].id
        return self


class VideoAssetCardEdit(BaseModel):
    model_config = {"extra": "forbid"}
    expectedUpdatedAt: str = Field(min_length=1, max_length=80)
    expectedName: str
    expectedKind: Literal["character", "scene", "prop"]
    episodeNumber: int = Field(ge=1, strict=True)
    contentVersion: str = Field(pattern="^[0-9a-f]{64}$")
    status: Literal["draft", "confirmed"]
    description: str
    visualAnchor: str
    continuityNotes: str
    referencePrompt: str
    promptStandardSignature: str


class AssetIdentityMasterCreate(BaseModel):
    sourceImageId: str
    imageData: str = Field(min_length=32, max_length=14_000_000)


class AssetImageGenerateRequest(BaseModel):
    mode: Literal["asset-card", "state"] = "asset-card"
    stateLabel: str = Field(default="", max_length=80)
    statePrompt: str = Field(default="", max_length=4000)

    @field_validator("stateLabel", "statePrompt")
    @classmethod
    def strip_state_text(cls, value: str) -> str:
        return value.strip()


class AssetStandardSettings(BaseModel):
    visualStandard: Literal[
        "live-action",
        "guofeng-3d",
        "handpainted-3d2d",
        "western-dark-medieval",
        "victorian-gothic",
    ] = "live-action"
    costumeEra: Literal[
        "auto",
        "xia",
        "shang",
        "zhou",
        "qin",
        "han",
        "three-kingdoms",
        "jin",
        "northern-southern",
        "sui",
        "tang",
        "five-dynasties",
        "song",
        "yuan",
        "ming",
        "qing",
    ] = "auto"


class AssetCardDraft(BaseModel):
    id: str
    kind: Literal["character", "scene", "prop"]
    name: str
    description: str = Field(min_length=30, max_length=2000)
    visualAnchor: str = Field(min_length=80, max_length=4000)
    continuityNotes: str = Field(min_length=40, max_length=3000)

    @field_validator("id", "name", "description", "visualAnchor", "continuityNotes")
    @classmethod
    def strip_asset_card_text(cls, value: str) -> str:
        return value.strip()


class AssetCardBatchResult(BaseModel):
    assets: list[AssetCardDraft]


class AssetCardEnrichmentOut(BaseModel):
    items: list[AssetItem]


ASSET_PROMPT_TEMPLATE_VERSION = "asset-single-scene-prop-20261202"


def asset_standard_signature(settings: AssetStandardSettings) -> str:
    return (
        f"{settings.visualStandard}|{settings.costumeEra}|"
        f"{ASSET_PROMPT_TEMPLATE_VERSION}"
    )


from server.asset_auto_prompt import card_prompt, compile_auto_prompt


def checked_card(asset, standard, ratio, prompt):
    try:
        return card_prompt(asset, standard, is_collective_character(asset.kind, asset.name, asset.visualAnchor), ratio, prompt)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from None


def is_collective_character(kind: str, name: str, details: str = "") -> bool:
    if kind != "character":
        return False
    if re.match(r"^(?:[2-9２-９]|[1-9][0-9]+|[两二三四五六七八九十数几]+)(?:名|位|个)(?!月)", details.strip()):
        return True
    value = name.strip()
    if re.search(r"(?:们|众人|卫众|护卫们|婆子侍女)$", value) or re.match(r"(?:一众|一群|众多|众位|若干|多名|成群)", value):
        return True
    count = re.match(r"^([0-9０-９一二三四五六七八九十百千万两数几]+)(?:名|位|个|人)", value)
    if not count:
        return False
    number = count.group(1)
    return int(number) > 1 if number.isdecimal() else number != "一"


def asset_aspect_ratio(
    standard: str, kind: Literal["character", "scene", "prop"], name: str = "", details: str = ""
) -> str:
    if is_collective_character(kind, name, details):
        return "16:9"
    if kind == "prop":
        from server.asset_framing import prop_aspect_ratio
        return prop_aspect_ratio(name, details)
    return "16:9" if kind == "scene" else "9:16"


class AssetLibraryPayload(BaseModel):
    standard: AssetStandardSettings = Field(default_factory=AssetStandardSettings)
    items: list[AssetItem]


class AssetLibraryOut(AssetLibraryPayload):
    projectId: str
    screenplayUpdatedAt: str
    storyboardUpdatedAt: str | None
    updatedAt: str


class AssetBatchPlanCreate(BaseModel):
    assetIds: list[str] = Field(min_length=1, max_length=100)

    @field_validator("assetIds")
    @classmethod
    def validate_asset_ids(cls, values: list[str]) -> list[str]:
        if len(values) != len(set(values)):
            raise ValueError("批量生产清单不能包含重复资产")
        return values


class AssetBatchPlanItem(BaseModel):
    assetId: str
    assetKind: Literal["character", "scene", "prop"]
    name: str
    prompt: str
    aspectRatio: str
    existingVersionCount: int


class AssetBatchPlanPayload(BaseModel):
    items: list[AssetBatchPlanItem]
    estimatedUnitCost: float | None = None
    estimatedTotalCost: float | None = None
    costSampleCount: int = 0
    assetLibraryUpdatedAt: str
    confirmedAt: str


class AssetBatchPlanOut(AssetBatchPlanPayload):
    projectId: str
    current: bool
    updatedAt: str


class VideoPlanAssetImageOption(BaseModel):
    id: str
    url: str
    label: str
    identityReferenceImageId: str = ""
    identityMasterId: str = ""
    identityMasterUrl: str = ""


class VideoPlanAssetReference(BaseModel):
    requiresStateSelection: bool = False
    assetId: str
    kind: Literal["character", "scene", "prop"]
    name: str
    imageId: str
    imageUrl: str
    direct: bool
    identityMasterId: str = ""
    identityMasterUrl: str = ""
    availableImages: list[VideoPlanAssetImageOption]


class VideoAssetIssue(BaseModel):
    assetId: str
    name: str
    kind: Literal["character", "scene", "prop"]
    code: Literal["unconfirmed", "noImage", "missingFile", "missingMaster", "noState", "invalidState"]
    message: str

    @classmethod
    def for_asset(cls, asset: AssetItem | VideoPlanAssetReference, code, message):
        asset_id = asset.id if isinstance(asset, AssetItem) else asset.assetId
        return cls(assetId=asset_id, name=asset.name, kind=asset.kind, code=code, message=message)


class VideoProductionPlanItem(BaseModel):
    # Diagnostics belong to the preview only. Keep them out of job snapshots
    # and the hashes used to resume an existing video batch.
    sourceNotes: list[str] = Field(default_factory=list, exclude=True)
    assetIssues: list[VideoAssetIssue] = Field(default_factory=list, exclude=True)

    def block_reference(self, reference: VideoPlanAssetReference, code, message: str):
        self.assetIssues.append(VideoAssetIssue.for_asset(reference, code, message))
        self.blockingReasons.append(message)
        self.ready = False

    authored: bool = False
    skillDirected: bool = False
    manualPrompt: bool = Field(False, exclude_if=lambda v: not v)
    id: str
    episodeNumber: int
    episodeTitle: str
    groupIndex: int
    sceneIndex: int
    durationSeconds: int
    aspectRatio: Literal["16:9", "9:16"]
    # Local storyboards can precede provider configuration. Empty values must
    # yield a blocked preview, never a 500 or a billable production job.
    targetModel: Annotated[str, StringConstraints(strip_whitespace=True, max_length=160)]
    purpose: str
    prompt: str
    assetReferences: list[VideoPlanAssetReference]
    blockingReasons: list[str]
    ready: bool


class DirectorSelection(BaseModel):
    directorRevision: int | None = Field(None, ge=0)
    directorAudio: bool = False


class EpisodeFocus(BaseModel):
    projectId: str
    episodeNumber: int = Field(ge=1, strict=True)
    contentVersion: str = Field(pattern="^[0-9a-f]{64}$")


def validate_episode_focus(focus, project_id, rows, ids):
    if not focus:
        return
    row = next((r for r in rows if r["episode_number"] == focus.episodeNumber), None)
    if focus.projectId != project_id or not row or board_version(row) != focus.contentVersion:
        raise HTTPException(409, "本集分镜已变化，请返回分镜工作台核对新版本。")
    board = json.loads(row["payload"])
    if row["model"].startswith("local-screenplay-compiler") and not board.get("directorSkill"):
        raise HTTPException(409, "本集仍是旧草稿，请先选择导演 Skill 生成并采用。")
    allowed = {f"e{focus.episodeNumber}-g{g['index']}" for g in board["groups"]}
    if not ids or len(set(ids)) != len(ids) or not set(ids) <= allowed:
        raise HTTPException(409, "所选镜头超出单集范围，请返回分镜工作台重新打开。")


class VideoPlanConfirm(DirectorSelection):
    episodeFocus: EpisodeFocus | None = None
    expectedPlanUpdatedAt: str | None = None
    storyboardUpdatedAt: str | None = None
    assetLibraryUpdatedAt: str | None = None
    itemIds: list[str] = Field(min_length=1, max_length=5000)
    referenceImageIds: dict[str, dict[str, str]] = Field(default_factory=dict)

    @field_validator("itemIds")
    @classmethod
    def validate_item_ids(cls, values: list[str]) -> list[str]:
        if len(values) != len(set(values)):
            raise ValueError("视频生产清单不能包含重复镜头组")
        return values


class VideoContinuationRequest(BaseModel):
    sourceBatchId: str
    sourceFingerprint: str
    acceptSourceClips: Literal[True]


class VideoQueueRequest(DirectorSelection):
    episodeFocus: EpisodeFocus | None = Field(None, exclude_if=lambda v: v is None)
    expectedPlanUpdatedAt: str | None = None
    expectedScopeIds: list[str] | None = Field(default=None, min_length=1, max_length=5000)
    expectedSegments: list[list[str]] | None = Field(default=None, min_length=1, exclude_if=lambda value: value is None)
    requestId: UUID | None = None
    quoteVersion: str | None = Field(default=None, pattern="^[0-9a-f]{64}$")
    autoPrepare: Literal[True]
    replaceRejectedBatch: str | None = None
    testClipCount: Literal[0, 1, 2] = 0
    # Older receipt hashes were computed without an episode field.
    testEpisodeNumber: int | None = Field(None, ge=1, strict=True, exclude_if=lambda n: n is None)
    autoExport: bool = False
    continuation: VideoContinuationRequest | None = None
    storyboardUpdatedAt: str
    assetLibraryUpdatedAt: str
    # Omitted: the entire current batch. Explicit list is advanced selection.
    itemIds: list[str] | None = Field(default=None, min_length=1, max_length=5000)
    referenceImageIds: dict[str, dict[str, str]] = Field(default_factory=dict)


class VideoPlanSelectionPayload(DirectorSelection):
    selectedItemIds: list[str]
    referenceImageIds: dict[str, dict[str, str]] = Field(default_factory=dict)


class VideoPlanPreview(VideoPlanSelectionPayload):
    episodeFocus: EpisodeFocus | None = None
    storyboardUpdatedAt: str | None = None
    assetLibraryUpdatedAt: str | None = None


class VideoSegment(BaseModel):
    ids: list[str]
    seconds: int
    priceFen: int | None = None


class VideoProductionPlanOut(DirectorSelection):
    segments: list[VideoSegment] = Field(default_factory=list)
    sourceNotes: dict[str, list[str]] = Field(default_factory=dict)
    assetIssues: dict[str, list[VideoAssetIssue]] = Field(default_factory=dict)
    episodeVersions: dict[int, str] = Field(default_factory=dict)
    promptSources: dict[str, dict] = Field(default_factory=dict)
    legacyEpisodeNumbers: list[int] = Field(default_factory=list)
    unavailableImages: dict[str, dict[str, str]] = Field(default_factory=dict)
    h3BlockedStarts: list[str] = Field(default_factory=list)
    batchItemIds: list[str] = Field(default_factory=list)
    batchIssue: str = ""
    batchSubmitted: bool = False
    continuation: dict | None = None
    projectId: str
    items: list[VideoProductionPlanItem]
    selectedItemIds: list[str]
    referenceImageIds: dict[str, dict[str, str]]
    storyboardUpdatedAt: str
    assetLibraryUpdatedAt: str
    current: bool
    confirmedAt: str | None = None


class AssetTunnelStatusOut(BaseModel):
    provider: Literal["cloudflare-quick-tunnel", "asset-library"]
    installed: bool
    running: bool
    projectId: str | None
    publicUrl: str | None
    exposedAssetCount: int
    error: str
    warning: str


class TaskRetryCheck(BaseModel):
    expectedUpdatedAt: str = Field(min_length=1, max_length=80)


class TaskResumeCheck(BaseModel):
    expectedInterrupted: dict[str, str] = Field(min_length=1)


class ProjectTaskOut(BaseModel):
    recoveryBlock: Literal["", "unknown", "refund", "predecessor", "history"] = Field(
        default="", exclude_if=lambda value: not value
    )
    id: str
    projectId: str
    type: Literal["asset-image", "video"]
    status: Literal["queued", "running", "completed", "failed", "interrupted"]
    title: str
    assetId: str
    assetKind: Literal["character", "scene", "prop", "video"]
    providerTaskId: str
    model: str
    resultUrl: str
    cost: float | None = None
    batchId: str = ""
    error: str = ""
    holdReason: str = ""
    attemptCount: int = 1
    createdAt: str
    updatedAt: str


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def comfyui_workflow_placeholders(value: object) -> set[str]:
    placeholders: set[str] = set()
    if isinstance(value, str):
        placeholders.update(COMFYUI_PLACEHOLDER.findall(value))
    elif isinstance(value, dict):
        for item in value.values():
            placeholders.update(comfyui_workflow_placeholders(item))
    elif isinstance(value, list):
        for item in value:
            placeholders.update(comfyui_workflow_placeholders(item))
    return placeholders


def render_comfyui_workflow(value: object, replacements: dict[str, object]) -> object:
    if isinstance(value, str):
        exact = COMFYUI_PLACEHOLDER.fullmatch(value)
        if exact and exact.group(1) in replacements:
            return replacements[exact.group(1)]
        rendered = value
        for name, replacement in replacements.items():
            rendered = rendered.replace(f"{{{{{name}}}}}", str(replacement))
        return rendered
    if isinstance(value, dict):
        return {
            key: render_comfyui_workflow(item, replacements)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [render_comfyui_workflow(item, replacements) for item in value]
    return value


def comfyui_video_output(history_item: dict) -> dict[str, str] | None:
    outputs = history_item.get("outputs")
    if not isinstance(outputs, dict):
        return None
    for node_output in outputs.values():
        if not isinstance(node_output, dict):
            continue
        for collection in node_output.values():
            if not isinstance(collection, list):
                continue
            for item in collection:
                if not isinstance(item, dict):
                    continue
                filename = str(item.get("filename") or "")
                if Path(filename).suffix.lower() != ".mp4":
                    continue
                return {
                    "filename": filename,
                    "subfolder": str(item.get("subfolder") or ""),
                    "type": str(item.get("type") or "output"),
                }
    return None


def comfyui_history_error(status: object) -> str:
    if not isinstance(status, dict):
        return ""
    status_text = str(status.get("status_str") or "").lower()
    messages = status.get("messages")
    detail = ""
    if isinstance(messages, list):
        for message in messages:
            if (
                isinstance(message, list)
                and len(message) > 1
                and message[0] == "execution_error"
                and isinstance(message[1], dict)
            ):
                detail = str(message[1].get("exception_message") or "").splitlines()[0]
                break
    if status_text not in {"error", "failed"} and not detail:
        return ""
    if "out of memory" in detail.lower():
        return "H3 工作流执行失败：云端 GPU 显存不足"
    return f"H3 工作流执行失败：{detail[:240]}" if detail else "H3 工作流执行失败"


def apply_h3_continuity_override(content: str, enabled: bool) -> str:
    if not enabled:
        return content
    instruction = (
        "[Shot 1] [First-frame authority] Use the literal pixels of <Picture 1> as "
        "frame zero. Keep that same shot for 0.8-1.0 seconds while immediately continuing "
        "the motion visibly implied by those pixels. Never use a one-frame flash or cut "
        "away before 0.8 seconds, and do not hold, freeze, reset, repeat an action, restage "
        "a pose, change the camera axis, or jump the lighting. Any following textual claim "
        "about the opening image is "
        "non-authoritative when it conflicts with <Picture 1>."
    )
    return content.replace("[Shot 1]", instruction, 1)


def extract_h3_literal_locks(prompts: list[str]) -> list[str]:
    locks: list[str] = []
    for prompt in prompts:
        for lock in re.findall(
            r"(?m)^-\s*([^\n]*(?:禁止换装|禁止袍色变化)[^\n]*)$", prompt
        ):
            if lock not in locks:
                locks.append(lock)
    return locks


def enforce_h3_axis_continuity(content: str) -> str:
    content = re.sub(
        r"(?i)(?:cuts?|cutting|moving|rotating|shifting) across the 180-degree(?: axis)?(?: line)?",
        "remaining on the original side of the 180-degree axis and shifting",
        content,
    )
    content = re.sub(
        r"(?i)crossing the 180-degree(?: axis)?(?: line)?",
        "preserving the original side of the 180-degree axis",
        content,
    )
    return re.sub(
        r"(?i)across the 180-degree(?: axis)?(?: line)?",
        "while remaining on the original side of the 180-degree axis",
        content,
    )


def h3_authoritative_source(prompt: str) -> str:
    marker = "【模型执行主提示词】"
    if marker in prompt:
        return prompt.split(marker, 1)[1].strip()
    start = prompt.find("[出镜角色-物品-场景]")
    return prompt[start:].strip() if start >= 0 else prompt.strip()


def h3_exact_dialogue_contract(prompt: str) -> str:
    match = re.search(
        r"【关键对白】\s*(.*?)(?=\n\s*【|\Z)", prompt, flags=re.DOTALL
    )
    return match.group(1).strip() if match else ""


def h3_dialogue_contract_entries(contract: str) -> list[tuple[str,str]]:
    entries=[]
    for line in contract.splitlines():
        match=re.match(r'^\s*([^：:\n]{1,80})[：:]\s*(.*?)\s*$',line)
        if match and match[2].strip():
            entries.append((match[1].strip(),match[2].strip().strip('“”"')))
        elif line.strip() and entries:
            speaker,text=entries[-1];entries[-1]=(speaker,text+'\n'+line.strip().strip('“”"'))
    return entries


def h3_dialogue_contract_lines(contract: str) -> list[str]:
    return [text for _,text in h3_dialogue_contract_entries(contract)]


def h3_dialogue_contract_valid(content: str, required_lines: list[str]) -> bool:
    return exact_dialogue(content, required_lines)


def h3_shot_density_valid(content: str, seconds: int) -> bool:
    shot_numbers = [
        int(value) for value in re.findall(r"(?m)^\[Shot (\d+)\]", content)
    ]
    return bool(shot_numbers) and shot_numbers == list(
        range(1, len(shot_numbers) + 1)
    )


def h3_dialogue_chunks_valid(content: str) -> bool:
    return all(
        dialogue.strip()
        for dialogue in re.findall(r"<d>(.*?)</d>", content, flags=re.DOTALL)
    )


@contextmanager
def connect(database_path: Path) -> Iterator[sqlite3.Connection]:
    connection = sqlite3.connect(database_path)
    connection.row_factory = sqlite3.Row
    try:
        with connection:
            yield connection
    finally:
        connection.close()


def initialize_database(database_path: Path) -> None:
    database_path.parent.mkdir(parents=True, exist_ok=True)
    with connect(database_path) as connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS projects (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                description TEXT NOT NULL,
                stage TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS project_trash (
                project_id TEXT PRIMARY KEY REFERENCES projects(id) ON DELETE CASCADE,
                deleted_at TEXT NOT NULL
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS project_analyses (
                project_id TEXT PRIMARY KEY,
                engine TEXT NOT NULL,
                payload TEXT NOT NULL,
                source_updated_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS project_sources (
                project_id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                content TEXT NOT NULL,
                char_count INTEGER NOT NULL,
                chapter_count INTEGER NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
            )
            """
        )
        initialize_longform(connection)
        director.initialize(connection)
        initialize_asset_automation(connection)
        initialize_video_submissions(connection)
        happywan.initialize(connection)
        prepared_film.initialize(connection)
        canvas_models.initialize(connection)
        initialize_video_continuations(connection)
        initialize_storyboard_revisions(connection)
        initialize_local_exports(connection)
        production.initialize(connection)
        device_settings.ensure_tables(connection)
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS project_script_plans (
                project_id TEXT PRIMARY KEY,
                model TEXT NOT NULL,
                payload TEXT NOT NULL,
                source_updated_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS project_screenplays (
                project_id TEXT PRIMARY KEY,
                model TEXT NOT NULL,
                payload TEXT NOT NULL,
                source_updated_at TEXT NOT NULL,
                plan_updated_at TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'draft',
                approved_at TEXT,
                updated_at TEXT NOT NULL,
                FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS project_storyboards (
                project_id TEXT NOT NULL,
                episode_number INTEGER NOT NULL,
                model TEXT NOT NULL,
                target_model TEXT NOT NULL,
                aspect_ratio TEXT NOT NULL,
                fps INTEGER NOT NULL,
                total_seconds INTEGER NOT NULL,
                payload TEXT NOT NULL,
                screenplay_updated_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (project_id, episode_number),
                FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS project_assets (
                project_id TEXT PRIMARY KEY,
                payload TEXT NOT NULL,
                screenplay_updated_at TEXT NOT NULL,
                storyboard_updated_at TEXT,
                updated_at TEXT NOT NULL,
                FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS asset_batch_plans (
                project_id TEXT PRIMARY KEY,
                payload TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS asset_generation_jobs (
                id TEXT PRIMARY KEY,
                project_id TEXT NOT NULL,
                batch_id TEXT NOT NULL,
                asset_id TEXT NOT NULL,
                asset_kind TEXT NOT NULL,
                title TEXT NOT NULL,
                prompt TEXT NOT NULL,
                aspect_ratio TEXT NOT NULL,
                model TEXT NOT NULL,
                status TEXT NOT NULL,
                provider_task_id TEXT NOT NULL DEFAULT '',
                result_url TEXT NOT NULL DEFAULT '',
                cost REAL,
                error TEXT NOT NULL DEFAULT '',
                attempt_count INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS video_production_plans (
                project_id TEXT PRIMARY KEY,
                payload TEXT NOT NULL,
                storyboard_updated_at TEXT NOT NULL,
                asset_library_updated_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS video_generation_jobs (
                id TEXT PRIMARY KEY,
                project_id TEXT NOT NULL,
                batch_id TEXT NOT NULL,
                plan_item_id TEXT NOT NULL,
                title TEXT NOT NULL,
                prompt TEXT NOT NULL,
                seconds INTEGER NOT NULL,
                aspect_ratio TEXT NOT NULL,
                reference_assets TEXT NOT NULL,
                model TEXT NOT NULL,
                backend TEXT NOT NULL DEFAULT 'api',
                status TEXT NOT NULL,
                provider_task_id TEXT NOT NULL DEFAULT '',
                result_url TEXT NOT NULL DEFAULT '',
                cost REAL,
                error TEXT NOT NULL DEFAULT '',
                attempt_count INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
            )
            """
        )
        initialize_asset_recast(connection)
        screenplay_columns = {
            row["name"]
            for row in connection.execute("PRAGMA table_info(project_screenplays)").fetchall()
        }
        if "status" not in screenplay_columns:
            connection.execute(
                "ALTER TABLE project_screenplays ADD COLUMN status TEXT NOT NULL DEFAULT 'draft'"
            )
        if "approved_at" not in screenplay_columns:
            connection.execute(
                "ALTER TABLE project_screenplays ADD COLUMN approved_at TEXT"
            )
        video_job_columns = {
            row["name"]
            for row in connection.execute("PRAGMA table_info(video_generation_jobs)").fetchall()
        }
        if "backend" not in video_job_columns:
            connection.execute(
                "ALTER TABLE video_generation_jobs ADD COLUMN backend TEXT NOT NULL DEFAULT 'api'"
            )


def row_to_project(row: sqlite3.Row) -> ProjectOut:
    return ProjectOut(
        id=row["id"],
        name=row["name"],
        description=row["description"],
        stage=row["stage"],
        createdAt=row["created_at"],
        updatedAt=row["updated_at"],
    )


def row_to_source(row: sqlite3.Row) -> SourceOut:
    return SourceOut(
        projectId=row["project_id"],
        title=row["title"],
        content=row["content"],
        charCount=row["char_count"],
        chapterCount=recognized_chapter_count(row["content"]),
        updatedAt=row["updated_at"],
    )


def row_to_analysis(row: sqlite3.Row) -> StoryAnalysisOut:
    payload = json.loads(row["payload"])
    return StoryAnalysisOut(
        projectId=row["project_id"],
        engine=row["engine"],
        sourceUpdatedAt=row["source_updated_at"],
        updatedAt=row["updated_at"],
        **payload,
    )


def row_to_script_plan(row: sqlite3.Row) -> ScriptPlanOut:
    payload = json.loads(row["payload"])
    return ScriptPlanOut(
        projectId=row["project_id"],
        model=row["model"],
        sourceUpdatedAt=row["source_updated_at"],
        updatedAt=row["updated_at"],
        **payload,
    )


def row_to_screenplay(row: sqlite3.Row) -> ScreenplayOut:
    screenplay = ScreenplayPayload.model_validate(json.loads(row["payload"]))
    screenplay = apply_screenplay_quality_checks(normalize_screenplay_timing(screenplay))
    return ScreenplayOut(
        projectId=row["project_id"],
        model=row["model"],
        sourceUpdatedAt=row["source_updated_at"],
        planUpdatedAt=row["plan_updated_at"],
        updatedAt=row["updated_at"],
        status=row["status"],
        approvedAt=row["approved_at"],
        **screenplay.model_dump(),
    )


def row_to_storyboard(row: sqlite3.Row) -> StoryboardOut:
    payload = StoryboardPayload.model_validate(json.loads(row["payload"]))
    return StoryboardOut(
        contentVersion=board_version(row),
        projectId=row["project_id"],
        model=row["model"],
        targetModel=row["target_model"],
        aspectRatio=row["aspect_ratio"],
        fps=row["fps"],
        totalSeconds=row["total_seconds"],
        screenplayUpdatedAt=row["screenplay_updated_at"],
        updatedAt=row["updated_at"],
        **payload.model_dump(),
    )


def row_to_asset_library(row: sqlite3.Row) -> AssetLibraryOut:
    payload = AssetLibraryPayload.model_validate(json.loads(row["payload"]))
    return AssetLibraryOut(
        projectId=row["project_id"],
        screenplayUpdatedAt=row["screenplay_updated_at"],
        storyboardUpdatedAt=row["storyboard_updated_at"],
        updatedAt=row["updated_at"],
        **payload.model_dump(),
    )


def row_to_asset_batch_plan(
    row: sqlite3.Row, asset_library_updated_at: str
) -> AssetBatchPlanOut:
    payload = AssetBatchPlanPayload.model_validate(json.loads(row["payload"]))
    return AssetBatchPlanOut(
        projectId=row["project_id"],
        current=payload.assetLibraryUpdatedAt == asset_library_updated_at,
        updatedAt=row["updated_at"],
        **payload.model_dump(),
    )


def visible_subject_names(subjects: list[str], characters: set[str], other_assets: set[str]) -> set[str]:
    # Resolve complete asset names across kinds first. A role inside a named
    # prop or location does not imply a second person on camera.
    names = sorted((characters | other_assets) - {""}, key=len, reverse=True)
    if not names:
        return set()
    pattern = re.compile("|".join(map(re.escape, names)))
    wardrobe = re.compile(r"(?:劲装|制服|服饰|服装|服(?=[，、。；）)\s]|$))")
    visible = set()
    for subject in subjects:
        for match in pattern.finditer(subject):
            name = match.group()
            if name not in characters:
                continue
            # In a named subject's description, e.g. 冷霜（玄色暗影卫劲装）.
            # Keep independent subjects and explicit people outside the description.
            if (wardrobe.match(subject, match.end())
                    and re.search(r"[（(：:]", subject[:match.start()])):
                continue
            visible.add(name)
    return visible


def build_video_plan_items(
    storyboard_rows: list[sqlite3.Row], asset_row: sqlite3.Row, default_target_model: str = ""
) -> tuple[list[VideoProductionPlanItem], str, str]:
    library = AssetLibraryPayload.model_validate(json.loads(asset_row["payload"]))
    storyboard_updated_at = max(row["updated_at"] for row in storyboard_rows)
    asset_library_updated_at = asset_row["updated_at"]
    library_matches_storyboard = (
        asset_row["storyboard_updated_at"] == storyboard_updated_at
    )
    items: list[VideoProductionPlanItem] = []
    for row in storyboard_rows:
        storyboard = row_to_storyboard(row)
        target_model = storyboard.targetModel.strip() or default_target_model.strip()
        for group in storyboard.groups:
            search_text = "\n".join(
                [
                    *group.subjects,
                    group.sceneDescription,
                    group.videoPrompt,
                    group.metadata,
                    group.keyDialogue,
                ]
            )
            # A quoted name in dialogue/action is not an on-screen asset.
            # Longest-name matching keeps state names distinct from a shorter
            # base name, rather than binding both versions of one character.
            visible_characters = visible_subject_names(
                group.subjects, {a.name for a in library.items if a.kind == "character"},
                {a.name for a in library.items if a.kind != "character"})
            appearance = (
                f"第 {storyboard.episodeNumber} 集 · 第 {group.sceneIndex} 场"
            )
            references: list[VideoPlanAssetReference] = []
            asset_issues: list[VideoAssetIssue] = []
            blocking_reasons: list[str] = []
            for finding in visible_body_findings({'beats':[dict(kind='action',text=segment.action) for segment in group.segments]}):
                body=finding['name']
                if body not in {asset.name for asset in library.items if asset.kind=='character'}:
                    blocking_reasons.append(f'可见人物“{body}”缺少独立角色资产，不能由模型自行补人')
                elif body not in visible_characters:
                    blocking_reasons.append(f'分镜出镜名单未绑定“{body}”，请核对已采用分镜中的出镜角色')

            for subject in group.subjects:
                if subject.strip() not in ('无','场景环境','无人物') and not mentioned_storyboard_characters(subject,[asset.name for asset in library.items]):
                    blocking_reasons.append(f'出镜主体“{subject}”未建立对应资产，请先核对主体清单')
            if not target_model:
                blocking_reasons.append("尚未设置视频模型或工作流，请联系管理员配置视频服务。无需重做分镜。")
            bindings = group.authoredAssetIds
            if bindings is not None:
                local_assets = {a.id: a for a in library.items}
                if (not bindings or len(set(bindings)) != len(bindings)
                        or any(a not in local_assets for a in bindings)):
                    blocking_reasons.append("导演稿参考资产已变化，请重新核对本项目绑定")
                ordered_assets = [local_assets[a] for a in bindings if a in local_assets]
            else:
                ordered_assets = library.items
            for asset in ordered_assets:
                direct = bindings is not None or (asset.name in visible_characters if asset.kind == "character" else
                          bool(asset.name.strip() and asset.name in search_text))
                contextual = (
                    asset.kind == "scene" and appearance in asset.appearances
                )
                if not direct and not contextual:
                    continue
                primary = next(
                    (
                        image
                        for image in asset.referenceImages
                        if image.id == asset.primaryReferenceImageId
                    ),
                    asset.referenceImages[0] if asset.referenceImages else None,
                )
                # A prop is optional only when inferred. An authored slot
                # already requires this exact asset for a complete binding.
                requires_reference = bindings is not None or asset.kind != "prop"
                if direct and requires_reference and (asset.status != "confirmed" or primary is None):
                    if asset.status != "confirmed":
                        code, message = "unconfirmed", f"{asset.name} 尚未确认"
                    else:
                        code, message = "noImage", f"{asset.name} 缺少主参考图"
                    blocking_reasons.append(message)
                    asset_issues.append(VideoAssetIssue.for_asset(asset, code, message))
                if primary is not None and asset.status == "confirmed":
                    identity_masters_by_id = {
                        master.id: master for master in asset.identityMasters
                    }
                    active_identity_master = identity_masters_by_id.get(
                        asset.identityMasterId or ""
                    )
                    available_images: list[VideoPlanAssetImageOption] = []
                    for index, image in enumerate(asset.referenceImages):
                        identity_master = identity_masters_by_id.get(
                            image.identityReferenceImageId
                        ) or active_identity_master
                        available_images.append(
                            VideoPlanAssetImageOption(
                                id=image.id,
                                url=image.url,
                                label=(
                                    f"V{index + 1} · {image.stateLabel}"
                                    if image.role == "state" and image.stateLabel
                                    else f"V{index + 1} · 资产卡"
                                ),
                                identityReferenceImageId=(
                                    image.identityReferenceImageId
                                ),
                                identityMasterId=(
                                    identity_master.id if identity_master else ""
                                ),
                                identityMasterUrl=(
                                    identity_master.url if identity_master else ""
                                ),
                            )
                        )
                    primary_option = next(
                        image for image in available_images if image.id == primary.id
                    )
                    references.append(
                        VideoPlanAssetReference(
                            assetId=asset.id,
                            kind=asset.kind,
                            name=asset.name,
                            imageId=primary.id,
                            imageUrl=primary.url,
                            direct=direct,
                            identityMasterId=primary_option.identityMasterId,
                            identityMasterUrl=primary_option.identityMasterUrl,
                            availableImages=available_images,
                        )
                    )
            if bindings is not None and [ref.assetId for ref in references] != bindings:
                blocking_reasons.append("导演稿参考图不完整，请核对图片版本")
            if not group.videoPrompt.strip():
                blocking_reasons.append("视频提示词为空")
            if not references:
                blocking_reasons.append("没有可用的已确认资产主参考图")
            if not library_matches_storyboard:
                blocking_reasons.append("分镜已更新，请重新整理资产库")
            blocking_reasons = unique_strings(blocking_reasons)
            items.append(
                VideoProductionPlanItem(
                    id=f"e{storyboard.episodeNumber}-g{group.index}",
                    episodeNumber=storyboard.episodeNumber,
                    episodeTitle=storyboard.episodeTitle,
                    groupIndex=group.index,
                    sceneIndex=group.sceneIndex,
                    durationSeconds=group.durationSeconds,
                    aspectRatio=storyboard.aspectRatio,
                    targetModel=target_model,
                    purpose=group.purpose,
                    prompt=group.videoPrompt if bindings is not None else compile_storyboard_group_prompt(group),
                    skillDirected=bool(storyboard.directorSkill),
                    manualPrompt=storyboard.manuallyEdited and group.index in storyboard.editedPromptIndices,
                    authored=bindings is not None,
                    assetReferences=references,
                    blockingReasons=blocking_reasons,
                    assetIssues=asset_issues,
                    ready=not blocking_reasons,
                )
            )
    return items, storyboard_updated_at, asset_library_updated_at


def apply_video_reference_image_ids(
    items: list[VideoProductionPlanItem],
    reference_image_ids: dict[str, dict[str, str]],
) -> None:
    for item in items:
        item_selections = reference_image_ids.get(item.id, {})
        for reference in item.assetReferences:
            image_id = item_selections.get(reference.assetId)
            if not image_id:
                continue
            option = next(
                (image for image in reference.availableImages if image.id == image_id),
                None,
            )
            if option is not None:
                reference.requiresStateSelection = False
                reference.imageId = option.id
                reference.imageUrl = option.url
                reference.identityMasterId = option.identityMasterId
                reference.identityMasterUrl = option.identityMasterUrl


def asset_library_tasks(row: sqlite3.Row) -> list[ProjectTaskOut]:
    library = AssetLibraryPayload.model_validate(json.loads(row["payload"]))
    tasks = [
        ProjectTaskOut(
            id=image.id,
            projectId=row["project_id"],
            type="asset-image",
            status="completed",
            title=f"{item.name}参考图 V{index + 1}",
            assetId=item.id,
            assetKind=item.kind,
            providerTaskId=image.taskId,
            model=image.model,
            resultUrl=image.url,
            cost=image.cost,
            createdAt=image.createdAt,
            updatedAt=image.createdAt,
        )
        for item in library.items
        for index, image in enumerate(item.referenceImages)
    ]
    return sorted(tasks, key=lambda task: task.createdAt, reverse=True)


def row_to_generation_task(row: sqlite3.Row) -> ProjectTaskOut:
    return ProjectTaskOut(
        id=row["id"],
        projectId=row["project_id"],
        type="asset-image",
        status=row["status"],
        title=row["title"],
        assetId=row["asset_id"],
        assetKind=row["asset_kind"],
        providerTaskId=row["provider_task_id"],
        model=row["model"],
        resultUrl=row["result_url"],
        cost=row["cost"],
        batchId=row["batch_id"],
        error=row["error"],
        attemptCount=row["attempt_count"],
        createdAt=row["created_at"],
        updatedAt=row["updated_at"],
    )


def row_to_video_generation_task(row: sqlite3.Row) -> ProjectTaskOut:
    return ProjectTaskOut(
        id=row["id"],
        projectId=row["project_id"],
        type="video",
        status=row["status"],
        title=row["title"],
        assetId=row["plan_item_id"],
        assetKind="video",
        providerTaskId=row["provider_task_id"],
        model=row["model"],
        resultUrl=row["result_url"],
        cost=row["cost"],
        batchId=row["batch_id"],
        error=row["error"],
        attemptCount=row["attempt_count"],
        createdAt=row["created_at"],
        updatedAt=row["updated_at"],
    )


def unique_strings(values: list[str]) -> list[str]:
    return list(dict.fromkeys(value.strip() for value in values if value.strip()))


def compile_storyboard_group_prompt(group: StoryboardGroup) -> str:
    beats = []
    for index, segment in enumerate(group.segments, start=1):
        beats.append(
            "\n".join(
                [
                    f"镜头节拍 {index}",
                    f"镜头：{segment.camera}",
                    f"动作：{segment.action}",
                    f"运动视觉：{segment.motionVisual}",
                    f"表演：{segment.expression}",
                    f"环境：{segment.environment}",
                    f"特效：{segment.effects}",
                    f"声音：{segment.sound}",
                ]
            )
        )
    subjects = "、".join(group.subjects)
    beat_text = "\n\n".join(beats)
    entries = [
            f"【首帧锁定】{group.firstFrameLock}",
            f"【场景与空间】{group.sceneDescription}；{group.spatialRelations}",
            f"【人物与物品视觉锚点】{subjects}",
            f"【动作与表演节拍】\n{beat_text}",
            f"【情绪转折】{group.emotionalTurn}",
            f"【动作时间逻辑】{group.actionTimeline}",
            f"【摄影语言】{group.cameraLanguage}",
            f"【关键对白】{group.keyDialogue or '无'}",
            f"【画面标准】{group.qualityBase}；{group.visualStyle}；{group.generationParams}",
            f"【禁止项】{group.negativePrompt}",
        ]
    base="\n\n".join(entries)
    def canonical(value):
        value=re.sub(r'【模型执行主提示词】\s*(?=【禁止项】|$)','',value)
        return re.sub(r'\s+','',value)
    if group.videoPrompt.strip() and canonical(group.videoPrompt)!=canonical(base):
        entries.insert(-1,f"【模型执行主提示词】{group.videoPrompt}")
    return "\n\n".join(entries)


def api_references(items):
    references_by_id: dict[str, dict[str, object]] = {}
    for item in items:
        for reference in item.assetReferences:
            if reference.identityMasterId:
                identity_logical_id = (
                    f"identity:{reference.assetId}:"
                    f"{reference.identityMasterId}"
                )
                identity_reference = references_by_id.setdefault(
                    identity_logical_id,
                    {
                        "logicalId": identity_logical_id,
                        "assetId": reference.assetId,
                        "assetKind": reference.kind,
                        "imageId": reference.identityMasterId,
                        "name": reference.name,
                        "role": "identity",
                        "itemIds": [],
                    },
                )
                identity_item_ids = identity_reference["itemIds"]
                if (
                    isinstance(identity_item_ids, list)
                    and item.id not in identity_item_ids
                ):
                    identity_item_ids.append(item.id)
            logical_id = f"{reference.assetId}:{reference.imageId}"
            saved_reference = references_by_id.setdefault(
                logical_id,
                {
                    "logicalId": logical_id,
                    "assetId": reference.assetId,
                    "assetKind": reference.kind,
                    "imageId": reference.imageId,
                    "name": reference.name,
                    "role": "state",
                    "itemIds": [],
                },
            )
            item_ids = saved_reference["itemIds"]
            if isinstance(item_ids, list) and item.id not in item_ids:
                item_ids.append(item.id)
    references = list(references_by_id.values())
    return references


def compile_api_clip(items, groups, profile, voices):
    """Use the same order and text in the preview, quote and queue."""
    seconds = max(profile.minSeconds, sum(item.durationSeconds for item in items))
    refs = api_references(items)
    prompt = happywan.compile_prompt(items, groups, refs, profile)
    prompt = director.bind_audio(items, refs, prompt, voices)
    # The editor already holds the file list. Link by position within the
    # first matching group, never by display name or a provider URL.
    images = {}
    for item in items:
        for index, asset in enumerate(item.assetReferences):
            for n, image in enumerate(asset.availableImages):
                if image.id == asset.imageId:
                    images[item.id, asset.assetId] = (index, n, image.label)
                    break
    slots, picture, audio = [], 0, 0
    for ref in refs:
        metadata = {}
        if ref["role"] == "director":
            audio += 1
            slot, label = f"@音频{audio}", "配音参考"
        else:
            picture += 1
            slot = f"@图片{picture}"
            key = (ref["itemIds"][0], ref["assetId"])
            if key not in images:
                raise HTTPException(409, "素材版本已失效，请重新核对。")
            index, n, label = images[key]
            master = ref["role"] == "identity"
            if master:
                label = "身份母版"
            metadata["image"] = dict(reference=index, option=n, master=master)
        # Keep storage URLs, voice keys and provider handles out of the report.
        slots.append(dict(slot=slot, name=ref["name"], label=label, ids=ref["itemIds"], **metadata))
    return dict(ids=[i.id for i in items], seconds=seconds, priceFen=profile.price(seconds),
                prompt=prompt, slots=slots), refs


def pack_video_plan_items(
    items: list[VideoProductionPlanItem],
    request_seconds: int = VIDEO_REQUEST_SECONDS,
) -> list[list[VideoProductionPlanItem]]:
    ordered = sorted(items, key=lambda item: (item.episodeNumber, item.groupIndex))
    batches: list[list[VideoProductionPlanItem]] = []
    for item in ordered:
        current = batches[-1] if batches else []
        previous = current[-1] if current else None
        current_seconds = sum(part.durationSeconds for part in current)
        can_append = bool(
            previous
            and item.episodeNumber == previous.episodeNumber
            and item.groupIndex == previous.groupIndex + 1
            and item.aspectRatio == previous.aspectRatio
            and item.targetModel == previous.targetModel
            and current_seconds + item.durationSeconds <= request_seconds
        )
        if can_append:
            current.append(item)
        else:
            batches.append([item])
    return batches


def split_video_segments(items, comfy, profile):
    """The full picker and the actual queue use the same service-specific cuts."""
    if comfy:
        return [[i] for i in sorted(items, key=lambda i: (i.episodeNumber, i.groupIndex))]
    return happywan.pack(items, profile) if profile else pack_video_plan_items(items)


def describe_video_segments(items, comfy, profile):
    # Compute without reading image data or compiling prompts. A missing image
    # in a different segment must not prevent choosing a ready segment.
    result = []
    for part in split_video_segments(items, comfy, profile):
        seconds = part[0].durationSeconds if comfy else VIDEO_REQUEST_SECONDS
        if profile:
            seconds = max(profile.minSeconds, sum(i.durationSeconds for i in part))
        result.append(VideoSegment(ids=[item.id for item in part], seconds=seconds,
                                   priceFen=profile.price(seconds) if profile else None))
    return result


def h3_batch_sequence_error(items: list[VideoProductionPlanItem], all_items: list[VideoProductionPlanItem] | None = None) -> str:
    ordered = sorted(items, key=lambda item: (item.episodeNumber, item.groupIndex))
    if len(ordered) < 2:
        return ""
    if all_items is not None:
        positions = {item.id:index for index,item in enumerate(sorted(all_items, key=lambda item:(item.episodeNumber,item.groupIndex)))}
        if any(positions[current.id] != positions[previous.id] + 1 for previous,current in zip(ordered,ordered[1:])):
            return "H3 连续批量生产必须选择连续镜头组，不能跳过上一集的末尾镜头"
    if any(
        not ((current.episodeNumber == previous.episodeNumber and current.groupIndex == previous.groupIndex + 1)
             or (current.episodeNumber == previous.episodeNumber + 1 and current.groupIndex == 1))
        for previous, current in zip(ordered, ordered[1:])
    ):
        return "H3 连续批量生产必须选择连续镜头组；跨集时从下一集第 1 组开始"
    return ""


def h3_previous_ids(items):
    ends = {}
    for item in items:
        last = ends.get(item.episodeNumber)
        if last is None or last.groupIndex < item.groupIndex:
            ends[item.episodeNumber] = item
    previous = {}
    for item in items:
        if item.groupIndex > 1:
            previous[item.id] = f"e{item.episodeNumber}-g{item.groupIndex - 1}"
        elif item.episodeNumber > 1:
            end = ends.get(item.episodeNumber - 1)
            previous[item.id] = end.id if end else ""
    return previous


def h3_blocked_starts(db, pid, previous):
    # A missing predecessor blocks starting here, not selecting this group
    # as part of a continuous sequence or saving a future production plan.
    complete = {r[0] for r in db.execute(
        "SELECT DISTINCT plan_item_id FROM video_generation_jobs WHERE project_id=? AND status='completed'", (pid,))}
    return [item_id for item_id, prior in previous.items() if not prior or prior not in complete]


def h3_plan_items_share_scene(
    previous: VideoProductionPlanItem | None,
    current: VideoProductionPlanItem,
) -> bool:
    if previous is None or previous.episodeNumber != current.episodeNumber:
        return False
    previous_scene_ids = {
        reference.assetId
        for reference in previous.assetReferences
        if reference.kind == "scene"
    }
    current_scene_ids = {
        reference.assetId
        for reference in current.assetReferences
        if reference.kind == "scene"
    }
    return bool(previous_scene_ids & current_scene_ids)


def build_video_batch_prompt(
    items: list[VideoProductionPlanItem],
    request_seconds: int = VIDEO_REQUEST_SECONDS,
    model_name: str = "",
) -> str:
    cursor = 0
    sections = [
        f"【任务参数】{model_name.strip() or '当前视频模型'}，{request_seconds}秒，写实电影质感。",
        "【全局连续性硬锁】严格按以下时间轴执行；各段人物身份、五官、年龄、体态、服装、发型、伤势、道具、场景结构、主光方向、站位与运动方向连续，不得重复前段剧情，不得越轴。动作遵守重力、惯性、接触与受力反馈。",
    ]
    for item in items:
        end = cursor + item.durationSeconds
        sections.append(
            f"【{cursor:02d}-{end:02d}秒｜第{item.episodeNumber}集·镜头组{item.groupIndex}】\n"
            f"叙事目的：{item.purpose}\n{item.prompt}"
        )
        cursor = end
    if cursor < request_seconds:
        sections.append(
            f"【{cursor:02d}-{request_seconds:02d}秒｜自然收束】\n"
            "延续最后一个镜头的动作和情绪，让表演、环境声与镜头运动自然收束；不新增人物、事件或台词。"
        )
    sections.append(
        f"【终帧连续性】{request_seconds}秒终帧保持最后一段人物位置、朝向、姿态、表情、服装、伤势、手中物、场景结构和光线，形成可供下一条视频直接顺接的稳定构图。"
    )
    return "\n\n".join(sections)


def fit_h3_references(references: list[dict[str,object]], required_count: int, priority_text: str = "") -> list[dict[str,object]]:
    return complete_reference_selection(references,required_count,priority_text)


def extract_video_terminal_frame(video_path: Path, output_path: Path) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = output_path.with_name(f".{output_path.stem}.{uuid4()}.tmp.png")
    try:
        completed = subprocess.run(
            [
                imageio_ffmpeg.get_ffmpeg_exe(),
                "-hide_banner",
                "-loglevel",
                "error",
                "-sseof",
                "-0.25",
                "-i",
                str(video_path),
                "-map",
                "0:v:0",
                "-vf",
                "reverse",
                "-frames:v",
                "1",
                "-y",
                str(temporary_path),
            ],
            capture_output=True,
            check=False,
            timeout=120,
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise RuntimeError("无法读取上一条视频的稳定终帧") from error
    if completed.returncode != 0 or not temporary_path.is_file():
        detail = completed.stderr.decode("utf-8", errors="ignore").strip()
        raise RuntimeError(f"无法提取视频终帧：{detail or 'ffmpeg 未生成图片'}")
    temporary_path.replace(output_path)


def validate_asset_library(payload: AssetLibraryPayload) -> None:
    if not payload.items:
        raise ValueError("资产库不能为空")
    ids = [item.id for item in payload.items]
    if len(ids) != len(set(ids)):
        raise ValueError("资产编号存在重复")
    for item in payload.items:
        if not item.id.strip() or not item.name.strip():
            raise ValueError("资产名称和编号不能为空")
        try:
            UUID(item.id)
        except ValueError as error:
            raise ValueError("资产编号格式无效") from error
        if item.status == "confirmed":
            required_values = (
                (item.referencePrompt,)
                if is_collective_character(item.kind, item.name, item.visualAnchor)
                else (
                    item.description,
                    item.visualAnchor,
                    item.continuityNotes,
                    item.referencePrompt,
                )
            )
            if any(not value.strip() for value in required_values):
                raise ValueError(
                    f"{item.name} 尚未补全说明、视觉锚点、连续性或生图提示词"
                )


def build_asset_library(
    project_id: str,
    screenplay: ScreenplayPayload,
    plan: ScriptPlanPayload | None,
    storyboard_rows: list[sqlite3.Row],
    previous: AssetLibraryPayload | None,
) -> AssetLibraryPayload:
    previous_by_key = {
        (item.kind, item.name): item for item in previous.items
    } if previous else {}
    plan_characters = {item.name: item for item in plan.characters} if plan else {}
    character_data: dict[str, dict[str, list[str]]] = {}
    scene_data: dict[str, dict[str, list[str]]] = {}
    prop_data: dict[str, dict[str, list[str]]] = {}
    scene_descriptions: dict[str, list[str]] = {}

    for episode in screenplay.episodes:
        for scene in episode.scenes:
            appearance = f"第 {episode.episodeNumber} 集 · 第 {scene.index} 场"
            for name in visible_scene_characters(scene.model_dump()):
                data = character_data.setdefault(name, {"appearances": [], "sourceRefs": []})
                data["appearances"].append(appearance)
                data["sourceRefs"].extend(scene.sourceRefs)
            scene_entry = scene_data.setdefault(
                scene.heading, {"appearances": [], "sourceRefs": []}
            )
            scene_entry["appearances"].append(appearance)
            scene_entry["sourceRefs"].extend(scene.sourceRefs)
            scene_descriptions.setdefault(scene.heading, []).append(
                f"{scene.objective}；阻力：{scene.obstacle}"
            )
            for name in scene.props:
                data = prop_data.setdefault(name, {"appearances": [], "sourceRefs": []})
                data["appearances"].append(appearance)
                data["sourceRefs"].extend(scene.sourceRefs)

    character_anchors = {name: [] for name in character_data}
    scene_anchors = {name: [] for name in scene_data}
    prop_anchors = {name: [] for name in prop_data}
    for row in storyboard_rows:
        storyboard = StoryboardPayload.model_validate(json.loads(row["payload"]))
        episode = screenplay.episodes[storyboard.episodeNumber - 1]
        heading_by_index = {scene.index: scene.heading for scene in episode.scenes}
        for group in storyboard.groups:
            for subject in group.subjects:
                for name in character_anchors:
                    if name in subject:
                        character_anchors[name].append(subject)
                for name in prop_anchors:
                    if name in subject:
                        prop_anchors[name].append(subject)
            heading = heading_by_index.get(group.sceneIndex)
            if heading in scene_anchors:
                scene_anchors[heading].append(group.sceneDescription)

    items: list[AssetItem] = []

    def append_item(
        kind: Literal["character", "scene", "prop"],
        name: str,
        appearances: list[str],
        source_refs: list[str],
        description: str,
        anchors: list[str],
        continuity: str,
        prompt_prefix: str,
    ) -> None:
        previous_item = previous_by_key.get((kind, name))
        if previous_item:
            items.append(
                previous_item.model_copy(
                    update={
                        "appearances": unique_strings([*previous_item.appearances, *appearances]),
                        "sourceRefs": unique_strings([*previous_item.sourceRefs, *source_refs]),
                    }
                )
            )
            return
        visual_anchor = "；".join(unique_strings(anchors))
        reference_prompt = "，".join(
            part for part in (prompt_prefix, description, visual_anchor, "中性背景，细节清晰，便于跨镜头保持一致")
            if part
        )
        items.append(
            AssetItem(
                id=str(uuid5(NAMESPACE_URL, f"mingyan:{project_id}:{kind}:{name}")),
                kind=kind,
                name=name,
                appearances=unique_strings(appearances),
                sourceRefs=unique_strings(source_refs),
                description=description,
                visualAnchor=visual_anchor,
                continuityNotes=continuity,
                referencePrompt=reference_prompt,
            )
        )

    for name, data in character_data.items():
        plan_character = plan_characters.get(name)
        description = (
            f"身份：{plan_character.identity}；目标：{plan_character.goal}；人物弧光：{plan_character.arc}"
            if plan_character else ""
        )
        append_item(
            "character",
            name,
            data["appearances"],
            data["sourceRefs"],
            description,
            character_anchors[name],
            f"所有镜头保持{name}的面部、发型、服装层级、体态与伤势状态连续。",
            f"{name}角色定妆照",
        )
    for name, data in scene_data.items():
        append_item(
            "scene",
            name,
            data["appearances"],
            data["sourceRefs"],
            "；".join(unique_strings(scene_descriptions[name])),
            scene_anchors[name],
            f"保持{name}的入口、主要陈设、人物动线、光向与空间轴线一致。",
            f"{name}场景设定图",
        )
    for name, data in prop_data.items():
        append_item(
            "prop",
            name,
            data["appearances"],
            data["sourceRefs"],
            f"剧本关键物品：{name}",
            prop_anchors[name],
            f"保持{name}的形制、材质、尺寸比例、磨损与持有关系一致。",
            f"{name}道具设定图",
        )
    if previous:
        retained_ids = {item.id for item in items}
        items.extend(item for item in previous.items if item.id not in retained_ids)
    return AssetLibraryPayload(
        standard=previous.standard if previous else AssetStandardSettings(),
        items=items,
    )


def storyboard_group_blueprints(episode: ScreenplayEpisode, semantic: bool = False) -> list[dict]:
    if semantic:return semantic_blueprints(episode.model_dump())
    blueprints: list[dict] = []
    episode_cursor = 0
    for scene in episode.scenes:
        beat_ranges: list[tuple[int, int, ScreenplayBeat]] = []
        beat_cursor = 0
        for beat in scene.beats:
            beat_ranges.append((beat_cursor, beat_cursor + beat.estimatedSeconds, beat))
            beat_cursor += beat.estimatedSeconds

        scene_cursor = 0
        while scene_cursor < scene.estimatedSeconds:
            duration = min(15, scene.estimatedSeconds - scene_cursor)
            chunk_end = scene_cursor + duration
            source_beats = [
                {
                    "kind": beat.kind,
                    "speaker": beat.speaker,
                    "text": beat.text,
                    "sourceRef": beat.sourceRef,
                }
                for beat_start, beat_end, beat in beat_ranges
                if beat_start < chunk_end and beat_end > scene_cursor
            ]
            start = episode_cursor + scene_cursor
            blueprints.append(
                {
                    "index": len(blueprints) + 1,
                    "sceneIndex": scene.index,
                    "startSeconds": start,
                    "endSeconds": start + duration,
                    "durationSeconds": duration,
                    "sceneHeading": scene.heading,
                    "characters": scene.characters,
                    "props": scene.props,
                    "sourceBeats": source_beats,
                }
            )
            scene_cursor = chunk_end
        episode_cursor += scene.estimatedSeconds
    return blueprints


def mentioned_storyboard_characters(text: str, known_characters: list[str]) -> set[str]:
    if not known_characters:
        return set()
    character_pattern = "|".join(
        re.escape(name)
        for name in sorted(known_characters, key=len, reverse=True)
    )
    return set(re.findall(character_pattern, text))


def unexpected_storyboard_characters(
    text: str, known_characters: list[str], allowed_characters: list[str]
) -> list[str]:
    return sorted(mentioned_storyboard_characters(text, known_characters) - set(allowed_characters))


def validate_storyboard_structure(
    storyboard: StoryboardPayload,
    episode: ScreenplayEpisode,
    blueprints: list[dict],
    *, partial: bool = False,
) -> None:
    if storyboard.episodeNumber != episode.episodeNumber:
        raise ValueError("分镜集数与已确认剧本不一致")
    if len(storyboard.groups) != len(blueprints):
        raise ValueError("分镜组数量与权威时间轴不一致")
    if not storyboard.styleBible.strip() or not storyboard.continuityNotes:
        raise ValueError("分镜缺少统一视觉规范或连续性约束")

    required_group_fields = (
        "purpose",
        "hookType",
        "metadata",
        "sceneDescription",
        "firstFrameLock",
        "qualityBase",
        "visualStyle",
        "spatialRelations",
        "actionTimeline",
        "cameraLanguage",
        "emotionalTurn",
        "negativePrompt",
        "generationParams",
        "videoPrompt",
    )
    required_segment_fields = (
        "camera",
        "action",
        "motionVisual",
        "expression",
        "environment",
        "effects",
        "sound",
    )
    known_characters = unique_strings(
        [name for scene in episode.scenes for name in scene.characters]
    )
    for group, blueprint in zip(storyboard.groups, blueprints, strict=True):
        for key in ("index", "sceneIndex", "startSeconds", "endSeconds", "durationSeconds"):
            if abs(float(getattr(group, key)) - float(blueprint[key])) > 0.01:
                raise ValueError(f"第 {group.index} 组时间轴或场次被模型改动")
        if group.durationSeconds <= 0 or group.durationSeconds > 15:
            raise ValueError(f"第 {group.index} 组时长必须在 0 到 15 秒之间")
        if not group.subjects or any(
            not getattr(group, field).strip() for field in required_group_fields
        ):
            raise ValueError(f"第 {group.index} 组缺少完整的镜头、空间或提示词描述")
        if not group.segments:
            raise ValueError(f"第 {group.index} 组没有时间段")

        group_text = "\n".join(
            [
                group.metadata,
                group.sceneDescription,
                group.firstFrameLock,
                *group.subjects,
                group.spatialRelations,
                group.actionTimeline,
                group.cameraLanguage,
                group.emotionalTurn,
                group.keyDialogue,
                group.videoPrompt,
                *(
                    value
                    for segment in group.segments
                    for value in (
                        segment.action,
                        segment.camera,
                        segment.expression,
                        segment.environment,
                        segment.sound,
                    )
                ),
            ]
        )
        if 'sourceUnits' in blueprint:
            for finding in visible_body_findings({'beats':blueprint['sourceBeats']}):
                if finding['name'] not in mentioned_storyboard_characters('、'.join(group.subjects),[finding['name']]):
                    raise ValueError(f"第 {group.index} 组漏掉已在动作中出现的无台词人物：{finding['name']}")
        unexpected_characters = unexpected_storyboard_characters(
            "\n".join(group.subjects), known_characters, blueprint["characters"]
        )
        # The cast stays strict. Literal actions/dialogue copied from the
        # adopted screenplay may mention a short name, an absent person, or an
        # offscreen speaker without declaring a new on-screen character.
        # Remove only complete authoritative fragments, never all occurrences
        # of a person's name or an inferred alias/state relationship.
        reference_text = group_text
        for literal in group_source_literals(episode.model_dump(), blueprint):
            reference_text = reference_text.replace(literal, "")
        unexpected_characters = sorted(set(unexpected_characters) | set(
            unexpected_storyboard_characters(reference_text, known_characters, blueprint["characters"])))
        if unexpected_characters:
            unexpected_names = "、".join(unexpected_characters)
            raise ValueError(
                f"第 {group.index} 组写入了本组未出镜人物："
                f"{unexpected_names}"
            )

        segment_cursor = 0.0
        for segment in group.segments:
            if abs(segment.startSeconds - segment_cursor) > 0.01:
                raise ValueError(f"第 {group.index} 组内时间码不连续")
            if segment.endSeconds <= segment.startSeconds:
                raise ValueError(f"第 {group.index} 组内存在无效时间段")
            if any(
                not getattr(segment, field).strip() for field in required_segment_fields
            ):
                raise ValueError(f"第 {group.index} 组缺少七维分镜描述")
            segment_cursor = segment.endSeconds
        if abs(segment_cursor - group.durationSeconds) > 0.01:
            raise ValueError(f"第 {group.index} 组内时间码未覆盖完整组时长")

    if not partial and blueprints and blueprints[-1]["endSeconds"] != episode.estimatedSeconds:
        raise ValueError("服务端分镜时间轴与剧本总时长不一致")


def normalize_screenplay_timing(screenplay: ScreenplayPayload) -> ScreenplayPayload:
    for episode in screenplay.episodes:
        for scene in episode.scenes:
            for beat in scene.beats:
                seconds = max(1, beat.estimatedSeconds)
                if beat.kind in {"dialogue", "voiceover"}:
                    spoken_characters = len(re.sub(r"\s+", "", beat.text))
                    seconds = max(seconds, (spoken_characters + 4) // 5)
                beat.estimatedSeconds = seconds
            scene.estimatedSeconds = sum(beat.estimatedSeconds for beat in scene.beats)
        episode.estimatedSeconds = sum(scene.estimatedSeconds for scene in episode.scenes)
    return screenplay


def apply_screenplay_quality_checks(screenplay: ScreenplayPayload) -> ScreenplayPayload:
    for episode in screenplay.episodes:
        episode.qualityNotes = [
            note
            for note in episode.qualityNotes
            if "时长" not in note and "秒" not in note
        ]
        difference = episode.estimatedSeconds - episode.targetSeconds
        if abs(difference) > 10:
            direction = "超出" if difference > 0 else "少于"
            episode.qualityNotes.insert(
                0,
                (
                    f"自动时长校验：估算 {episode.estimatedSeconds} 秒，"
                    f"{direction}目标 {abs(difference)} 秒；定稿前需要删减或补足。"
                ),
            )
        else:
            episode.qualityNotes.insert(
                0,
                f"自动时长校验：估算 {episode.estimatedSeconds} 秒，处于目标容差内。",
            )
    return screenplay


def validate_screenplay_structure(screenplay: ScreenplayPayload) -> None:
    if screenplay.episodeCount != len(screenplay.episodes):
        raise ValueError("分集数量与剧本内容不一致")
    if [episode.episodeNumber for episode in screenplay.episodes] != list(
        range(1, screenplay.episodeCount + 1)
    ):
        raise ValueError("剧集编号必须从 1 连续排列")
    for episode in screenplay.episodes:
        if episode.targetSeconds != screenplay.targetSeconds or not episode.scenes:
            raise ValueError(f"第 {episode.episodeNumber} 集缺少完整场次或时长设置不一致")
        if [scene.index for scene in episode.scenes] != list(
            range(1, len(episode.scenes) + 1)
        ):
            raise ValueError(f"第 {episode.episodeNumber} 集场次编号不连续")
        for scene in episode.scenes:
            if not scene.beats or not scene.sourceRefs:
                raise ValueError(
                    f"第 {episode.episodeNumber} 集第 {scene.index} 场缺少正文或原文依据"
                )
            for beat in scene.beats:
                if not beat.text.strip() or not beat.sourceRef.strip():
                    raise ValueError(
                        f"第 {episode.episodeNumber} 集第 {scene.index} 场存在空白内容"
                    )


def screenplay_within_timing_tolerance(screenplay: ScreenplayPayload) -> bool:
    return all(
        abs(episode.estimatedSeconds - episode.targetSeconds) <= 10
        for episode in screenplay.episodes
    )


def screenplay_fidelity_ready(screenplay: ScreenplayPayload) -> bool:
    return all(
        episode.fidelityStatus == "passed" for episode in screenplay.episodes
    )


def episode_content_for_comparison(episode: ScreenplayEpisode) -> dict:
    return episode.model_dump(
        exclude={"qualityNotes", "fidelityStatus", "fidelityNotes"}
    )


def preserve_unchanged_fidelity(
    saved: ScreenplayPayload, incoming: ScreenplayPayload
) -> None:
    saved_by_number = {
        episode.episodeNumber: episode for episode in saved.episodes
    }
    for episode in incoming.episodes:
        previous = saved_by_number.get(episode.episodeNumber)
        if previous and episode_content_for_comparison(previous) == episode_content_for_comparison(episode):
            episode.fidelityStatus = previous.fidelityStatus
            episode.fidelityNotes = previous.fidelityNotes
        else:
            episode.fidelityStatus = "unchecked"
            episode.fidelityNotes = []


def split_source_into_episode_segments(
    content: str, episode_count: int
) -> list[tuple[str, str, list[str]]]:
    chapters_index = chapter_index(content)
    require_narrative(content)
    if episode_count > len(chapters_index):
        return [(r["sourceRange"], content[r["start"]:r["end"]], r["sourceRefs"])
                for r in episode_ranges(content, episode_count)]
    if recognized_chapter_count(content) == 0:
        return [("全文", content, [])]
    chapters = [(c['title'], content[c['start']:c['end']].strip()) for c in chapters_index]

    base_size, remainder = divmod(len(chapters), episode_count)
    segments: list[tuple[str, str, list[str]]] = []
    cursor = 0
    for index in range(episode_count):
        size = base_size + (1 if index < remainder else 0)
        group = chapters[cursor : cursor + size]
        cursor += size
        headings = [heading for heading, _ in group]
        source_range = headings[0] if len(headings) == 1 else f"{headings[0]}—{headings[-1]}"
        segments.append((source_range, "\n\n".join(text for _, text in group), headings))
    return segments


def script_plan_excerpt(plan: dict, chapter_headings: list[str]) -> dict:
    chapter_numbers = {
        number
        for heading in chapter_headings
        for number in re.findall(r"\d+", heading)
    }
    relevant_scenes = []
    for scene in plan.get("scenes", []):
        label = str(scene.get("chapter", ""))
        label_numbers = set(re.findall(r"\d+", label))
        if not chapter_numbers or chapter_numbers.intersection(label_numbers):
            relevant_scenes.append(scene)
    return {
        "title": plan.get("title", ""),
        "format": plan.get("format", ""),
        "logline": plan.get("logline", ""),
        "coreConflict": plan.get("coreConflict", ""),
        "characters": plan.get("characters", []),
        "relationships": plan.get("relationships", []),
        "scenes": relevant_scenes or plan.get("scenes", []),
        "adaptationNotes": plan.get("adaptationNotes", []),
    }


def create_app(
    data_dir: Path | None = None,
    static_dir: Path | None = None,
    credential_store: CredentialStore | None = None,
    model_transport: httpx.BaseTransport | None = None,
    asset_tunnel_service: TemporaryAssetTunnel | None = None,
    operator_digest: str | None = None,
    storyboard_extensions=None,
) -> FastAPI:
    resolved_data_dir = data_dir or Path(
        os.environ.get("MINGYAN_DATA_DIR", Path.home() / ".mingyan-ai")
    )
    database_path = resolved_data_dir / "mingyan.sqlite3"
    credentials = credential_store or SystemCredentialStore()
    # Desktop builds never create a public tunnel. A missing or removed
    # library file must not change the delivery method during a running job.
    asset_tunnel = asset_tunnel_service

    def use_library() -> bool:
        return asset_tunnel is None or hosted_assets.enabled(resolved_data_dir)

    def require_library(base: str) -> None:
        if use_library() and not providers.automatic(resolved_data_dir,base):
            try:
                hosted_assets.policy(resolved_data_dir, base)
            except RuntimeError as exc:
                raise HTTPException(409, "平台素材库尚未就绪，请联系管理员。未提交生成任务。") from exc

    sync_service = CrossDeviceSync(resolved_data_dir, database_path)
    canvas = CanvasHost()
    batch_guard = threading.Lock()
    video_submission_lock = threading.Lock()
    # Resumes and manual retries can arrive while a different batch is active.
    # Serialize API batches so they share one concurrency ceiling and tunnel.
    api_batch_lock = threading.Lock()
    video_db_lock = threading.Lock()
    text_availability_cache: dict[tuple, tuple[float, dict]] = {}
    text_availability_lock = threading.Lock()
    active_asset_batches: set[str] = set()
    active_video_batches: set[str] = set()
    asset_library_write_lock = threading.Lock()

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        sync_service.sync_on_startup()
        initialize_database(database_path)
        with connect(database_path) as connection:
            connection.execute("UPDATE film_runs SET payload=json_set(payload,'$.status','paused','$.message','服务已重启，请检查进度后继续') WHERE json_extract(payload,'$.status')='running'")
            interrupt_asset_automation(connection)
            interrupt_local_exports(connection,utc_now)
            receipts = production.recover_receipts(connection, utc_now())
            connection.execute(
                """
                UPDATE asset_generation_jobs
                SET status = 'interrupted',
                    error = '本地服务曾在队列执行期间停止；已有服务商任务号时将复用原任务。',
                    updated_at = ?
                WHERE status IN ('queued', 'running')
                """,
                (utc_now(),),
            )
            connection.execute(
                """
                UPDATE video_generation_jobs
                SET status = 'interrupted',
                    error = '本地服务曾在视频任务执行期间停止；已有服务商任务号时将只恢复查询。',
                    updated_at = ?
                WHERE status IN ('queued', 'running')
                """,
                (utc_now(),),
            )
            connection.execute("""UPDATE asset_generation_jobs SET error='图片提交结果未知，请核对服务商记录，已阻止重发'
                WHERE status='interrupted' AND id IN (SELECT job_id FROM image_submission_guard)""")
            batches = production.schedule_receipts(connection, receipts)

        def recover():
            finish_automatic_exports()
            for bid in batches:
                try:
                    process_video_batch(bid)
                except Exception:
                    with connect(database_path) as db:
                        db.execute("""UPDATE video_generation_jobs SET status='interrupted',
                            error='原任务查询中断，请检查接口设置后恢复' WHERE batch_id=?
                            AND status IN ('queued','running')""", (bid,))
        try:
            recovery = threading.Thread(target=recover, daemon=True)
            recovery.start()
            yield
        finally:
            canvas.close()
            recovery.join(timeout=5)
            sync_service.flush()
            if asset_tunnel is not None:
                asset_tunnel.stop()

    application = FastAPI(
        title="明琰AI平台本地服务", version="0.1.0-beta.2", lifespan=lifespan,
        docs_url=None, redoc_url=None, openapi_url=None
    )

    # Count concurrent edits without serializing unrelated work or generation batches.
    project_writes: dict[str, int] = {}
    deleting: set[str] = set()

    @application.middleware("http")
    async def track_sync_changes(request, call_next):
        path = request.url.path.rstrip("/")
        match = re.fullmatch(r"/api/projects/([^/]+)(?:/.*)?", path)
        if match and request.method in {"POST", "PUT", "PATCH", "DELETE"}:
            pid = match.group(1)
            remove = request.method == "DELETE" and path == f"/api/projects/{pid}"
            if pid in deleting or (remove and project_writes.get(pid)):
                return JSONResponse({"detail": "项目正在修改，请稍后再试"}, status_code=409)
            with connect(database_path) as db:
                if db.execute("SELECT 1 FROM project_trash WHERE project_id=?", (pid,)).fetchone():
                    return JSONResponse({"detail": "项目已删除，请先从回收站恢复"}, status_code=409)
            if remove:
                deleting.add(pid)
            project_writes[pid] = project_writes.get(pid, 0) + 1
            try:
                response = await call_next(request)
            finally:
                if remove:
                    deleting.discard(pid)
                project_writes[pid] -= 1
                if not project_writes[pid]:
                    del project_writes[pid]
        else:
            response = await call_next(request)
        if (
            request.method in {"POST", "PUT", "PATCH", "DELETE"}
            and request.url.path.startswith("/api/")
            and not request.url.path.startswith(("/api/sync", "/api/operator/", "/api/settings/"))
            and not request.url.path.startswith(("/api/director-skills","/api/managed-client/"))
            and not request.url.path.endswith(("/test", "/director-boards/estimate"))
            and response.status_code < 400
        ):
            sync_service.mark_dirty()
        return response

    operator_access.mount(application, operator_digest)
    if operator_digest and (resolved_data_dir / "enable-isolated-test").is_file():
        from server.managed_relay import local_relay
        application.mount("/api/managed-client",local_relay(resolved_data_dir,credentials))
    source_import.register(application)

    @application.post("/api/source/preview")
    def preview_source(payload: SourcePreview):
        return {"chapterCount": recognized_chapter_count(payload.content)}

    @application.get("/api/runtime/models")
    def runtime_models():
        # Read-only capabilities for ordinary tools. Never serialize the stored
        # base URL, credential state, provider catalog or Comfy workflow.
        video = video_model_settings()
        backend = video_backend_settings()
        return dict(text=dict(configured=text_model_settings().configured),
                    image=dict(configured=image_model_settings().configured),
                    video=dict(configured=video.configured, model=video.model),
                    comfy=dict(model=comfyui_video_settings().model),
                    backend=dict(configured=backend.configured, activeBackend=backend.activeBackend))

    @application.get("/api/runtime/catalog")
    def runtime_catalog():
        settings = video_model_settings()
        catalog = video_catalog()
        active = [dict(model=p["model"], perClipFen=p["perClipFen"], perSecondFen=p["perSecondFen"])
                  for p in catalog["models"] if p["baseUrl"].rstrip("/") == settings.baseUrl.rstrip("/") and p["model"] == settings.model]
        return dict(models=active, reservedFen=catalog["reservedFen"], limitFen=catalog["limitFen"])

    @application.get("/api/runtime/media")
    def runtime_media():
        info = asset_tunnel_status()
        return dict(installed=info.installed, provider=info.provider)

    @application.get("/api/runtime/availability")
    def runtime_availability():
        result = text_channel_availability(False)
        public = {k: result[k] for k in ("supported", "available", "message") if k in result}
        if public.get("available") is False:
            public["message"] = "当前文本渠道不可用，请联系管理员检查。"
        return public

    @application.get("/api/creative-canvas/{edition}")
    def open_canvas(edition: str):
        return canvas.open(edition)

    @application.get("/api/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "version": application.version}

    @application.get("/api/sync/status", response_model=SyncStatusOut)
    def get_sync_status() -> SyncStatusOut:
        return SyncStatusOut.model_validate(sync_service.status())

    @application.put("/api/sync/settings", response_model=SyncStatusOut)
    def update_sync_settings(payload: SyncSettingsUpdate) -> SyncStatusOut:
        try:
            sync_service.configure(
                payload.folderPath, payload.deviceName, payload.enabled
            )
        except (OSError, RuntimeError, ValueError) as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        return SyncStatusOut.model_validate(sync_service.status())

    @application.post("/api/sync/push", response_model=SyncStatusOut)
    def push_sync_snapshot(payload: SyncActionRequest) -> SyncStatusOut:
        try:
            sync_service.push(force=payload.force)
        except SyncConflictError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        except (OSError, SyncNotReadyError, sqlite3.Error) as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        return SyncStatusOut.model_validate(sync_service.status())

    @application.post("/api/sync/pull", response_model=SyncStatusOut)
    def pull_sync_snapshot(payload: SyncActionRequest) -> SyncStatusOut:
        with connect(database_path) as connection:
            active_image = connection.execute(
                """
                SELECT id FROM asset_generation_jobs
                WHERE status IN ('queued', 'running') LIMIT 1
                """
            ).fetchone()
            active_video = connection.execute(
                """
                SELECT id FROM video_generation_jobs
                WHERE status IN ('queued', 'running') LIMIT 1
                """
            ).fetchone()
        if active_image is not None or active_video is not None:
            raise HTTPException(
                status_code=409,
                detail="仍有生成任务正在执行，请等待任务结束后再获取云端版本",
            )
        try:
            sync_service.pull(force=payload.force)
            # Older snapshots may predate the project recycle bin.
            initialize_database(database_path)
        except SyncConflictError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        except (OSError, SyncNotReadyError, sqlite3.Error) as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        return SyncStatusOut.model_validate(sync_service.status())

    def retry_credential_access(name: str) -> None:
        retry = getattr(credentials, 'retry_failed', None)
        if callable(retry):
            retry(name)

    def save_model(kind: str, payload: TextModelSettingsUpdate) -> None:
        # A keychain write and a SQLite commit cannot share a transaction.
        # Before changing providers, invalidate the old pairing durably. On
        # interruption neither the old nor new endpoint may use an unknown key.
        with sync_service.settings_lock:
            with connect(database_path) as db:
                old = db.execute(
                    "SELECT base_url, credential_bound FROM model_settings WHERE kind=?", (kind,)
                ).fetchone()
                changed = old is not None and old["base_url"].rstrip("/") != payload.baseUrl
                if changed and not payload.apiKey:
                    raise HTTPException(409, "接口地址已更换，请重新填写对应密钥")
                if changed:
                    db.execute("UPDATE model_settings SET credential_bound=0 WHERE kind=?", (kind,))
            if payload.apiKey:
                try:
                    credentials.set(f"{kind}-model-api-key", payload.apiKey)
                except KeyringError as error:
                    raise HTTPException(503, "密钥未能安全保存，请检查系统凭据库并重新填写对应密钥") from error
            # A fresh configuration must never adopt an unrelated credential
            # left on this machine after a data reset.
            bound = int(bool(payload.apiKey or (old and old["credential_bound"])))
            with connect(database_path) as db:
                db.execute("""
                    INSERT INTO model_settings (kind, base_url, model, concurrency, updated_at, credential_bound)
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(kind) DO UPDATE SET
                        base_url=excluded.base_url, model=excluded.model, concurrency=excluded.concurrency,
                        updated_at=excluded.updated_at, credential_bound=excluded.credential_bound
                """, (kind, payload.baseUrl, payload.model, getattr(payload, "concurrency", 3), utc_now(), bound))

    def text_model_settings() -> TextModelSettingsOut:
        with connect(database_path) as connection:
            row = connection.execute(
                "SELECT * FROM model_settings WHERE kind = ?", ("text",)
            ).fetchone()
        try:
            has_credential = bool(
                row and row["base_url"] and row["model"]
                and credentials.get("text-model-api-key") and row["credential_bound"]
            )
        except KeyringError as error:
            raise HTTPException(
                status_code=503, detail="本机服务凭据暂不可用，请联系管理员检查系统授权。"
            ) from error
        base_url = row["base_url"] if row else ""
        model = row["model"] if row else ""
        return TextModelSettingsOut(
            provider="openai-compatible",
            baseUrl=base_url,
            model=model,
            hasCredential=has_credential,
            configured=bool(base_url and model and has_credential),
            updatedAt=row["updated_at"] if row else None,
        )

    def text_model_credentials() -> tuple[TextModelSettingsOut, str]:
        with sync_service.settings_lock:
            settings = text_model_settings()
            if not settings.configured:
                raise HTTPException(status_code=409, detail="文本模型尚未配置完成，请联系管理员。")
            try:
                api_key = credentials.get("text-model-api-key")
            except KeyringError as error:
                raise HTTPException(
                    status_code=503, detail="本机服务凭据暂不可用，请联系管理员检查系统授权。"
                ) from error
            if not api_key:
                raise HTTPException(status_code=409, detail="文本服务凭据缺失，请联系管理员。")
            return settings, api_key

    def text_channel_availability(refresh: bool = False) -> dict:
        settings, api_key = text_model_credentials()
        cache_key = (settings.baseUrl, settings.model, settings.updatedAt)
        with text_availability_lock:
            cached = text_availability_cache.get(cache_key)
            if cached and not refresh and time.monotonic() - cached[0] < 30:
                return cached[1]
            result = inspect_text_availability(settings.baseUrl, settings.model, api_key, model_transport)
            text_availability_cache.clear()
            text_availability_cache[cache_key] = (time.monotonic(), result)
        return result

    def require_text_channel_available(refresh: bool = False) -> None:
        result = text_channel_availability(refresh)
        if result.get('available') is False:
            raise HTTPException(409, '当前文本渠道不可用，请联系管理员检查。原队列保留，未提交新的生成请求。')

    @application.get('/api/settings/text-model/availability')
    def get_text_channel_availability(refresh: bool = False):
        return text_channel_availability(refresh)

    @application.get('/api/prompt-templates/h3')
    def get_h3_user_template():
        return user_h3_template_info()

    def require_video_batch_unheld(connection,project_id,batch_id=None):
        query='SELECT reason FROM video_batch_holds WHERE project_id=?'
        args=[project_id]
        if batch_id is not None:query+=' AND batch_id=?';args.append(batch_id)
        hold=connection.execute(query,args).fetchone()
        if hold:raise HTTPException(409,'人物一致性核验中，生产已暂停：'+hold['reason'])

    @application.post('/api/projects/{project_id}/video-plan/quality-hold')
    def hold_video_quality(project_id: str, payload: dict):
        batch_id=str(payload.get('batchId',''));reason=str(payload.get('reason','人物一致性待核验'))[:1200]
        with connect(database_path) as connection:
            connection.execute('BEGIN IMMEDIATE')
            if not connection.execute('SELECT 1 FROM video_generation_jobs WHERE project_id=? AND batch_id=?',(project_id,batch_id)).fetchone():raise HTTPException(404,'本项目生产批次不存在')
            connection.execute('INSERT INTO video_batch_holds VALUES(?,?,?,?) ON CONFLICT(batch_id) DO UPDATE SET reason=excluded.reason',(batch_id,project_id,reason,utc_now()))
            connection.execute("UPDATE video_generation_jobs SET status='interrupted',error=?,updated_at=? WHERE project_id=? AND batch_id=? AND status='queued'",(reason,utc_now(),project_id,batch_id))
        return {'held':True,'reason':reason}

    def generate_h3_reference_prompt(
        items: list[VideoProductionPlanItem],
        references: list[dict[str, object]],
        seconds: int,
        project_standard: AssetStandardSettings,
        job_id: str,
        user_template: str = USER_LIVE_ACTION_TEMPLATE,
        asset_contracts: dict | None = None,
    ) -> str:
        settings, api_key = text_model_credentials()
        chat_url = (
            f"{settings.baseUrl}/chat/completions"
            if settings.baseUrl.endswith("/v1")
            else f"{settings.baseUrl}/v1/chat/completions"
        )
        reference_lines = []
        has_continuity = any(reference.get("role") == "continuity" for reference in references)
        for index, reference in enumerate(references, start=1):
            if reference.get("role") == "continuity":
                reference_lines.append(
                    f"<Picture {index}>: {reference['name']} is the exact first-frame "
                    "composition anchor. Preserve every visible position, facing direction, "
                    "pose, prop, lighting direction, camera axis, and action state. Its pixels "
                    "are authoritative but unavailable to the text compiler, so do not invent "
                    "or assert unverified visual details about this picture."
                )
            else:
                role = (
                    "identity master"
                    if reference.get("role") == "identity"
                    else "visual state"
                )
                reference_lines.append(
                    f"<Picture {index}>: {reference['name']} ({role}); preserve this asset's "
                    "identity, production design, costume, material, and visible state. "
                    "The text compiler cannot inspect this picture: do not infer or name "
                    "any unverified facial trait, hairstyle, color, garment, accessory, "
                    "injury, prop detail, or material."
                )
                contract=(asset_contracts or {}).get(str(reference.get('assetId','')))
                if contract:
                    reference_lines.append('Approved asset facts and continuity constraints (do not invent plot from them): '+json.dumps(contract,ensure_ascii=False))
        source_timeline_parts = []
        required_dialogue_lines: list[str] = []
        source_dialogue_entries: list[tuple[str,str]] = []
        for item in items:
            dialogue_contract = h3_exact_dialogue_contract(item.prompt)
            source_dialogue_entries.extend(h3_dialogue_contract_entries(dialogue_contract))
            required_dialogue_lines.extend(
                h3_dialogue_contract_lines(dialogue_contract)
            )
            source_timeline_parts.append(
                f"Target 00:00.000-00:{item.durationSeconds:06.3f}, Episode "
                f"{item.episodeNumber}, shot group {item.groupIndex}, purpose: "
                f"{item.purpose}\n{h3_authoritative_source(item.prompt)}"
                + (
                    "\n\nEXACT DIALOGUE CONTRACT — copy every spoken line "
                    "verbatim and in order:\n"
                    + dialogue_contract
                    if dialogue_contract
                    else ""
                )
            )
        source_timeline = "\n\n".join(source_timeline_parts)
        literal_locks = extract_h3_literal_locks([item.prompt for item in items])
        literal_lock_block = "\n".join(literal_locks)
        ratios = {item.aspectRatio for item in items}
        if len(ratios) != 1:
            raise HTTPException(422, '同一H3任务不能混合不同画幅')
        messages = build_h3_reference_messages(reference_lines=reference_lines,
            source_timeline=source_timeline, literal_lock_block=literal_lock_block,
            has_continuity=has_continuity, seconds=seconds, aspect_ratio=next(iter(ratios)),
            visual_standard=project_standard.visualStandard, costume_era=project_standard.costumeEra,
            director_skill=H3_DIRECTOR_STORYBOARD_SKILL, user_template=user_template)
        messages[-1]['content'] += "\n\nREFERENCE RESPONSIBILITIES: Character references supply identity, wardrobe and body state only; never import their incidental background into the scene. Scene references determine the adopted location, layout and lighting. Prop references supply that object only. Explicitly selected state images control state-specific changes; do not substitute another state. An exact prior terminal frame remains the authoritative first-frame composition anchor when supplied."
        messages[-1]['content'] += "\n\nOUTPUT LENGTH BUDGET: Complete all six sections within 850 English words plus exact source names and verbatim Chinese dialogue. Keep subject_definitions to compact name/picture assignments; do not repeat asset JSON, the director template, source analysis or long constraint lists. Apply those constraints rather than explaining them. Keep each shot concise with the required action, blocking, camera and sound. Reserve space for overall_soundscape and non_diegetic_music before expanding shot prose. Never shorten or paraphrase dialogue to meet this budget. Keep literal words in their corresponding Shot blocks, not overall_soundscape. For speech crossing a cut, split into source-exact chunks with paired <scenetrans> markers at the connection; no repeated or added words."
        messages[-1]['content'] += "\n\nMANDATORY SUBJECT MAP — retain these exact names, picture assignments and subject numbers in the entire output:\n" + authoritative_subject_definitions(references)
        # Assistant output is durable before validation. A retry of the same
        # request reuses it, including markdown/text-block/JSON wrappers, and
        # never pays again merely to change heading capitalization.
        request_body = {"model": settings.model, "messages": messages, "temperature": .2, "max_tokens": 6000}
        signature = hashlib.sha256(json.dumps(dict(baseUrl=settings.baseUrl,body=request_body),sort_keys=True,ensure_ascii=False).encode()).hexdigest()
        with connect(database_path) as connection:
            saved = connection.execute('SELECT payload FROM video_prompt_replies WHERE job_id=? AND request_signature=?',(job_id,signature)).fetchone()
        if saved:
            retained = json.loads(saved['payload'])
        else:
            try:
                with httpx.Client(transport=model_transport, timeout=240, follow_redirects=True) as client:
                    response = client.post(chat_url, headers={"Authorization": f"Bearer {api_key}", "Content-Type":"application/json"}, json=request_body)
            except httpx.RequestError as error:
                raise HTTPException(502, f"H3 提示词编译请求失败：{type(error).__name__}") from error
            if not response.is_success:
                raise HTTPException(502, f"H3 提示词编译失败（HTTP {response.status_code}）：" + (provider_error_summary(response,api_key) or "服务商未返回具体原因"))
            retained = retain_chat_response(response.text, api_key)
            with connect(database_path) as connection:
                connection.execute('INSERT INTO video_prompt_replies VALUES(?,?,?,?) ON CONFLICT(job_id,request_signature) DO UPDATE SET payload=excluded.payload,saved_at=excluded.saved_at', (job_id,signature,json.dumps(retained,ensure_ascii=False),utc_now()))
        if retained.get('refusal'):
            raise HTTPException(502, '文本服务商拒绝生成 H3 提示词；回复已保存，未提交视频')
        if retained.get('finishReason') in ('length','max_tokens'):
            raise HTTPException(502, 'H3 文本回复触及输出上限，已保存回复；未提交视频，不会重复付费重试同一请求')
        content = normalize_source_dialogue(normalize_h3_prompt(retained.get('content')), source_dialogue_entries)
        try:
            validate_h3_sections(content)
            validate_h3_times(content, seconds)
        except ValueError as error:
            raise HTTPException(502,str(error)) from error
        # Asset-to-picture bindings are deterministic, not model guesses.
        try:
            content = bind_prompt_subjects(content, references)
        except ValueError as error:
            raise HTTPException(502, str(error)) from error
        if literal_lock_block:
            content = content.replace(
                "summary:",
                f"IMMUTABLE IDENTITY AND WARDROBE CONTRACT:\n{literal_lock_block}\nsummary:",
                1,
            )
        if not h3_shot_density_valid(content, seconds):
            raise HTTPException(
                status_code=502,
                detail="H3 提示词镜头编号不连续，请重试",
            )
        if not h3_dialogue_chunks_valid(content):
            raise HTTPException(
                status_code=502,
                detail="H3 提示词包含空对白块，请重试",
            )
        if not h3_dialogue_contract_valid(content, required_dialogue_lines):
            raise HTTPException(
                status_code=502,
                detail="H3 对白内容有增删、重复或顺序变化；原回复已保留，未提交视频",
            )
        try:
            validate_speech_execution(content, source_dialogue_entries, references)
        except ValueError as error:
            raise HTTPException(502, str(error)) from error
        content = enforce_h3_axis_continuity(content)
        return apply_h3_continuity_override(content, has_continuity)

    def image_model_settings() -> ImageModelSettingsOut:
        with connect(database_path) as connection:
            row = connection.execute(
                "SELECT * FROM model_settings WHERE kind = ?", ("image",)
            ).fetchone()
        try:
            has_credential = bool(
                row and row["base_url"] and row["model"]
                and credentials.get("image-model-api-key") and row["credential_bound"]
            )
        except KeyringError as error:
            raise HTTPException(
                status_code=503, detail="本机服务凭据暂不可用，请联系管理员检查系统授权。"
            ) from error
        base_url = row["base_url"] if row else ""
        model = row["model"] if row else ""
        return ImageModelSettingsOut(
            provider="openai-compatible",
            baseUrl=base_url,
            model=model,
            hasCredential=has_credential,
            configured=bool(base_url and model and has_credential),
            concurrency=int(row["concurrency"]) if row else 3,
            updatedAt=row["updated_at"] if row else None,
        )

    def image_model_credentials() -> tuple[ImageModelSettingsOut, str]:
        with sync_service.settings_lock:
            settings = image_model_settings()
            if not settings.configured:
                raise HTTPException(status_code=409, detail="图像模型尚未配置完成，请联系管理员。")
            try:
                api_key = credentials.get("image-model-api-key")
            except KeyringError as error:
                raise HTTPException(
                    status_code=503, detail="本机服务凭据暂不可用，请联系管理员检查系统授权。"
                ) from error
            if not api_key:
                raise HTTPException(status_code=409, detail="图像服务凭据缺失，请联系管理员。")
            try:
                return settings, image_token(api_key)
            except ValueError as exc:
                raise HTTPException(409, "图像密钥格式异常，请在管理中心重新填写图像 API 密钥。") from exc

    @application.get("/api/settings/video-catalog")
    def video_catalog():
        with connect(database_path) as db:
            return dict(**happywan.catalog(resolved_data_dir).model_dump(), reservedFen=happywan.spent(db))

    from server import project_references

    def reusable_images(pid, missing, expected=None):
        return project_references.reusable(connect, database_path, resolved_data_dir, pid, missing,
                                           image_model_credentials, model_transport, expected=expected)

    def video_signature(db, backend):
        if backend and backend['model'] != 'api':
            return backend['model']
        row = db.execute("SELECT base_url,model FROM model_settings WHERE kind='video'").fetchone()
        if row and happywan.selected(resolved_data_dir, row['base_url'], row['model']):
            return 'api:h8:' + row['base_url'] + ':' + row['model']
        return 'api'

    def video_model_settings() -> VideoModelSettingsOut:
        with connect(database_path) as connection:
            row = connection.execute(
                "SELECT * FROM model_settings WHERE kind = ?", ("video",)
            ).fetchone()
        try:
            has_credential = bool(
                row and row["base_url"] and row["model"]
                and credentials.get("video-model-api-key") and row["credential_bound"]
            )
        except KeyringError as error:
            raise HTTPException(
                status_code=503, detail="本机服务凭据暂不可用，请联系管理员检查系统授权。"
            ) from error
        base_url = row["base_url"] if row else ""
        model = row["model"] if row else ""
        return VideoModelSettingsOut(
            provider="openai-compatible",
            baseUrl=base_url,
            model=model,
            hasCredential=has_credential,
            configured=bool(base_url and model and has_credential),
            concurrency=int(row["concurrency"]) if row else 3,
            updatedAt=row["updated_at"] if row else None,
        )

    def video_model_credentials() -> tuple[VideoModelSettingsOut, str]:
        with sync_service.settings_lock:
            settings = video_model_settings()
            if not settings.configured:
                raise HTTPException(status_code=409, detail="视频模型尚未配置完成，请联系管理员。")
            try:
                api_key = credentials.get("video-model-api-key")
            except KeyringError as error:
                raise HTTPException(
                    status_code=503, detail="本机服务凭据暂不可用，请联系管理员检查系统授权。"
                ) from error
            if not api_key:
                raise HTTPException(status_code=409, detail="视频服务凭据缺失，请联系管理员。")
            return settings, api_key

    def comfyui_video_settings() -> ComfyUIVideoSettingsOut:
        with connect(database_path) as connection:
            row = connection.execute(
                "SELECT * FROM comfyui_video_settings WHERE id = 1"
            ).fetchone()
        base_url = row["base_url"] if row else ""
        workflow_name = row["workflow_name"] if row else ""
        workflow_json = row["workflow_json"] if row else ""
        workflow_configured = False
        if workflow_json:
            try:
                workflow = json.loads(workflow_json)
                placeholders = comfyui_workflow_placeholders(workflow)
                workflow_configured = bool(
                    isinstance(workflow, dict)
                    and workflow
                    and {"prompt", "reference_1"}.issubset(placeholders)
                )
            except ValueError:
                workflow_configured = False
        return ComfyUIVideoSettingsOut(
            provider="comfyui-h3",
            baseUrl=base_url,
            model="MiniMax H3",
            workflowName=workflow_name,
            workflowJson=workflow_json,
            allowInsecureTls=bool(row["allow_insecure_tls"]) if row else False,
            workflowConfigured=workflow_configured,
            configured=bool(base_url and workflow_name and workflow_configured),
            updatedAt=row["updated_at"] if row else None,
        )

    def configured_comfyui_video_settings() -> ComfyUIVideoSettingsOut:
        settings = comfyui_video_settings()
        if not settings.configured:
            raise HTTPException(
                status_code=409, detail="云端视频服务尚未配置完成，请联系管理员。"
            )
        return settings

    def video_backend_settings() -> VideoBackendOut:
        with connect(database_path) as connection:
            row = connection.execute(
                "SELECT * FROM model_settings WHERE kind = ?", ("video-backend",)
            ).fetchone()
        active_backend = (
            row["model"] if row and row["model"] in {"api", "comfyui"} else "api"
        )
        api_configured = video_model_settings().configured
        comfyui_configured = comfyui_video_settings().configured
        return VideoBackendOut(
            activeBackend=active_backend,
            configured=(
                api_configured if active_backend == "api" else comfyui_configured
            ),
            apiConfigured=api_configured,
            comfyuiConfigured=comfyui_configured,
            updatedAt=row["updated_at"] if row else None,
        )

    def asset_tunnel_status() -> AssetTunnelStatusOut:
        if use_library():
            with connect(database_path) as db:
                row = db.execute("SELECT base_url FROM model_settings WHERE kind='video'").fetchone()
            error = ""
            try:
                require_library(row[0] if row else "")
            except HTTPException as exc:
                error = exc.detail
            return AssetTunnelStatusOut(provider="asset-library", installed=not error, running=False, projectId=None,
                publicUrl=None, exposedAssetCount=0, error=error, warning="按本次选项自动传递参考素材")
        status = asset_tunnel.status()
        return AssetTunnelStatusOut(
            provider="cloudflare-quick-tunnel",
            installed=status.installed,
            running=status.running,
            projectId=status.project_id,
            publicUrl=status.public_url,
            exposedAssetCount=status.exposed_asset_count,
            error=status.error,
            warning=(
                "临时地址只用于当前视频任务；任何持有完整随机链接的人都能读取已开放素材。"
                "任务结束后请立即关闭通道。"
            ),
        )

    def asset_reference_file_path(
        project_id: str, asset_id: str, image_id: str
    ) -> Path | None:
        return project_media.image_file(resolved_data_dir, project_id, asset_id, image_id)

    def asset_identity_master_file_path(
        project_id: str, asset_id: str, master_id: str
    ) -> Path | None:
        return project_media.image_file(resolved_data_dir, project_id, asset_id, master_id, master=True)

    def ensure_media_dir(folder):
        if not project_media.safe_folder(folder, creating=True):
            raise HTTPException(409, "素材目录异常，请检查项目文件。")
        folder.mkdir(parents=True, exist_ok=True)

    def identity_reference_for_asset(
        project_id: str, asset: AssetItem
    ) -> tuple[str, str]:
        if (
            asset.kind != "character"
            or is_collective_character(asset.kind, asset.name, asset.visualAnchor)
        ):
            return "", ""
        if not asset.referenceImages:
            return "", ""
        if not asset.identityMasterId:
            raise HTTPException(
                status_code=409,
                detail=f"请先为{asset.name}建立单张正脸身份母版，再生成后续版本",
            )
        reference = next(
            (
                master
                for master in asset.identityMasters
                if master.id == asset.identityMasterId
            ),
            None,
        )
        if reference is None:
            raise HTTPException(status_code=409, detail=f"{asset.name} 的身份母版记录无效")
        image_path = asset_identity_master_file_path(
            project_id, asset.id, reference.id
        )
        if image_path is None:
            raise HTTPException(
                status_code=409,
                detail=f"{asset.name} 的身份母版文件缺失，无法执行身份硬控",
            )
        suffix_mime = {
            ".png": "image/png",
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".webp": "image/webp",
        }
        image_bytes = image_path.read_bytes()
        if not image_bytes or len(image_bytes) > 10 * 1024 * 1024:
            raise HTTPException(
                status_code=409,
                detail=f"{asset.name} 的身份母版为空或超过 10MB",
            )
        encoded = base64.b64encode(image_bytes).decode("ascii")
        mime_type = suffix_mime[image_path.suffix.lower()]
        return f"data:{mime_type};base64,{encoded}", reference.id

    def generation_request_for_asset(
        project_id: str, asset: AssetItem, base_prompt: str
    ) -> tuple[str, dict[str, list[str]], str]:
        reference_data_uri, reference_id = identity_reference_for_asset(
            project_id, asset
        )
        if not reference_id:
            return base_prompt, {}, ""
        identity_lock = (
            "【单一身份母版硬锁｜最高优先级】图1只包含一个人的正脸，必须把该面部作为唯一身份基准。"
            "必须保留同一张脸、骨相、五官比例、年龄、肤色和身体比例；只允许按照本次提示更换服装、"
            "配饰、发型、妆容与剧情状态。禁止重新选角，禁止生成相似但不同的人，禁止让文字描述覆盖身份母版。"
        )
        return (
            f"{identity_lock}\n\n{base_prompt}",
            {"images": [reference_data_uri]},
            reference_id,
        )

    def state_image_prompt(asset: AssetItem, request: AssetImageGenerateRequest) -> str:
        if not request.stateLabel or not request.statePrompt:
            raise HTTPException(status_code=422, detail="剧情状态名称和状态描述不能为空")
        preservation = (
            "必须保持身份母版中同一张脸、骨相、年龄与辨识度，只调整服装、发型、伤势或指定状态。"
            if asset.kind == "character" else
            "保持原有空间结构、出入口与主要布局，只调整指定陈设、时间、光照或损坏状态。" if asset.kind == "scene" else
            "保持同一道具的基本形制、材质与尺寸关系，只调整指定磨损、破损、持有或使用状态。"
        )
        return (f"为已确认资产 {asset.name} 生成单张剧情状态参考图：{request.stateLabel}。\n"
                f"已确认视觉规范：{asset.referencePrompt}\nCHANGE：{request.statePrompt}\n"
                f"PRESERVE EXACTLY：{preservation}沿用原有视觉风格。\n"
                "ONLY CHANGE：上述明确指定的状态。不得输出四宫格、拼图、标签或资产卡排版。")

    def process_generation_job(job_id: str) -> None:
        with connect(database_path) as connection:
            job = connection.execute(
                "SELECT * FROM asset_generation_jobs WHERE id = ?", (job_id,)
            ).fetchone()
        if job is None or job["status"] != "running":
            return

        provider_task_id = job["provider_task_id"]
        recoverable = bool(provider_task_id)
        submission_pending = False
        image_path: Path | None = None
        try:
            with connect(database_path) as connection:
                is_recast = connection.execute('SELECT 1 FROM asset_recast_jobs WHERE job_id=?',(job_id,)).fetchone() is not None
                asset_row = connection.execute(
                    "SELECT * FROM project_assets WHERE project_id = ?",
                    (job["project_id"],),
                ).fetchone()
            if asset_row is None:
                raise HTTPException(status_code=404, detail="资产库不存在")
            job_library = AssetLibraryPayload.model_validate(
                json.loads(asset_row["payload"])
            )
            job_asset = next(
                (item for item in job_library.items if item.id == job["asset_id"]),
                None,
            )
            if job_asset is None:
                raise HTTPException(status_code=404, detail="资产不存在")
            # A local import added after a failed initial card must not become
            # an implicit identity reference when that original job is retried.
            initial_retry = (
                job["attempt_count"] > 1 and job_asset.referenceImages
                and not job_asset.identityMasters and not job_asset.identityMasterId
                and job_asset.referencePrompt == job["prompt"] and job_asset.status == "confirmed"
                and all(not ref.taskId and not ref.identityReferenceImageId
                        and ref.role == "asset-card" and imported_after(ref.createdAt,job["created_at"])
                        for ref in job_asset.referenceImages)
            )
            if is_recast or initial_retry or (provider_task_id and not job_asset.identityMasterId):
                request_prompt = job["prompt"]
                reference_params: dict[str, list[str]] = {}
                identity_reference_id = ""
            else:
                request_prompt, reference_params, identity_reference_id = (
                    generation_request_for_asset(
                        job["project_id"], job_asset, job["prompt"]
                    )
                )
            if not provider_task_id:
                request_prompt = checked_card(job_asset, job_library.standard, job["aspect_ratio"], request_prompt)
            settings, api_key = image_model_credentials()
            api_root = settings.baseUrl if settings.baseUrl.endswith("/v1") else f"{settings.baseUrl}/v1"
            headers = {"Authorization": f"Bearer {api_key}"}
            status_payload: dict = {}
            with httpx.Client(
                transport=model_transport, timeout=30, follow_redirects=True
            ) as client:
                if not provider_task_id:
                    with connect(database_path) as db:
                        production.guard_image(db, job)
                    try:
                        happywan.meter(connect, database_path, job["project_id"], "image")
                    except Exception:
                        with connect(database_path) as db:
                            production.clear_image(db, job_id)
                        raise
                    submission_pending = True
                    created = client.post(
                        f"{api_root}/media/generate",
                        headers=headers, follow_redirects=False,
                        json={
                            "model": job["model"],
                            "prompt": request_prompt,
                            "params": {
                                "version": "flare",
                                "aspect_ratio": job["aspect_ratio"],
                                "resolution": "1K",
                                "quality": "auto",
                                "background": "opaque",
                                **reference_params,
                            },
                        },
                    )
                    if not created.is_success:
                        # A definite client-side rejection can be retried by the
                        # user. A server failure may have accepted the task.
                        submission_pending = not 400 <= created.status_code < 500 or created.status_code in (408,409)
                        if not submission_pending:
                            with connect(database_path) as db:
                                production.clear_image(db, job_id)
                        raise HTTPException(
                            status_code=502,
                            detail=image_service_error("创建任务", created.status_code),
                        )
                    try:
                        provider_task_id = production.receipt(
                            (created.json().get("data") or {}).get("task_id", "")
                        )
                    except (AttributeError, TypeError, ValueError) as error:
                        raise HTTPException(
                            status_code=502, detail="图像服务返回了无法识别的任务数据"
                        ) from error
                    if not provider_task_id:
                        raise HTTPException(status_code=502, detail="图像服务没有返回任务编号")
                    recoverable = True
                    submission_pending = False
                    with connect(database_path) as connection:
                        production.clear_image(connection, job_id)
                        connection.execute(
                            """
                            UPDATE asset_generation_jobs
                            SET provider_task_id = ?, updated_at = ?
                            WHERE id = ?
                            """,
                            (provider_task_id, utc_now(), job_id),
                        )

                deadline = time.monotonic() + 300
                while time.monotonic() < deadline:
                    status_response = client.get(
                        f"{api_root}/media/status",
                        headers=headers,
                        params={"task_id": provider_task_id},
                    )
                    if not status_response.is_success:
                        raise HTTPException(
                            status_code=502,
                            detail=image_service_error("查询任务", status_response.status_code),
                        )
                    try:
                        status_payload = status_response.json()
                        if not isinstance(status_payload, dict):
                            raise ValueError("非对象状态")
                    except ValueError as error:
                        raise HTTPException(
                            status_code=502, detail="图像任务状态无法识别"
                        ) from error
                    if status_payload.get("is_final") is True:
                        break
                    time.sleep(3)
                else:
                    raise HTTPException(status_code=504, detail="图像任务等待超时")

                if status_payload.get("state") != "success":
                    recoverable = False
                    raise HTTPException(
                        status_code=502,
                        detail=str(status_payload.get("error") or "图像任务生成失败"),
                    )
                result_url = str(status_payload.get("result_url", ""))
                parsed_result_url = urlparse(result_url)
                if parsed_result_url.scheme not in {"http", "https"} or not parsed_result_url.netloc:
                    recoverable = False
                    raise HTTPException(status_code=502, detail="图像任务没有返回有效结果地址")
                image_response = client.get(result_url)
                if not image_response.is_success:
                    raise HTTPException(
                        status_code=502,
                        detail=f"生成成功，但下载参考图失败（HTTP {image_response.status_code}）",
                    )

            mime_type = image_response.headers.get("content-type", "").split(";", 1)[0]
            suffix = {
                "image/png": ".png",
                "image/jpeg": ".jpg",
                "image/webp": ".webp",
            }.get(mime_type)
            if suffix is None:
                recoverable = False
                raise HTTPException(status_code=502, detail="图像服务返回的文件格式不受支持")
            if not image_response.content or len(image_response.content) > 30 * 1024 * 1024:
                recoverable = False
                raise HTTPException(status_code=502, detail="图像服务返回了空文件或文件过大")

            now = utc_now()
            image_dir = resolved_data_dir / "generated" / job["project_id"] / job["asset_id"]
            ensure_media_dir(image_dir)
            image_path = image_dir / f"{job_id}{suffix}"
            temporary_path = image_dir / f".{job_id}.{uuid4()}.tmp"
            temporary_path.write_bytes(image_response.content)
            temporary_path.replace(image_path)
            raw_cost = status_payload.get("cost")
            cost = float(raw_cost) if isinstance(raw_cost, (int, float)) else None
            image = AssetImageVersion(
                id=job_id,
                url=f"/api/projects/{job['project_id']}/assets/{job['asset_id']}/images/{job_id}",
                prompt=request_prompt,
                model=job["model"],
                taskId=provider_task_id,
                aspectRatio=job["aspect_ratio"],
                resolution="1K",
                cost=cost,
                identityReferenceImageId=identity_reference_id,
                createdAt=now,
            )
            with asset_library_write_lock:
                with connect(database_path) as connection:
                    asset_row = connection.execute(
                        "SELECT * FROM project_assets WHERE project_id = ?",
                        (job["project_id"],),
                    ).fetchone()
                    if asset_row is None:
                        raise HTTPException(status_code=404, detail="资产库不存在")
                    library = AssetLibraryPayload.model_validate(
                        json.loads(asset_row["payload"])
                    )
                    if not any(item.id == job["asset_id"] for item in library.items):
                        raise HTTPException(status_code=404, detail="资产不存在")
                    updated_library = library.model_copy(
                        update={
                            "items": [
                                item.model_copy(
                                    update={
                                        "referenceImages": [*item.referenceImages, image],
                                        "primaryReferenceImageId": item.primaryReferenceImageId or image.id,
                                        **({"status": "draft"} if is_recast else {}),
                                    }
                                )
                                if item.id == job["asset_id"]
                                else item
                                for item in library.items
                            ]
                        }
                    )
                    connection.execute(
                        "UPDATE project_assets SET payload = ?, updated_at = ? WHERE project_id = ?",
                        (updated_library.model_dump_json(), now, job["project_id"]),
                    )
                    connection.execute(
                        "UPDATE projects SET updated_at = ? WHERE id = ?",
                        (now, job["project_id"]),
                    )
                    connection.execute(
                        """
                        UPDATE asset_generation_jobs
                        SET status = 'completed', provider_task_id = ?, result_url = ?,
                            cost = ?, error = '', updated_at = ?
                        WHERE id = ?
                        """,
                        (provider_task_id, image.url, cost, now, job_id),
                    )
        except (
            HTTPException,
            httpx.RequestError,
            sqlite3.Error,
            ValidationError,
            OSError,
        ) as error:
            if image_path is not None:
                image_path.unlink(missing_ok=True)
            if isinstance(error, HTTPException):
                message = str(error.detail)
            elif isinstance(error, httpx.RequestError):
                message = f"图像服务连接中断：{type(error).__name__}"
            else:
                message = str(error) or type(error).__name__
            status = "interrupted" if recoverable or submission_pending else "failed"
            if submission_pending and not provider_task_id:
                message = "图片提交结果未知，未自动重发；请先核对服务商任务记录以免重复扣费。" + message
            with connect(database_path) as connection:
                connection.execute(
                    """
                    UPDATE asset_generation_jobs
                    SET status = ?, provider_task_id = ?, error = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (status, provider_task_id, message, utc_now(), job_id),
                )
        sync_service.mark_dirty()

    def process_generation_batch(batch_id: str, should_pause=None) -> None:
        with batch_guard:
            if batch_id in active_asset_batches:
                return
            active_asset_batches.add(batch_id)
        try:
            concurrency = image_model_settings().concurrency
            while True:
                if should_pause and should_pause():
                    return
                claimed_ids: list[str] = []
                with connect(database_path) as connection:
                    queued = connection.execute(
                        """
                        SELECT id FROM asset_generation_jobs
                        WHERE batch_id = ? AND status = 'queued'
                        ORDER BY created_at, rowid LIMIT ?
                        """,
                        (batch_id, concurrency),
                    ).fetchall()
                    if not queued:
                        return
                    for row in queued:
                        claimed = connection.execute(
                            """
                            UPDATE asset_generation_jobs
                            SET status = 'running', error = '', updated_at = ?
                            WHERE id = ? AND status = 'queued'
                            """,
                            (utc_now(), row["id"]),
                        )
                        if claimed.rowcount:
                            claimed_ids.append(row["id"])
                if not claimed_ids:
                    return
                with ThreadPoolExecutor(max_workers=len(claimed_ids)) as executor:
                    futures = [
                        executor.submit(process_generation_job, job_id)
                        for job_id in claimed_ids
                    ]
                    for future in futures:
                        future.result()
                with connect(database_path) as connection:
                    interrupted = connection.execute(
                        """
                        SELECT id FROM asset_generation_jobs
                        WHERE id IN ({}) AND status = 'interrupted'
                        LIMIT 1
                        """.format(",".join("?" for _ in claimed_ids)),
                        claimed_ids,
                    ).fetchone()
                    denied = connection.execute(
                        """SELECT 1 FROM asset_generation_jobs WHERE id IN ({}) AND status='failed'
                           AND error IN (?,?) LIMIT 1""".format(",".join("?" for _ in claimed_ids)),
                        (*claimed_ids, image_service_error("创建任务",401), image_service_error("创建任务",403)),
                    ).fetchone()
                    if denied:
                        connection.execute("""UPDATE asset_generation_jobs
                            SET status='failed',error='同批图像鉴权失败，本项未提交。请检查配置后重试。',updated_at=?
                            WHERE batch_id=? AND status='queued' AND provider_task_id=''
                            AND NOT EXISTS (SELECT 1 FROM image_submission_guard WHERE job_id=asset_generation_jobs.id)""",
                            (utc_now(),batch_id))
                if interrupted is not None or denied:
                    return
        finally:
            with batch_guard:
                active_asset_batches.discard(batch_id)

    def video_response_detail(response: httpx.Response, fallback: str) -> str:
        try:
            payload = response.json()
        except ValueError:
            return fallback
        if not isinstance(payload, dict):
            return fallback
        error = payload.get("error")
        if isinstance(error, dict):
            return str(error.get("message") or error.get("code") or fallback)
        detail = payload.get("detail") or payload.get("message")
        if isinstance(detail, (dict, list)):
            detail = json.dumps(detail, ensure_ascii=False)
        return str(error or detail or payload.get("fail_reason") or fallback)

    def prepare_comfyui_workflow(job, settings, client):
        """Compile and upload only while a job has no recorded provider ID."""
        expected_images = {}
        workflow_template = json.loads(settings.workflowJson)
        with connect(database_path) as connection:
            snapshot = connection.execute("SELECT * FROM video_prompt_snapshots WHERE job_id=?", (job['id'],)).fetchone()
        if snapshot:
            source = json.loads(snapshot['payload'])
            original = json.loads(job['reference_assets'])
            expected_images = source.get("imageDigests", {})
            if expected_images:
                actual = video_image_digests(job["project_id"], [
                    VideoProductionPlanItem.model_validate(item) for item in source["items"]])
                if actual != expected_images:
                    raise HTTPException(409, "入队后参考图发生变化，已停止生成。")
            full = [ref for ref in original if ref.get('role')=='continuity'] + references_from_items(source['items'])
            references = fit_h3_references(full,reference_capacity(workflow_template))
            if references != original:
                with connect(database_path) as connection:
                    connection.execute('UPDATE video_generation_jobs SET reference_assets=?,prompt=?,updated_at=? WHERE id=?',(json.dumps(references,ensure_ascii=False),'参考图已完整重绑，等待重新编译',utc_now(),job['id']))
                    source['referenceAudit'] = reference_audit(full,references)
                    connection.execute("UPDATE video_prompt_snapshots SET status='pending',payload=? WHERE job_id=?",(json.dumps(source,ensure_ascii=False),job['id']))
                    job=connection.execute('SELECT * FROM video_generation_jobs WHERE id=?',(job['id'],)).fetchone()
                    snapshot=connection.execute('SELECT * FROM video_prompt_snapshots WHERE job_id=?',(job['id'],)).fetchone()
        workflow_template = expand_reference_workflow(workflow_template,len(json.loads(job['reference_assets'])))
        if snapshot and snapshot['status'] == 'pending':
            source = json.loads(snapshot['payload'])
            compiled = generate_h3_reference_prompt(
                [VideoProductionPlanItem.model_validate(item) for item in source['items']],
                json.loads(job['reference_assets']), job['seconds'],
                AssetStandardSettings.model_validate(source['standard']), job['id'],
                user_template=source.get('promptTemplate',{}).get('content',USER_LIVE_ACTION_TEMPLATE),
                asset_contracts=source.get('assetContracts',{}),
            )
            with connect(database_path) as connection:
                connection.execute("UPDATE video_generation_jobs SET prompt=?,updated_at=? WHERE id=?", (compiled,utc_now(),job['id']))
                connection.execute("UPDATE video_prompt_snapshots SET status='compiled' WHERE job_id=?", (job['id'],))
                job = connection.execute('SELECT * FROM video_generation_jobs WHERE id=?', (job['id'],)).fetchone()
        if snapshot:
            frozen = json.loads(snapshot['payload'])
            entries = [entry for item in frozen['items']
                       for entry in h3_dialogue_contract_entries(h3_exact_dialogue_contract(item['prompt']))]
            try:
                validate_speech_execution(job['prompt'], entries, json.loads(job['reference_assets']))
            except ValueError as error:
                raise HTTPException(409, str(error)) from error
        placeholders = comfyui_workflow_placeholders(workflow_template)
        reference_indexes = sorted(
            int(name.rsplit("_", 1)[-1])
            for name in placeholders
            if re.fullmatch(r"reference_[1-9][0-9]*", name)
        )
        references = json.loads(job["reference_assets"])
        if reference_indexes and reference_indexes[-1] > len(references):
            raise HTTPException(
                status_code=409,
                detail=(
                    f"H3 工作流需要 {reference_indexes[-1]} 张参考图，"
                    f"当前任务只有 {len(references)} 张"
                ),
            )
        replacements: dict[str, object] = {
            "prompt": job["prompt"],
            "seconds": job["seconds"],
            "width": 1280 if job["aspect_ratio"] == "16:9" else 720,
            "height": 720 if job["aspect_ratio"] == "16:9" else 1280,
            "seed": int(UUID(job["id"])) % 2_147_483_647,
        }
        for reference_index in reference_indexes:
            reference = references[reference_index - 1]
            if reference.get("role") == "identity":
                image_path = asset_identity_master_file_path(
                    job["project_id"],
                    str(reference["assetId"]),
                    str(reference["imageId"]),
                )
            elif reference.get("role") == "continuity":
                image_path = (
                    resolved_data_dir
                    / "generated"
                    / job["project_id"]
                    / "videos"
                    / f"{reference['sourceJobId']}-last-frame.png"
                )
                if not project_media.size(image_path, resolved_data_dir / "generated" / job["project_id"]):
                    image_path = None
            else:
                image_path = asset_reference_file_path(
                    job["project_id"],
                    str(reference["assetId"]),
                    str(reference["imageId"]),
                )
            if image_path is None:
                raise HTTPException(
                    status_code=409,
                    detail=f"{reference['name']} 的参考图文件不存在",
                )
            content_type = {
                ".png": "image/png",
                ".jpg": "image/jpeg",
                ".jpeg": "image/jpeg",
                ".webp": "image/webp",
            }.get(image_path.suffix.lower(), "application/octet-stream")
            upload_name = (
                f"mingyan-{job['id']}-{reference_index}{image_path.suffix.lower()}"
            )
            raw_image = image_path.read_bytes()
            expected = expected_images.get(reference["logicalId"])
            if expected and hashlib.sha256(raw_image).hexdigest() != expected:
                raise HTTPException(409, "入队后参考图发生变化，已停止生成。")
            uploaded = client.post(
                f"{settings.baseUrl}/upload/image",
                data={"type": "input", "overwrite": "true"},
                files={
                    "image": (
                        upload_name,
                        raw_image,
                        content_type,
                    )
                },
            )
            if not uploaded.is_success:
                raise HTTPException(
                    status_code=502,
                    detail=f"ComfyUI 上传第 {reference_index} 张参考图失败（HTTP {uploaded.status_code}）",
                )
            try:
                uploaded_payload = uploaded.json()
            except ValueError as error:
                raise HTTPException(
                    status_code=502, detail="ComfyUI 返回了无法识别的图片上传结果"
                ) from error
            saved_name = str(uploaded_payload.get("name") or "")
            if not saved_name:
                raise HTTPException(status_code=502, detail="ComfyUI 未返回图片文件名")
            subfolder = str(uploaded_payload.get("subfolder") or "")
            replacements[f"reference_{reference_index}"] = (
                f"{subfolder}/{saved_name}" if subfolder else saved_name
            )

        return render_comfyui_workflow(workflow_template, replacements)

    def process_comfyui_video_job(job: sqlite3.Row) -> None:
        provider_task_id = job["provider_task_id"]
        recoverable = bool(provider_task_id)
        temporary_path: Path | None = None
        continuity_warning = ""
        try:
            # Queue acknowledgement never waits for paid text compilation.
            # Save a successful compilation before uploading or calling /prompt;
            # polling/recovery of an existing provider ID never recompiles it.
            if not provider_task_id:
                with connect(database_path) as connection:
                    reused_jobs(connection,job['project_id'],job['batch_id'],resolved_data_dir,check_hash=True)
            settings = configured_comfyui_video_settings()
            with httpx.Client(
                transport=model_transport,
                verify=not settings.allowInsecureTls,
                timeout=httpx.Timeout(120, connect=30),
                follow_redirects=True,
            ) as client:
                if not provider_task_id:
                    workflow = prepare_comfyui_workflow(job, settings, client)
                    with connect(database_path) as connection:
                        reused_jobs(connection,job['project_id'],job['batch_id'],resolved_data_dir,check_hash=True)
                    created = client.post(
                        f"{settings.baseUrl}/prompt",
                        json={
                            "prompt": workflow,
                            "client_id": str(uuid4()),
                        },
                    )
                    if not created.is_success:
                        raise HTTPException(
                            status_code=502,
                            detail=video_response_detail(
                                created,
                                f"ComfyUI 提交 H3 工作流失败（HTTP {created.status_code}）",
                            ),
                        )
                    try:
                        created_payload = created.json()
                    except ValueError as error:
                        raise HTTPException(
                            status_code=502, detail="ComfyUI 返回了无法识别的任务数据"
                        ) from error
                    node_errors = created_payload.get("node_errors")
                    if isinstance(node_errors, dict) and node_errors:
                        details: list[str] = []
                        for node_error in node_errors.values():
                            if not isinstance(node_error, dict):
                                continue
                            for item in node_error.get("errors", []):
                                if isinstance(item, dict):
                                    detail = item.get("details") or item.get("message")
                                    if detail:
                                        details.append(str(detail))
                        summary = "；".join(details[:3]) or "请检查节点输入与模型文件"
                        raise HTTPException(
                            status_code=502,
                            detail=f"ComfyUI 工作流校验失败：{summary}",
                        )
                    provider_task_id = str(created_payload.get("prompt_id") or "")
                    if not provider_task_id:
                        raise HTTPException(status_code=502, detail="ComfyUI 未返回 prompt_id")
                    recoverable = True
                    with connect(database_path) as connection:
                        connection.execute(
                            """
                            UPDATE video_generation_jobs
                            SET provider_task_id = ?, updated_at = ?
                            WHERE id = ?
                            """,
                            (provider_task_id, utc_now(), job["id"]),
                        )

                deadline = time.monotonic() + 60 * 60
                video_output: dict[str, str] | None = None
                while time.monotonic() < deadline:
                    history_response = client.get(
                        f"{settings.baseUrl}/history/{provider_task_id}"
                    )
                    if not history_response.is_success:
                        raise HTTPException(
                            status_code=502,
                            detail=f"ComfyUI 任务查询失败（HTTP {history_response.status_code}）",
                        )
                    try:
                        history = history_response.json()
                    except ValueError as error:
                        raise HTTPException(status_code=502, detail="ComfyUI 任务状态无法识别") from error
                    history_item = history.get(provider_task_id) if isinstance(history, dict) else None
                    if isinstance(history_item, dict):
                        video_output = comfyui_video_output(history_item)
                        if video_output:
                            break
                        status = history_item.get("status")
                        history_error = comfyui_history_error(status)
                        if history_error:
                            recoverable = False
                            raise HTTPException(status_code=502, detail=history_error)
                        if isinstance(status, dict) and status.get("completed"):
                            recoverable = False
                            raise HTTPException(
                                status_code=502,
                                detail="H3 工作流已结束，但没有找到 MP4 输出；请检查 SaveVideo 输出节点",
                            )
                    time.sleep(5)
                else:
                    raise HTTPException(status_code=504, detail="H3 云端任务等待超时，可稍后恢复查询")

                video_dir = resolved_data_dir / "generated" / job["project_id"] / "videos"
                ensure_media_dir(video_dir)
                video_path = video_dir / f"{job['id']}.mp4"
                temporary_path = video_dir / f".{job['id']}.{uuid4()}.tmp"
                downloaded = client.get(
                    f"{settings.baseUrl}/view",
                    params=video_output,
                )
                if not downloaded.is_success:
                    raise HTTPException(
                        status_code=502,
                        detail=f"H3 生成成功，但下载成品失败（HTTP {downloaded.status_code}）",
                    )
                if not downloaded.content:
                    raise HTTPException(status_code=502, detail="ComfyUI 返回了空视频文件")
                if len(downloaded.content) > 2 * 1024 * 1024 * 1024:
                    raise HTTPException(status_code=502, detail="视频成品超过 2GB 安全限制")
                temporary_path.write_bytes(downloaded.content)
                temporary_path.replace(video_path)
                temporary_path = None
                try:
                    extract_video_terminal_frame(
                        video_path,
                        video_dir / f"{job['id']}-last-frame.png",
                    )
                except RuntimeError as error:
                    continuity_warning = f"成片已完成，但终帧提取失败：{error}"

            now = utc_now()
            result_url = f"/api/projects/{job['project_id']}/videos/{job['id']}/content"
            with connect(database_path) as connection:
                connection.execute(
                    """
                    UPDATE video_generation_jobs
                    SET status = 'completed', provider_task_id = ?, result_url = ?,
                        cost = NULL, error = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (provider_task_id, result_url, continuity_warning, now, job["id"]),
                )
        except (
            HTTPException,
            httpx.RequestError,
            sqlite3.Error,
            OSError,
            RuntimeError,
            ValueError,
            KeyError,
        ) as error:
            if temporary_path is not None:
                temporary_path.unlink(missing_ok=True)
            if isinstance(error, HTTPException):
                message = str(error.detail)
            elif isinstance(error, httpx.RequestError):
                message = f"ComfyUI 连接中断：{type(error).__name__}"
            else:
                message = str(error) or type(error).__name__
            status = "interrupted" if recoverable else "failed"
            with connect(database_path) as connection:
                connection.execute(
                    """
                    UPDATE video_generation_jobs
                    SET status = ?, provider_task_id = ?, error = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (status, provider_task_id, message, utc_now(), job["id"]),
                )

    def video_job_reference_files(
        job: sqlite3.Row,
    ) -> tuple[list[dict], dict[str, Path]]:
        references = json.loads(job["reference_assets"])
        files: dict[str, Path] = {}
        for reference in references:
            logical_id = str(reference["logicalId"])
            if reference.get("role") == "director":
                image_path = director.checked_audio(resolved_data_dir, job["project_id"], reference["imageId"])
            elif reference.get("role") == "prepared":
                image_path = prepared_film.resolve(resolved_data_dir / "generated" / job["project_id"] / "prepared", {"key":logical_id})
            elif reference.get("role") == "identity":
                image_path = asset_identity_master_file_path(
                    job["project_id"],
                    str(reference["assetId"]),
                    str(reference["imageId"]),
                )
            else:
                image_path = asset_reference_file_path(
                    job["project_id"],
                    str(reference["assetId"]),
                    str(reference["imageId"]),
                )
            if image_path is None:
                raise HTTPException(
                    status_code=409,
                    detail=f"{reference['name']} 的主参考图文件不存在",
                )
            if reference.get("localSha256"):
                try:
                    if project_media.checksum(image_path) != reference["localSha256"]:
                        raise ValueError()
                except (OSError, ValueError) as exc:
                    raise HTTPException(409, "入队后参考图发生变化，已停止生成。") from exc
            files[logical_id] = image_path
        return references, files

    def process_video_job(
        job_id: str, shared_reference_urls: dict[str, str] | None = None,
        api_client: httpx.Client | None = None, batch_credentials=None, reference_gateway=None,
    ) -> None:
        with video_db_lock, connect(database_path) as connection:
            job = connection.execute(
                "SELECT * FROM video_generation_jobs WHERE id = ?", (job_id,)
            ).fetchone()
        if job is None or job["status"] != "running":
            return
        if job["backend"] == "comfyui":
            process_comfyui_video_job(job)
            sync_service.mark_dirty()
            return

        provider_task_id = job["provider_task_id"]
        recoverable = bool(provider_task_id)
        submission_started = None
        tunnel_started = False
        temporary_path: Path | None = None
        try:
            settings, api_key = batch_credentials or video_model_credentials()
            with video_db_lock, connect(database_path) as db:
                metered = db.execute('SELECT * FROM api_video_requests WHERE job_id=?', (job_id,)).fetchone()
            if metered:
                profile = happywan.Profile.model_validate_json(metered['profile'])
                if profile.baseUrl != settings.baseUrl or profile.model != settings.model:
                    raise HTTPException(409, '视频服务配置已变化，请联系管理员恢复本批原服务及模型后继续。')
                if not provider_task_id and metered['pending']:
                    raise HTTPException(409, '提交结果未知，已阻止重复扣费，请核对服务商订单')
            api_root = settings.baseUrl.rstrip("/")
            headers = {"Authorization": f"Bearer {api_key}"}
            status_payload: dict = {}
            if api_client is None:
                raise RuntimeError("视频 API 批次未建立连接")
            client = api_client
            if not provider_task_id:
                references, files = video_job_reference_files(job)
                reference_urls = shared_reference_urls
                if not files:
                    reference_urls = {}
                if reference_urls is None and use_library():
                    raise HTTPException(409, "素材库尚未核验，未提交")
                if reference_urls is None:
                    reference_urls = asset_tunnel.start(job["project_id"], files)
                    tunnel_started = True
                    asset_tunnel.verify_urls(reference_urls)
                ordered_urls = [
                    reference_urls[str(reference["logicalId"])]
                    for reference in references if reference.get("kind") != "audio"
                ]
                audio_urls = [reference_urls[str(r["logicalId"])] for r in references if r.get("kind")=="audio"]
                if metered:
                    delivery.validate_prompt(job["prompt"],len(ordered_urls),len(audio_urls))
                reference_fields=providers.fields(providers.policy(resolved_data_dir,settings.baseUrl),
                                                  job["aspect_ratio"],ordered_urls,[],audio_urls)
                reference_guide_parts: list[str] = []
                for index, reference in enumerate(references, start=1):
                    item_ids = reference.get("itemIds", [])
                    scope = f"（用于{'、'.join(item_ids)}）" if item_ids else ""
                    if reference.get("role") == "identity":
                        reference_guide_parts.append(
                            f"图{index}={reference['name']}·身份母版"
                            "（只锁定脸、骨相、年龄与人物身份，全片唯一）"
                        )
                    else:
                        reference_guide_parts.append(
                            f"图{index}={reference['name']}·镜头状态{scope}"
                        )
                reference_guide = "；".join(reference_guide_parts)
                if metered:
                    with video_db_lock, connect(database_path) as db:
                        db.execute("BEGIN IMMEDIATE")
                        require_video_batch_unheld(db, job["project_id"], job["batch_id"])
                        production.require_current(db, job["project_id"], job["batch_id"])
                        if not db.execute("UPDATE api_video_requests SET pending=1 WHERE job_id=? AND pending=0", (job_id,)).rowcount:
                            raise HTTPException(409, '提交结果未知，请核对服务商订单')
                    submission_started = time.monotonic()
                # Some video services fetch the images before returning a task ID.
                # Keep the batch gateway alive during that wait. Do not replay POST.
                created = client.post(
                    f"{api_root}/videos", follow_redirects=False,
                    timeout=httpx.Timeout(60, read=VIDEO_RECEIPT_WAIT_SECONDS if metered else 60, connect=30, pool=300),
                    headers={**headers, "Content-Type": "application/json"},
                    json={
                        "model": job["model"],
                        "prompt": job["prompt"] if metered else (
                            f"【参考图顺序锁定】{reference_guide}。"
                            "人物身份以身份母版为最高优先级；服装、发型、身体状态与情绪只读取对应镜头状态图；"
                            "场景以对应场景参考图为准；"
                            "同名人物跨镜头组必须保持同一身份，仅允许服装、发型、"
                            "身体状态和情绪变化。\n\n"
                            f"{job['prompt']}"
                        ),
                        "seconds": job["seconds"] if metered else str(job["seconds"]),
                        "size": (
                            "1280x720"
                            if job["aspect_ratio"] == "16:9"
                            else "720x1280"
                        ),
                        **reference_fields,
                    },
                )
                if metered and 400 <= created.status_code < 500 and created.status_code not in (408, 409):
                    with video_db_lock, connect(database_path) as db:
                        db.execute("UPDATE api_video_requests SET pending=0 WHERE job_id=?", (job_id,))
                if not created.is_success:
                    raise HTTPException(
                        status_code=502,
                        detail=video_response_detail(
                            created,
                            f"视频服务创建任务失败（HTTP {created.status_code}）",
                        ),
                    )
                try:
                    created_payload = created.json()
                    if not isinstance(created_payload, dict):
                        raise ValueError("非对象回执")
                except ValueError as error:
                    raise HTTPException(
                        status_code=502, detail="视频服务返回了无法识别的任务数据"
                    ) from error
                provider_task_id = production.receipt(
                    created_payload.get("id")
                    or created_payload.get("task_id")
                    or ""
                )
                if not provider_task_id:
                    raise HTTPException(status_code=502, detail="视频服务没有返回任务编号")
                recoverable = True
                with video_db_lock, connect(database_path) as connection:
                    connection.execute("UPDATE api_video_requests SET pending=0 WHERE job_id=?", (job_id,))
                    connection.execute(
                        """
                        UPDATE video_generation_jobs
                        SET provider_task_id = ?, updated_at = ?
                        WHERE id = ?
                        """,
                        (provider_task_id, utc_now(), job_id),
                    )

            # Long renders can outlive a single polling window. Extend only
            # the existing receipt's GET loop, never enter the creation path.
            window = 45 * 60
            deadline = time.monotonic() + window
            windows_left = 2 if metered and provider_task_id else 0
            transient_errors = 0
            while True:
                if time.monotonic() >= deadline:
                    if not windows_left:
                        raise HTTPException(status_code=504, detail="视频任务等待超时，可稍后恢复查询")
                    windows_left -= 1
                    deadline = time.monotonic() + window
                try:
                    status_response = client.get(
                        f"{api_root}/videos/{provider_task_id}", headers=headers,
                        timeout=httpx.Timeout(
                            60, connect=30, pool=300,
                            read=max(1, min(VIDEO_POLL_READ_SECONDS, deadline - time.monotonic())) if metered else 60,
                        ),
                    )
                except httpx.TransportError:
                    if not metered or transient_errors >= 3:
                        raise
                    transient_errors += 1
                    time.sleep(5 * transient_errors)
                    continue
                if metered and status_response.status_code in (408, 429, 500, 502, 503, 504) and transient_errors < 3:
                    transient_errors += 1
                    time.sleep(5 * transient_errors)
                    continue
                transient_errors = 0
                if not status_response.is_success:
                    raise HTTPException(
                        status_code=502,
                        detail=video_response_detail(
                            status_response,
                            f"视频任务查询失败（HTTP {status_response.status_code}）",
                        ),
                    )
                try:
                    status_payload = status_response.json()
                    if not isinstance(status_payload, dict):
                        raise ValueError("非对象状态")
                except ValueError as error:
                    raise HTTPException(
                        status_code=502, detail="视频任务状态无法识别"
                    ) from error
                state = str(
                    status_payload.get("status")
                    or status_payload.get("state")
                    or ""
                ).lower()
                if state == "completed":
                    break
                if state == "failed":
                    recoverable = False
                    failure = status_payload.get("error")
                    if isinstance(failure, dict):
                        failure = failure.get("message") or failure.get("code")
                    raise HTTPException(
                        status_code=502,
                        detail=str(
                            failure
                            or status_payload.get("fail_reason")
                            or "视频任务生成失败"
                        ),
                    )
                time.sleep(15 if metered and windows_left < 2 else 5)

            video_dir = resolved_data_dir / "generated" / job["project_id"] / "videos"
            ensure_media_dir(video_dir)
            video_path = video_dir / f"{job_id}.mp4"
            temporary_path = video_dir / f".{job_id}.{uuid4()}.tmp"
            production.download(client, f"{api_root}/videos/{provider_task_id}/content",
                                headers, temporary_path, metered=bool(metered))
            temporary_path.replace(video_path)
            temporary_path = None

            raw_cost = status_payload.get("cost")
            cost = float(raw_cost) if isinstance(raw_cost, (int, float)) else None
            now = utc_now()
            result_url = f"/api/projects/{job['project_id']}/videos/{job_id}/content"
            with video_db_lock, connect(database_path) as connection:
                connection.execute(
                    """
                    UPDATE video_generation_jobs
                    SET status = 'completed', provider_task_id = ?, result_url = ?,
                        cost = ?, error = '', updated_at = ?
                    WHERE id = ?
                    """,
                    (provider_task_id, result_url, cost, now, job_id),
                )
        except (
            HTTPException,
            httpx.RequestError,
            sqlite3.Error,
            OSError,
            RuntimeError,
            ValueError,
            KeyError,
        ) as error:
            if temporary_path is not None:
                temporary_path.unlink(missing_ok=True)
            if isinstance(error, HTTPException):
                message = str(error.detail)
            elif isinstance(error, httpx.RequestError):
                message = f"视频服务连接中断：{type(error).__name__}"
            else:
                message = str(error) or type(error).__name__
            if tunnel_started and "参考素材" in message:
                message = (
                    f"{message}（临时素材网关成功命中 "
                    f"{asset_tunnel.served_request_count()} 次）"
                )
            uncertain = False
            if not provider_task_id:
                with video_db_lock, connect(database_path) as db:
                    if db.execute("SELECT 1 FROM api_video_requests WHERE job_id=? AND pending=1", (job_id,)).fetchone():
                        uncertain = True
                        message = "提交结果未知，已阻止重复扣费，请核对服务商订单"
            # If the receipt was lost, keep only this batch's existing links alive
            # for the remainder of the same window. Never submit the request twice.
            if uncertain and submission_started is not None and shared_reference_urls and not use_library():
                until = submission_started + VIDEO_RECEIPT_WAIT_SECONDS
                if time.monotonic() < until:
                    with video_db_lock, connect(database_path) as db:
                        db.execute("UPDATE video_generation_jobs SET error=?,updated_at=? WHERE id=?",
                                   (f"未收到任务编号，参考图从提交起最多保留 {VIDEO_RECEIPT_WAIT_SECONDS // 60} 分钟，期间不会重复提交", utc_now(), job_id))
                while (remaining := until - time.monotonic()) > 0:
                    connection_status = (reference_gateway or asset_tunnel).status()
                    if not connection_status.running or connection_status.project_id != job["project_id"]:
                        break
                    time.sleep(min(10, remaining))
            status = "interrupted" if recoverable else "failed"
            with video_db_lock, connect(database_path) as connection:
                connection.execute(
                    """
                    UPDATE video_generation_jobs
                    SET status = ?, provider_task_id = ?, error = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (status, provider_task_id, message, utc_now(), job_id),
                )
        finally:
            if tunnel_started:
                asset_tunnel.stop()

    def process_video_batch(batch_id: str, *, gateway=None) -> None:
        with batch_guard:
            if batch_id in active_video_batches:
                return
            active_video_batches.add(batch_id)
        try:
            with connect(database_path) as connection:
                batch = connection.execute(
                    """
                    SELECT backend, project_id FROM video_generation_jobs
                    WHERE batch_id = ? ORDER BY created_at, rowid LIMIT 1
                    """,
                    (batch_id,),
                ).fetchone()
            if batch is None:
                return
            if batch["backend"] == "comfyui":
                while True:
                    with connect(database_path) as connection:
                        if connection.execute('SELECT 1 FROM video_batch_holds WHERE batch_id=?',(batch_id,)).fetchone():
                            connection.execute("UPDATE video_generation_jobs SET status='interrupted',error='人物一致性核验中，原队列暂停',updated_at=? WHERE batch_id=? AND status='queued'",(utc_now(),batch_id))
                            return
                        queued = connection.execute(
                            """
                            SELECT id FROM video_generation_jobs
                            WHERE batch_id = ? AND status = 'queued'
                            ORDER BY created_at, rowid LIMIT 1
                            """,
                            (batch_id,),
                        ).fetchone()
                        if queued is None:
                            return
                        claimed = connection.execute(
                            """
                            UPDATE video_generation_jobs
                            SET status = 'running', error = '', updated_at = ?
                            WHERE id = ? AND status = 'queued'
                            """,
                            (utc_now(), queued["id"]),
                        )
                    if not claimed.rowcount:
                        continue
                    process_video_job(queued["id"])
                    with connect(database_path) as connection:
                        saved = connection.execute(
                            "SELECT status FROM video_generation_jobs WHERE id = ?",
                            (queued["id"],),
                        ).fetchone()
                        if saved is not None and saved["status"] != "completed":
                            connection.execute(
                                """
                                UPDATE video_generation_jobs
                                SET status = 'interrupted',
                                    error = '前序镜头组未完成，已自动暂停连续批量队列',
                                    updated_at = ?
                                WHERE batch_id = ? AND status = 'queued'
                                """,
                                (utc_now(), batch_id),
                            )
                            return

            with api_batch_lock:
                dispatch_api_batch(batch_id, batch, gateway)
        finally:
            with batch_guard:
                active_video_batches.discard(batch_id)
            finish_automatic_exports(batch_id)

    def dispatch_api_batch(batch_id, batch, gateway):
        concurrency = max(1, min(MAX_VIDEO_CONCURRENCY, video_model_settings().concurrency))
        while True:
            claimed_ids: list[str] = []
            with connect(database_path) as connection:
                if connection.execute("SELECT 1 FROM video_batch_holds WHERE batch_id=?", (batch_id,)).fetchone():
                    connection.execute("""UPDATE video_generation_jobs SET status='interrupted',
                        error='本批因质量核验暂停' WHERE batch_id=? AND status='queued'""", (batch_id,))
                    return
                queued = connection.execute(
                    """
                    SELECT id FROM video_generation_jobs
                    WHERE batch_id = ? AND status = 'queued'
                    ORDER BY created_at, rowid LIMIT ?
                    """,
                    (batch_id, concurrency),
                ).fetchall()
                if not queued:
                    return
                for row in queued:
                    claimed = connection.execute(
                        """
                        UPDATE video_generation_jobs
                        SET status = 'running', error = '', updated_at = ?
                        WHERE id = ? AND status = 'queued'
                        """,
                        (utc_now(), row["id"]),
                    )
                    if claimed.rowcount:
                        claimed_ids.append(row["id"])
            if not claimed_ids:
                return

            delivery_stack = ExitStack()
            shared_reference_urls: dict[str, str] | None = None
            tunnel_started = False
            base = None
            try:
                files: dict[str, Path] = {}
                with connect(database_path) as connection:
                    jobs = connection.execute(
                        """
                        SELECT * FROM video_generation_jobs
                        WHERE id IN ({})
                        """.format(",".join("?" for _ in claimed_ids)),
                        claimed_ids,
                    ).fetchall()
                for job in jobs:
                    if job["provider_task_id"]:
                        continue
                    _, job_files = video_job_reference_files(job)
                    for slot,path in job_files.items():
                        if slot in files and files[slot]!=path and project_media.checksum(files[slot])!=project_media.checksum(path):
                            raise RuntimeError("同一参考编号对应了不同的文件，未提交视频。")
                        files[slot]=path
                if files:
                    def report(message, delay):
                        with connect(database_path) as db:
                            require_video_batch_unheld(db, batch["project_id"], batch_id)
                            production.require_current(db, batch["project_id"], batch_id)
                            db.execute("UPDATE production_batches SET message=?,retry_at=? WHERE batch_id=?",
                                       (message, int(production.time())+delay if delay else 0, batch_id))
                    if use_library():
                        report("正在核对本组参考素材", 0)
                        with connect(database_path) as db:
                            row = db.execute("SELECT base_url FROM model_settings WHERE kind='video'").fetchone()
                        base = row[0] if row else ""
                        if providers.automatic(resolved_data_dir,base):
                            shared_reference_urls=delivery_stack.enter_context(delivery.deliver(
                                resolved_data_dir,batch["project_id"],files,transport=model_transport,report=report))
                        else:
                            shared_reference_urls = hosted_assets.resolve(
                                resolved_data_dir, batch["project_id"], base, files, transport=model_transport,
                                originals=lambda missing, ids: reusable_images(batch["project_id"], missing, ids))
                        if not shared_reference_urls:
                            raise RuntimeError("素材库设置发生变化，未提交")
                        report("", 0)
                    else:
                        tunnel_started = gateway is None
                        shared_reference_urls = production.prepare_gateway(
                            gateway or asset_tunnel, batch["project_id"], files, report, publish=gateway is not None)
                batch_credentials = video_model_credentials()
                if files and (base is not None or use_library()) and batch_credentials[0].baseUrl != base:
                    raise HTTPException(409, "视频服务已变更，本组未提交")
                with httpx.Client(
                    transport=model_transport, timeout=httpx.Timeout(60, connect=30, pool=300),
                    limits=httpx.Limits(max_connections=32, max_keepalive_connections=16),
                    follow_redirects=True,
                ) as client, ThreadPoolExecutor(max_workers=len(claimed_ids)) as executor:
                    futures = [
                        executor.submit(
                            process_video_job, job_id, shared_reference_urls, client, batch_credentials, gateway or asset_tunnel
                        )
                        for job_id in claimed_ids
                    ]
                    for future in futures:
                        future.result()
            except (
                HTTPException,
                OSError,
                RuntimeError,
                KeyError,
                ValueError,
            ) as error:
                message = str(error.detail) if isinstance(error, HTTPException) else str(error)
                with connect(database_path) as connection:
                    connection.execute(
                        """
                        UPDATE video_generation_jobs
                        SET status = 'interrupted', error = ?, updated_at = ?
                        WHERE id IN ({}) AND status = 'running'
                        """.format(",".join("?" for _ in claimed_ids)),
                        [message, utc_now(), *claimed_ids],
                    )
            finally:
                with connect(database_path) as db:
                    db.execute("UPDATE production_batches SET message='',retry_at=0 WHERE batch_id=? AND message!=''", (batch_id,))
                delivery_stack.close()
                if tunnel_started:
                    asset_tunnel.stop()
                sync_service.mark_dirty()
            with connect(database_path) as connection:
                interrupted = connection.execute(
                    """
                    SELECT id FROM video_generation_jobs
                    WHERE id IN ({}) AND status = 'interrupted'
                    LIMIT 1
                    """.format(",".join("?" for _ in claimed_ids)),
                    claimed_ids,
                ).fetchone()
            if interrupted is not None:
                with connect(database_path) as db:
                    db.execute("""UPDATE video_generation_jobs SET status='interrupted',
                        error='前序任务中断，本组尚未提交' WHERE batch_id=? AND status='queued'""", (batch_id,))
                return

    @application.get("/api/settings/text-model", response_model=TextModelSettingsOut)
    def get_text_model_settings() -> TextModelSettingsOut:
        return text_model_settings()

    @application.put("/api/settings/text-model", response_model=TextModelSettingsOut)
    def update_text_model_settings(
        payload: TextModelSettingsUpdate,
    ) -> TextModelSettingsOut:
        save_model("text", payload)
        return text_model_settings()

    @application.post(
        "/api/settings/text-model/test", response_model=TextModelConnectionOut
    )
    def test_text_model_connection() -> TextModelConnectionOut:
        retry_credential_access('text-model-api-key')
        settings, api_key = text_model_credentials()

        models_url = (
            f"{settings.baseUrl}/models"
            if settings.baseUrl.endswith("/v1")
            else f"{settings.baseUrl}/v1/models"
        )
        started_at = time.perf_counter()
        try:
            with httpx.Client(transport=model_transport, timeout=15, follow_redirects=True) as client:
                response = client.get(
                    models_url, headers={"Authorization": f"Bearer {api_key}"}
                )
        except httpx.RequestError as error:
            raise HTTPException(
                status_code=502, detail=f"无法连接模型服务：{type(error).__name__}"
            ) from error

        latency_ms = round((time.perf_counter() - started_at) * 1000)
        if response.status_code in {401, 403}:
            raise HTTPException(status_code=502, detail="模型服务拒绝鉴权，请检查 API 密钥")
        if not response.is_success:
            raise HTTPException(
                status_code=502,
                detail=f"模型服务返回 HTTP {response.status_code}，请检查接口地址",
            )
        try:
            model_ids = {
                item.get("id")
                for item in response.json().get("data", [])
                if isinstance(item, dict)
            }
        except (TypeError, ValueError) as error:
            raise HTTPException(status_code=502, detail="模型服务返回了无法识别的数据") from error
        if settings.model not in model_ids:
            raise HTTPException(
                status_code=502,
                detail=f"连接成功，但模型列表中没有 {settings.model}",
            )
        availability = text_channel_availability(refresh=True)
        if availability.get('available') is False:
            raise HTTPException(502, availability['message'])
        return TextModelConnectionOut(
            connected=True,
            model=settings.model,
            latencyMs=latency_ms,
            message="鉴权成功；" + (availability['message'] if availability.get('supported') else "模型已列出，服务商未提供免费渠道预检。"),
        )

    @application.get("/api/settings/image-model", response_model=ImageModelSettingsOut)
    def get_image_model_settings() -> ImageModelSettingsOut:
        return image_model_settings()

    @application.put("/api/settings/image-model", response_model=ImageModelSettingsOut)
    def update_image_model_settings(
        payload: ImageModelSettingsUpdate,
    ) -> ImageModelSettingsOut:
        save_model("image", payload)
        return image_model_settings()

    @application.post(
        "/api/settings/image-model/test", response_model=TextModelConnectionOut
    )
    def test_image_model_connection() -> TextModelConnectionOut:
        retry_credential_access('image-model-api-key')
        settings, api_key = image_model_credentials()
        return inspect_image_channel(settings, api_key, strict=True)

    def inspect_image_channel(settings, api_key, *, strict=False):
        root = settings.baseUrl if settings.baseUrl.endswith("/v1") else settings.baseUrl + "/v1"
        started = time.perf_counter()
        try:
            with httpx.Client(transport=model_transport, timeout=15, follow_redirects=False) as client:
                response = client.get(root + "/models", headers={"Authorization": f"Bearer {api_key}"})
        except httpx.RequestError as exc:
            raise HTTPException(502, "图像服务连接失败，请检查网络和接口地址。未发出生图请求。") from exc
        # Media-only servers may not implement the optional catalogue.
        if not strict and response.status_code in (404, 405):
            return None
        if not response.is_success:
            raise HTTPException(502, image_service_error("预检",response.status_code)+" 未发出生图请求。")
        try:
            models = response.json().get("data")
            if not isinstance(models, list):
                raise ValueError
        except (AttributeError, ValueError, TypeError) as exc:
            raise HTTPException(502,"无法识别图像模型列表，请检查接口地址。未发出生图请求。") from exc
        if not any(isinstance(item, dict) and item.get("id")==settings.model for item in models):
            raise HTTPException(502,"模型列表中没有当前图像模型，请核对模型 ID 和账号分组。未发出生图请求。")
        return TextModelConnectionOut(connected=True,model=settings.model,
            latencyMs=round((time.perf_counter()-started)*1000),
            message="已连接，列表包含所选模型（未生成图片）。请先试生成一张，确认生图权限。")

    def check_image_batch():
        settings, key = image_model_credentials()
        inspect_image_channel(settings, key)
        if image_model_settings().updatedAt != settings.updatedAt:
            raise HTTPException(409, "图像配置已变化，请重新核对。未发出生图请求。")
        return settings

    @application.get("/api/settings/video-model", response_model=VideoModelSettingsOut)
    def get_video_model_settings() -> VideoModelSettingsOut:
        return video_model_settings()

    @application.put("/api/settings/video-model", response_model=VideoModelSettingsOut)
    def update_video_model_settings(
        payload: VideoModelSettingsUpdate,
    ) -> VideoModelSettingsOut:
        save_model("video", payload)
        return video_model_settings()

    @application.post(
        "/api/settings/video-model/test", response_model=TextModelConnectionOut
    )
    def test_video_model_connection() -> TextModelConnectionOut:
        retry_credential_access('video-model-api-key')
        settings, api_key = video_model_credentials()
        models_url = (
            f"{settings.baseUrl}/models"
            if settings.baseUrl.endswith("/v1")
            else f"{settings.baseUrl}/v1/models"
        )
        started_at = time.perf_counter()
        try:
            with httpx.Client(
                transport=model_transport, timeout=15, follow_redirects=True
            ) as client:
                response = client.get(
                    models_url, headers={"Authorization": f"Bearer {api_key}"}
                )
        except httpx.RequestError as error:
            raise HTTPException(
                status_code=502, detail=f"无法连接视频模型服务：{type(error).__name__}"
            ) from error

        latency_ms = round((time.perf_counter() - started_at) * 1000)
        if response.status_code in {401, 403}:
            raise HTTPException(status_code=502, detail="视频模型服务拒绝鉴权，请检查 API 密钥")
        if not response.is_success:
            raise HTTPException(
                status_code=502,
                detail=f"视频模型服务返回 HTTP {response.status_code}，请检查接口地址",
            )
        try:
            model_ids = {
                item.get("id")
                for item in response.json().get("data", [])
                if isinstance(item, dict)
            }
        except (TypeError, ValueError) as error:
            raise HTTPException(status_code=502, detail="视频模型服务返回了无法识别的数据") from error
        if settings.model not in model_ids:
            raise HTTPException(
                status_code=502,
                detail=f"鉴权成功，但模型列表中没有 {settings.model}",
            )
        return TextModelConnectionOut(
            connected=True,
            model=settings.model,
            latencyMs=latency_ms,
            message="鉴权成功，视频模型可用（未生成视频）",
        )

    @application.get(
        "/api/settings/comfyui-video", response_model=ComfyUIVideoSettingsOut
    )
    def get_comfyui_video_settings() -> ComfyUIVideoSettingsOut:
        return comfyui_video_settings()

    @application.put(
        "/api/settings/comfyui-video", response_model=ComfyUIVideoSettingsOut
    )
    def update_comfyui_video_settings(
        payload: ComfyUIVideoSettingsUpdate,
    ) -> ComfyUIVideoSettingsOut:
        now = utc_now()
        with sync_service.settings_lock, connect(database_path) as connection:
            connection.execute(
                """
                INSERT INTO comfyui_video_settings (
                    id, base_url, workflow_name, workflow_json,
                    allow_insecure_tls, updated_at
                ) VALUES (1, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    base_url = excluded.base_url,
                    workflow_name = excluded.workflow_name,
                    workflow_json = excluded.workflow_json,
                    allow_insecure_tls = excluded.allow_insecure_tls,
                    updated_at = excluded.updated_at
                """,
                (
                    payload.baseUrl,
                    payload.workflowName,
                    payload.workflowJson,
                    int(payload.allowInsecureTls),
                    now,
                ),
            )
        return comfyui_video_settings()

    def require_comfyui_connection(settings: ComfyUIVideoSettingsOut) -> int:
        started_at = time.perf_counter()
        try:
            with httpx.Client(
                transport=model_transport,
                verify=not settings.allowInsecureTls,
                timeout=15,
                follow_redirects=True,
            ) as client:
                response = client.get(f"{settings.baseUrl}/system_stats")
        except httpx.RequestError as error:
            raise HTTPException(
                status_code=502,
                detail=(
                    "云端 ComfyUI 当前不可用，请先启动云机并更新 6006 映射地址："
                    f"{type(error).__name__}"
                ),
            ) from error
        if not response.is_success:
            raise HTTPException(
                status_code=502,
                detail=(
                    f"云端 ComfyUI 当前不可用（HTTP {response.status_code}），"
                    "请先启动云机并更新 6006 映射地址"
                ),
            )
        try:
            payload = response.json()
        except ValueError as error:
            raise HTTPException(status_code=502, detail="云端地址不是可识别的 ComfyUI 服务") from error
        if not isinstance(payload, dict):
            raise HTTPException(status_code=502, detail="云端地址不是可识别的 ComfyUI 服务")
        return round((time.perf_counter() - started_at) * 1000)

    @application.post(
        "/api/settings/comfyui-video/test", response_model=TextModelConnectionOut
    )
    def test_comfyui_video_connection() -> TextModelConnectionOut:
        settings = configured_comfyui_video_settings()
        latency_ms = require_comfyui_connection(settings)
        return TextModelConnectionOut(
            connected=True,
            model=settings.model,
            latencyMs=latency_ms,
            message="ComfyUI 已连接，H3 工作流已就绪（未生成视频）",
        )

    @application.get(
        "/api/settings/video-backend", response_model=VideoBackendOut
    )
    def get_video_backend() -> VideoBackendOut:
        return video_backend_settings()

    @application.put(
        "/api/settings/video-backend", response_model=VideoBackendOut
    )
    def update_video_backend(payload: VideoBackendUpdate) -> VideoBackendOut:
        now = utc_now()
        with sync_service.settings_lock, connect(database_path) as connection:
            connection.execute(
                """
                INSERT INTO model_settings (kind, base_url, model, updated_at)
                VALUES ('video-backend', '', ?, ?)
                ON CONFLICT(kind) DO UPDATE SET
                    model = excluded.model,
                    updated_at = excluded.updated_at
                """,
                (payload.activeBackend, now),
            )
        return video_backend_settings()

    @application.get(
        "/api/settings/asset-tunnel", response_model=AssetTunnelStatusOut
    )
    def get_asset_tunnel_status() -> AssetTunnelStatusOut:
        return asset_tunnel_status()

    director.register(application, connect, database_path, resolved_data_dir)
    media_library.register(application, connect, database_path, resolved_data_dir,
                           asset_reference_file_path, asset_identity_master_file_path)
    project_cover.register(application, resolved_data_dir, database_path, connect)

    @application.get("/api/projects", response_model=list[ProjectOut])
    def list_projects() -> list[ProjectOut]:
        with connect(database_path) as connection:
            rows = connection.execute(
                """SELECT * FROM projects p WHERE NOT EXISTS
                   (SELECT 1 FROM project_trash t WHERE t.project_id=p.id)
                   ORDER BY updated_at DESC"""
            ).fetchall()
        return [row_to_project(row) for row in rows]

    @application.get("/api/project-trash", response_model=list[ProjectOut])
    def list_deleted_projects() -> list[ProjectOut]:
        with connect(database_path) as db:
            rows = db.execute(
                """SELECT p.* FROM projects p JOIN project_trash t ON t.project_id=p.id
                   ORDER BY t.deleted_at DESC"""
            ).fetchall()
        return [row_to_project(row) for row in rows]

    @application.delete("/api/projects/{project_id}", response_model=ProjectOut)
    def delete_project(project_id: str) -> ProjectOut:
        with connect(database_path) as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM projects WHERE id=?", (project_id,)).fetchone()
            if not row:
                raise HTTPException(404, "项目不存在")
            busy = db.execute(
                """SELECT 1 FROM asset_generation_jobs WHERE project_id=:pid AND status IN ('queued','running')
                   UNION ALL SELECT 1 FROM video_generation_jobs WHERE project_id=:pid AND status IN ('queued','running')
                   UNION ALL SELECT 1 FROM local_video_exports WHERE project_id=:pid AND status IN ('queued','running')
                   UNION ALL SELECT 1 FROM film_runs WHERE project_id=:pid AND json_extract(payload,'$.status')='running'
                   UNION ALL SELECT 1 FROM asset_automation_runs WHERE project_id=:pid
                        AND json_extract(payload,'$.status') IN ('preparing','generating')
                   LIMIT 1""", {"pid": project_id}
            ).fetchone()
            if busy:
                raise HTTPException(409, "项目有任务正在排队或执行，请等任务结束后再删除")
            pending = db.execute(
                """SELECT 1 FROM image_submission_guard WHERE project_id=:pid
                   UNION ALL SELECT 1 FROM api_video_requests r JOIN video_generation_jobs j ON j.id=r.job_id
                   WHERE j.project_id=:pid AND r.pending=1 LIMIT 1""", {"pid": project_id}
            ).fetchone()
            if pending:
                raise HTTPException(409, "项目有尚未确认的生成请求，请先核对任务记录")
            db.execute("INSERT INTO project_trash (project_id, deleted_at) VALUES (?, ?)",
                       (project_id, utc_now()))
        return row_to_project(row)

    @application.post("/api/project-trash/{project_id}/restore", response_model=ProjectOut)
    def restore_project(project_id: str) -> ProjectOut:
        with connect(database_path) as db:
            if not db.execute("DELETE FROM project_trash WHERE project_id=?", (project_id,)).rowcount:
                raise HTTPException(404, "回收站中没有此项目")
            row = db.execute("SELECT * FROM projects WHERE id=?", (project_id,)).fetchone()
        return row_to_project(row)

    @application.post("/api/projects", response_model=ProjectOut, status_code=201)
    def create_project(payload: ProjectCreate) -> ProjectOut:
        # The dialog keeps a random ID until it receives a definite response.
        # A lost response or parallel retry must never create another project.
        project_id = str(payload.creationId or uuid4())
        now = utc_now()
        description = payload.description.strip() or "AI 视频项目"
        with connect(database_path) as connection:
            connection.execute("BEGIN IMMEDIATE")
            if payload.creationId:
                previous = connection.execute("SELECT * FROM projects WHERE id=?", (project_id,)).fetchone()
                if previous:
                    if connection.execute("SELECT 1 FROM project_trash WHERE project_id=?", (project_id,)).fetchone():
                        raise HTTPException(409, "项目已在回收站，请先恢复项目。")
                    if previous["name"] != payload.name or previous["description"] != description:
                        raise HTTPException(409, "新建记录与已保存的项目信息不符，请核对项目列表。")
                    return row_to_project(previous)
            connection.execute(
                """
                INSERT INTO projects (id, name, description, stage, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (project_id, payload.name, description, "text", now, now),
            )
            row = connection.execute(
                "SELECT * FROM projects WHERE id = ?", (project_id,)
            ).fetchone()
        return row_to_project(row)

    @application.patch("/api/projects/{project_id}/stage", response_model=ProjectOut)
    def update_project_stage(project_id: str, payload: ProjectStageUpdate) -> ProjectOut:
        now = utc_now()
        with connect(database_path) as connection:
            if payload.stage in {"storyboard", "assets", "video"}:
                screenplay = connection.execute(
                    "SELECT * FROM project_screenplays WHERE project_id = ?",
                    (project_id,),
                ).fetchone()
                source = connection.execute(
                    "SELECT updated_at FROM project_sources WHERE project_id = ?",
                    (project_id,),
                ).fetchone()
                plan = connection.execute(
                    "SELECT updated_at FROM project_script_plans WHERE project_id = ?",
                    (project_id,),
                ).fetchone()
                if (
                    screenplay is None
                    or screenplay["status"] != "approved"
                    or source is None
                    or plan is None
                    or screenplay["source_updated_at"] != source["updated_at"]
                    or screenplay["plan_updated_at"] != plan["updated_at"]
                ):
                    raise HTTPException(
                        status_code=409,
                        detail="请先完成逐场剧本编辑并人工确认，再进入分镜阶段",
                    )
            result = connection.execute(
                "UPDATE projects SET stage = ?, updated_at = ? WHERE id = ?",
                (payload.stage, now, project_id),
            )
            if result.rowcount == 0:
                raise HTTPException(status_code=404, detail="项目不存在")
            row = connection.execute(
                "SELECT * FROM projects WHERE id = ?", (project_id,)
            ).fetchone()
        return row_to_project(row)

    @application.get("/api/projects/{project_id}/source-summary")
    def source_summary(project_id: str):
        # Do not serialize a whole novel every time the production view opens.
        with connect(database_path) as db:
            row = db.execute(
                "SELECT title, char_count AS charCount, updated_at AS updatedAt FROM project_sources WHERE project_id=?",
                (project_id,),
            ).fetchone()
        return dict(row) if row else None

    @application.get("/api/projects/{project_id}/source", response_model=SourceOut | None)
    def get_project_source(project_id: str) -> SourceOut | None:
        with connect(database_path) as connection:
            project = connection.execute(
                "SELECT id FROM projects WHERE id = ?", (project_id,)
            ).fetchone()
            if project is None:
                raise HTTPException(status_code=404, detail="项目不存在")
            row = connection.execute(
                "SELECT * FROM project_sources WHERE project_id = ?", (project_id,)
            ).fetchone()
        return row_to_source(row) if row else None

    @application.put("/api/projects/{project_id}/source", response_model=SourceOut)
    def save_project_source(project_id: str, payload: SourceUpsert) -> SourceOut:
        now = utc_now()
        char_count = len(payload.content)
        chapter_count = recognized_chapter_count(payload.content)
        with connect(database_path) as connection:
            connection.execute('BEGIN IMMEDIATE')
            project = connection.execute(
                "SELECT id FROM projects WHERE id = ?", (project_id,)
            ).fetchone()
            if project is None:
                raise HTTPException(status_code=404, detail="项目不存在")
            previous = connection.execute("SELECT * FROM project_sources WHERE project_id=?", (project_id,)).fetchone()
            if previous and previous["title"] == payload.title and previous["content"] == payload.content:
                return row_to_source(previous)
            if payload.expectedUpdatedAt is not None and payload.expectedUpdatedAt != (previous["updated_at"] if previous else ""):
                raise HTTPException(409, "原文已在其他窗口更新。当前输入仍保留，请复制修改内容后刷新核对。")
            if previous:
                retain_source(connection, project_id, previous)
            retain_source(connection, project_id, {"title": payload.title, "content": payload.content})
            connection.execute(
                """
                INSERT INTO project_sources (
                    project_id, title, content, char_count, chapter_count, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(project_id) DO UPDATE SET
                    title = excluded.title,
                    content = excluded.content,
                    char_count = excluded.char_count,
                    chapter_count = excluded.chapter_count,
                    updated_at = excluded.updated_at
                """,
                (project_id, payload.title, payload.content, char_count, chapter_count, now),
            )
            connection.execute(
                "UPDATE projects SET updated_at = ? WHERE id = ?", (now, project_id)
            )
            row = connection.execute(
                "SELECT * FROM project_sources WHERE project_id = ?", (project_id,)
            ).fetchone()
        return row_to_source(row)

    @application.get(
        "/api/projects/{project_id}/analysis", response_model=StoryAnalysisOut | None
    )
    def get_project_analysis(project_id: str) -> StoryAnalysisOut | None:
        with connect(database_path) as connection:
            project = connection.execute(
                "SELECT id FROM projects WHERE id = ?", (project_id,)
            ).fetchone()
            if project is None:
                raise HTTPException(status_code=404, detail="项目不存在")
            row = connection.execute(
                "SELECT * FROM project_analyses WHERE project_id = ?", (project_id,)
            ).fetchone()
        return row_to_analysis(row) if row else None

    @application.post(
        "/api/projects/{project_id}/analysis", response_model=StoryAnalysisOut
    )
    def analyze_project(project_id: str, payload: AnalysisRequest | None = None) -> StoryAnalysisOut:
        scope = payload or AnalysisRequest()
        with connect(database_path) as connection:
            source = connection.execute(
                "SELECT content, updated_at FROM project_sources WHERE project_id = ?", (project_id,)
            ).fetchone()
            if source is None:
                raise HTTPException(status_code=409, detail="请先保存小说原文")
            if scope.expectedSourceUpdatedAt is not None and scope.expectedSourceUpdatedAt != source["updated_at"]:
                raise HTTPException(409, "原文已更新，请刷新核对后再解析。")
            # Indexing a long book must not hold the SQLite write lock.
            try:
                result = analyze_story(source["content"], scope.startChapter, scope.chapterCount)
            except ValueError as error:
                raise HTTPException(422, str(error)) from error
            encoded = json.dumps(result, ensure_ascii=False)
            connection.execute("BEGIN IMMEDIATE")
            latest = connection.execute(
                "SELECT updated_at FROM project_sources WHERE project_id = ?", (project_id,)
            ).fetchone()
            if not latest or latest["updated_at"] != source["updated_at"]:
                raise HTTPException(409, "解析期间原文已更新，请刷新核对后再解析。")
            previous = connection.execute(
                "SELECT * FROM project_analyses WHERE project_id = ?", (project_id,)
            ).fetchone()
            if (previous and previous["engine"] == "local-v2"
                    and previous["source_updated_at"] == source["updated_at"]
                    and previous["payload"] == encoded):
                return row_to_analysis(previous)
            if (scope.expectedAnalysisUpdatedAt is not None
                    and scope.expectedAnalysisUpdatedAt != (previous["updated_at"] if previous else "")):
                raise HTTPException(409, "其他窗口已更改解析范围，请刷新核对后再解析。")
            now = utc_now()
            connection.execute(
                """
                INSERT INTO project_analyses (
                    project_id, engine, payload, source_updated_at, updated_at
                ) VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(project_id) DO UPDATE SET
                    engine = excluded.engine,
                    payload = excluded.payload,
                    source_updated_at = excluded.source_updated_at,
                    updated_at = excluded.updated_at
                """,
                (
                    project_id,
                    "local-v2",
                    encoded,
                    source["updated_at"],
                    now,
                ),
            )
            row = connection.execute(
                "SELECT * FROM project_analyses WHERE project_id = ?", (project_id,)
            ).fetchone()
        return row_to_analysis(row)

    @application.get(
        "/api/projects/{project_id}/script-plan", response_model=ScriptPlanOut | None
    )
    def get_script_plan(project_id: str) -> ScriptPlanOut | None:
        with connect(database_path) as connection:
            project = connection.execute(
                "SELECT id FROM projects WHERE id = ?", (project_id,)
            ).fetchone()
            if project is None:
                raise HTTPException(status_code=404, detail="项目不存在")
            row = connection.execute(
                "SELECT * FROM project_script_plans WHERE project_id = ?", (project_id,)
            ).fetchone()
        return row_to_script_plan(row) if row else None

    @application.post(
        "/api/projects/{project_id}/script-plan", response_model=ScriptPlanOut
    )
    def generate_script_plan(project_id: str) -> ScriptPlanOut:
        with connect(database_path) as connection:
            source = connection.execute(
                "SELECT * FROM project_sources WHERE project_id = ?", (project_id,)
            ).fetchone()
        if source is None:
            raise HTTPException(status_code=409, detail="请先保存小说原文")

        if len(source["content"]) > 60_000:
            raise HTTPException(413, "长篇原文请使用‘长篇连续改编’，自动分章理解并生成全剧总纲，无需覆盖原文")

        settings, api_key = text_model_credentials()
        chat_url = (
            f"{settings.baseUrl}/chat/completions"
            if settings.baseUrl.endswith("/v1")
            else f"{settings.baseUrl}/v1/chat/completions"
        )
        try:
            with httpx.Client(transport=model_transport, timeout=180, follow_redirects=True) as client:
                response = client.post(
                    chat_url,
                    headers={
                        "Authorization": f"Bearer {api_key}",
                        "Content-Type": "application/json",
                    },
                    json={
                        "model": settings.model,
                        "messages": build_script_messages(source["title"], source["content"]),
                        "temperature": 0.2,
                        "max_tokens": 10000,
                    },
                )
        except httpx.RequestError as error:
            raise HTTPException(
                status_code=502, detail=f"模型请求失败：{type(error).__name__}"
            ) from error
        if not response.is_success:
            raise HTTPException(
                status_code=502,
                detail=f"模型服务返回 HTTP {response.status_code}，剧本策划生成失败",
            )
        try:
            content = response.json()["choices"][0]["message"]["content"]
            plan = ScriptPlanPayload.model_validate(extract_json_object(content))
        except (KeyError, IndexError, TypeError, ValueError, ValidationError) as error:
            raise HTTPException(status_code=502, detail="模型返回的剧本策划结构不完整") from error

        now = utc_now()
        with connect(database_path) as connection:
            connection.execute(
                """
                INSERT INTO project_script_plans (
                    project_id, model, payload, source_updated_at, updated_at
                ) VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(project_id) DO UPDATE SET
                    model = excluded.model,
                    payload = excluded.payload,
                    source_updated_at = excluded.source_updated_at,
                    updated_at = excluded.updated_at
                """,
                (
                    project_id,
                    settings.model,
                    plan.model_dump_json(),
                    source["updated_at"],
                    now,
                ),
            )
            row = connection.execute(
                "SELECT * FROM project_script_plans WHERE project_id = ?", (project_id,)
            ).fetchone()
        return row_to_script_plan(row)

    def require_valid_published_scope(project_id):
        with connect(database_path) as connection:
            row = connection.execute('SELECT plan_updated_at FROM project_screenplays WHERE project_id=?', (project_id,)).fetchone()
            issue = published_scope_issue(connection, project_id, row['plan_updated_at']) if row else None
        if issue:
            raise HTTPException(409, issue)

    @application.get(
        "/api/projects/{project_id}/screenplay", response_model=ScreenplayOut | None
    )
    def get_screenplay(project_id: str) -> ScreenplayOut | None:
        with connect(database_path) as connection:
            project = connection.execute(
                "SELECT id FROM projects WHERE id = ?", (project_id,)
            ).fetchone()
            if project is None:
                raise HTTPException(status_code=404, detail="项目不存在")
            row = connection.execute(
                "SELECT * FROM project_screenplays WHERE project_id = ?", (project_id,)
            ).fetchone()
            if row:
                result = row_to_screenplay(row)
                result.sourceScopeIssue = published_scope_issue(connection, project_id, row['plan_updated_at'])
                if result.sourceScopeIssue:
                    result.status = 'draft'  # Retained old approval is not valid for a wrong source scope.
                return result
        return None

    def check_script_version(row, expected):
        if expected is not None and expected != (row["updated_at"] if row else ""):
            raise HTTPException(409, "其他页面已更新剧本，未覆盖。请先复制手改内容，再刷新核对。")

    def lock_script_result(connection, pid, script_version, source_version, plan_version):
        # Model requests can take minutes. Never hold a write lock across them.
        connection.execute("BEGIN IMMEDIATE")
        current = connection.execute("""
            SELECT COALESCE(s.updated_at,''), src.updated_at, plan.updated_at
            FROM projects p
            LEFT JOIN project_screenplays s ON s.project_id=p.id
            LEFT JOIN project_sources src ON src.project_id=p.id
            LEFT JOIN project_script_plans plan ON plan.project_id=p.id
            WHERE p.id=?""", (pid,)).fetchone()
        if not current or tuple(current) != (script_version, source_version, plan_version):
            raise HTTPException(409, "处理期间原文、策划或剧本已更新，未覆盖新版本。请刷新核对，模型请求可能已计费。")

    @application.put(
        "/api/projects/{project_id}/screenplay", response_model=ScreenplayOut
    )
    def save_screenplay(
        project_id: str, payload: ScreenplayPayload, expectedUpdatedAt: str | None = None
    ) -> ScreenplayOut:
        try:
            validate_screenplay_structure(payload)
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error

        with connect(database_path) as connection:
            connection.execute("BEGIN IMMEDIATE")
            now = utc_now()
            row = connection.execute(
                "SELECT * FROM project_screenplays WHERE project_id = ?", (project_id,)
            ).fetchone()
            source = connection.execute(
                "SELECT updated_at FROM project_sources WHERE project_id = ?", (project_id,)
            ).fetchone()
            plan = connection.execute(
                "SELECT updated_at FROM project_script_plans WHERE project_id = ?", (project_id,)
            ).fetchone()
            if row is None:
                raise HTTPException(status_code=409, detail="请先生成逐场剧本")
            check_script_version(row, expectedUpdatedAt)
            if source is None or plan is None:
                raise HTTPException(status_code=409, detail="原文或剧本策划不存在")
            if (
                row["source_updated_at"] != source["updated_at"]
                or row["plan_updated_at"] != plan["updated_at"]
            ):
                raise HTTPException(
                    status_code=409,
                    detail="原文或剧本策划已经更新，请重新生成逐场剧本",
                )
            saved_screenplay = ScreenplayPayload.model_validate(json.loads(row["payload"]))
            preserve_unchanged_fidelity(saved_screenplay, payload)
            screenplay = apply_screenplay_quality_checks(
                normalize_screenplay_timing(payload)
            )
            connection.execute(
                """
                UPDATE project_screenplays
                SET payload = ?, status = 'draft', approved_at = NULL, updated_at = ?
                WHERE project_id = ?
                """,
                (screenplay.model_dump_json(), now, project_id),
            )
            connection.execute(
                "UPDATE projects SET stage = 'script', updated_at = ? WHERE id = ?",
                (now, project_id),
            )
            saved = connection.execute(
                "SELECT * FROM project_screenplays WHERE project_id = ?", (project_id,)
            ).fetchone()
        return row_to_screenplay(saved)

    @application.post(
        "/api/projects/{project_id}/screenplay/episodes/{episode_number}/refine",
        response_model=ScreenplayOut,
    )
    def refine_screenplay_episode(
        project_id: str, episode_number: int, expectedUpdatedAt: str | None = None
    ) -> ScreenplayOut:
        require_valid_published_scope(project_id)
        with connect(database_path) as connection:
            row = connection.execute(
                "SELECT * FROM project_screenplays WHERE project_id = ?", (project_id,)
            ).fetchone()
            source = connection.execute(
                "SELECT * FROM project_sources WHERE project_id = ?", (project_id,)
            ).fetchone()
            plan = connection.execute(
                "SELECT updated_at FROM project_script_plans WHERE project_id = ?", (project_id,)
            ).fetchone()
        if row is None:
            raise HTTPException(status_code=409, detail="请先生成逐场剧本")
        check_script_version(row, expectedUpdatedAt)
        if source is None or plan is None or (
            row["source_updated_at"] != source["updated_at"]
            or row["plan_updated_at"] != plan["updated_at"]
        ):
            raise HTTPException(
                status_code=409,
                detail="原文或剧本策划已经更新，请重新生成逐场剧本",
            )

        screenplay = ScreenplayPayload.model_validate(json.loads(row["payload"]))
        if episode_number < 1 or episode_number > screenplay.episodeCount:
            raise HTTPException(status_code=404, detail="剧集不存在")
        current_episode = screenplay.episodes[episode_number - 1]
        with connect(database_path) as connection:
            assigned = published_episode_range(connection, project_id, row["plan_updated_at"], episode_number)
        if assigned:
            source_range = assigned["sourceRange"]
            source_segment = source["content"][assigned["start"]:assigned["end"]]
            chapter_headings = assigned["sourceRefs"]
        else:
            segments = split_source_into_episode_segments(source["content"], screenplay.episodeCount)
            source_range, source_segment, chapter_headings = segments[episode_number - 1]

        settings, api_key = text_model_credentials()
        chat_url = (
            f"{settings.baseUrl}/chat/completions"
            if settings.baseUrl.endswith("/v1")
            else f"{settings.baseUrl}/v1/chat/completions"
        )
        try:
            with httpx.Client(
                transport=model_transport, timeout=180, follow_redirects=True
            ) as client:
                response = client.post(
                    chat_url,
                    headers={
                        "Authorization": f"Bearer {api_key}",
                        "Content-Type": "application/json",
                    },
                    json={
                        "model": settings.model,
                        "messages": build_screenplay_refinement_messages(
                            source["title"],
                            source_segment,
                            source_range,
                            current_episode.model_dump(
                                exclude={"fidelityStatus", "fidelityNotes"}
                            ),
                            screenplay.targetSeconds,
                            allowed_source_refs=chapter_headings,
                        ),
                        "temperature": 0.1,
                        "max_tokens": 6000,
                    },
                )
        except httpx.RequestError as error:
            raise HTTPException(
                status_code=502,
                detail=f"第 {episode_number} 集定稿请求失败：{type(error).__name__}",
            ) from error
        if not response.is_success:
            raise HTTPException(
                status_code=502,
                detail=f"模型服务返回 HTTP {response.status_code}，本集定稿失败",
            )
        try:
            content = response.json()["choices"][0]["message"]["content"]
            refinement_payload = extract_json_object(content)
            if "episode" in refinement_payload:
                result = ScreenplayRefinementResult.model_validate(refinement_payload)
            else:
                result = ScreenplayRefinementResult(
                    episode=ScreenplayEpisode.model_validate(refinement_payload),
                    fidelityStatus="review",
                    fidelityNotes=["模型未返回独立忠实度结论，请人工复核。"],
                    revisionNotes=[],
                )
        except (KeyError, IndexError, TypeError, ValueError, ValidationError) as error:
            raise HTTPException(status_code=502, detail="模型返回的单集定稿结构不完整") from error

        refined = result.episode
        if (
            refined.episodeNumber != episode_number
            or refined.targetSeconds != screenplay.targetSeconds
            or len(refined.scenes) != len(current_episode.scenes)
            or [scene.index for scene in refined.scenes]
            != [scene.index for scene in current_episode.scenes]
        ):
            raise HTTPException(
                status_code=502,
                detail="模型改变了集号、目标时长或场次结构，旧稿已保留",
            )
        allowed_references = list(dict.fromkeys(chapter_headings))
        for scene in refined.scenes:
            if not scene.beats or not scene.sourceRefs:
                raise HTTPException(502, f"第{episode_number}集AI复核未采用：第{scene.index}场缺少正文或章节标注。原稿保留，可直接确认进入分镜。")
            normalized = [canonical_source_reference(ref, allowed_references) for ref in scene.sourceRefs]
            if any(ref is None for ref in normalized):
                raise HTTPException(502, f"第{episode_number}集AI复核未采用：第{scene.index}场章节标注无法对应当前原文。原稿保留，可直接确认进入分镜。")
            scene.sourceRefs = list(dict.fromkeys(normalized))
            for index, beat in enumerate(scene.beats, 1):
                ref = canonical_source_reference(beat.sourceRef, allowed_references)
                if ref is None:
                    raise HTTPException(502, f"第{episode_number}集AI复核未采用：第{scene.index}场第{index}条章节标注无法对应当前原文。原稿保留，可直接确认进入分镜。")
                beat.sourceRef = ref

        refined.sourceRange = source_range
        refined.fidelityStatus = result.fidelityStatus
        refined.fidelityNotes = result.fidelityNotes or [
            "AI辅助复核未返回说明，请人工检查。"
        ]
        if any(
            beat.origin == "suggestion"
            for scene in refined.scenes
            for beat in scene.beats
        ):
            refined.fidelityStatus = "review"
            refined.fidelityNotes.append("本集仍含建议补全内容，需要创作者确认。")
        refined.qualityNotes = [
            note for note in refined.qualityNotes if not note.startswith("AI定稿：")
        ]
        refined.qualityNotes.extend(
            f"AI定稿：{note}" for note in result.revisionNotes
        )

        screenplay.episodes[episode_number - 1] = refined
        screenplay.continuityNotes = [
            f"第 {episode.episodeNumber} 集结束：{episode.endingState}"
            + (f"；待兑现：{episode.hook}" if episode.hook else "")
            for episode in screenplay.episodes
        ]
        try:
            validate_screenplay_structure(screenplay)
        except ValueError as error:
            raise HTTPException(status_code=502, detail=str(error)) from error
        screenplay = apply_screenplay_quality_checks(
            normalize_screenplay_timing(screenplay)
        )
        refined = screenplay.episodes[episode_number - 1]
        if abs(refined.estimatedSeconds - refined.targetSeconds) > 10:
            raise HTTPException(
                status_code=502,
                detail=(
                    f"模型压缩后估算为 {refined.estimatedSeconds} 秒，仍未进入"
                    f" {refined.targetSeconds}±10 秒范围，旧稿已保留"
                ),
            )

        with connect(database_path) as connection:
            lock_script_result(connection, project_id, row["updated_at"],
                               source["updated_at"], plan["updated_at"])
            now = utc_now()
            connection.execute(
                """
                UPDATE project_screenplays
                SET model = ?, payload = ?, status = 'draft', approved_at = NULL, updated_at = ?
                WHERE project_id = ?
                """,
                (settings.model, screenplay.model_dump_json(), now, project_id),
            )
            connection.execute(
                "UPDATE projects SET stage = 'script', updated_at = ? WHERE id = ?",
                (now, project_id),
            )
            saved = connection.execute(
                "SELECT * FROM project_screenplays WHERE project_id = ?", (project_id,)
            ).fetchone()
        return row_to_screenplay(saved)

    @application.post(
        "/api/projects/{project_id}/screenplay/approve", response_model=ScreenplayOut
    )
    def approve_screenplay(project_id: str, payload: ScreenplayApprovalRequest | None = None) -> ScreenplayOut:
        require_valid_published_scope(project_id)
        with connect(database_path) as connection:
            connection.execute("BEGIN IMMEDIATE")
            now = utc_now()
            row = connection.execute(
                "SELECT * FROM project_screenplays WHERE project_id = ?", (project_id,)
            ).fetchone()
            source = connection.execute(
                "SELECT updated_at FROM project_sources WHERE project_id = ?", (project_id,)
            ).fetchone()
            plan = connection.execute(
                "SELECT updated_at FROM project_script_plans WHERE project_id = ?", (project_id,)
            ).fetchone()
            if row is None:
                raise HTTPException(status_code=409, detail="请先生成逐场剧本")
            if source is None or plan is None or (
                row["source_updated_at"] != source["updated_at"]
                or row["plan_updated_at"] != plan["updated_at"]
            ):
                raise HTTPException(
                    status_code=409,
                    detail="原文或剧本策划已经更新，请重新生成逐场剧本",
                )
            if payload and payload.expectedUpdatedAt and row["updated_at"] != payload.expectedUpdatedAt:
                raise HTTPException(409, "剧本已在其他页面更新，请刷新后确认当前版本")
            screenplay = apply_screenplay_quality_checks(
                normalize_screenplay_timing(
                    ScreenplayPayload.model_validate(json.loads(row["payload"]))
                )
            )
            try:
                validate_screenplay_structure(screenplay)
            except ValueError as error:
                raise HTTPException(409, "剧本正文结构不完整，请编辑保存后再确认") from error
            accept_draft = bool(payload and payload.acceptCurrentDraft)
            if not screenplay_within_timing_tolerance(screenplay) and not accept_draft:
                raise HTTPException(
                    status_code=409,
                    detail="仍有剧集超出目标时长 ±10 秒，请编辑并保存后再确认",
                )
            if not screenplay_fidelity_ready(screenplay) and not accept_draft:
                raise HTTPException(
                    status_code=409,
                    detail="本稿尚未通过AI复核；可采用当前稿人工确认，AI复核为可选项",
                )
            screenplay.approvalBasis = ("automatic" if payload and payload.automatic else "ai-assisted" if screenplay_fidelity_ready(screenplay)
                                        and screenplay_within_timing_tolerance(screenplay) else "human")
            connection.execute(
                """
                UPDATE project_screenplays
                SET payload = ?, status = 'approved', approved_at = ?, updated_at = ?
                WHERE project_id = ?
                """,
                (screenplay.model_dump_json(), now, now, project_id),
            )
            approve_published_batch(connection, project_id, row['plan_updated_at'], screenplay, now)
            approved = connection.execute(
                "SELECT * FROM project_screenplays WHERE project_id = ?", (project_id,)
            ).fetchone()
        return row_to_screenplay(approved)

    @application.post(
        "/api/projects/{project_id}/screenplay", response_model=ScreenplayOut
    )
    def generate_screenplay(
        project_id: str, payload: ScreenplayGenerateRequest, expectedUpdatedAt: str | None = None
    ) -> ScreenplayOut:
        with connect(database_path) as connection:
            connection.execute("BEGIN")
            previous = connection.execute(
                "SELECT updated_at FROM project_screenplays WHERE project_id=?", (project_id,)
            ).fetchone()
            check_script_version(previous, expectedUpdatedAt)
            source = connection.execute(
                "SELECT * FROM project_sources WHERE project_id = ?", (project_id,)
            ).fetchone()
            plan_row = connection.execute(
                "SELECT * FROM project_script_plans WHERE project_id = ?", (project_id,)
            ).fetchone()
        if source is None:
            raise HTTPException(status_code=409, detail="请先保存小说原文")
        if plan_row is None:
            raise HTTPException(status_code=409, detail="请先生成 AI 剧本策划")
        if len(source["content"]) > 60_000:
            raise HTTPException(
                status_code=413,
                detail="第一版单次最多处理 60,000 字符，请先按章节拆分原文",
            )

        plan_payload = json.loads(plan_row["payload"])
        try:
            segments = split_source_into_episode_segments(
                source["content"], payload.episodeCount
            )
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error

        settings, api_key = text_model_credentials()
        chat_url = (
            f"{settings.baseUrl}/chat/completions"
            if settings.baseUrl.endswith("/v1")
            else f"{settings.baseUrl}/v1/chat/completions"
        )
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }
        episodes: list[ScreenplayEpisode] = []
        with httpx.Client(transport=model_transport, timeout=180, follow_redirects=True) as client:
            for episode_index, (source_range, source_segment, chapter_headings) in enumerate(
                segments, start=1
            ):
                try:
                    response = client.post(
                        chat_url,
                        headers=headers,
                        json={
                            "model": settings.model,
                            "messages": build_screenplay_episode_messages(
                                source["title"],
                                source_segment,
                                script_plan_excerpt(plan_payload, chapter_headings),
                                payload.adaptationMode,
                                payload.targetSeconds,
                                episode_index,
                                payload.episodeCount,
                                source_range,
                            ),
                            "temperature": 0.2,
                            "max_tokens": 6000,
                        },
                    )
                except httpx.RequestError as error:
                    raise HTTPException(
                        status_code=502,
                        detail=f"第 {episode_index} 集模型请求失败：{type(error).__name__}",
                    ) from error
                if not response.is_success:
                    raise HTTPException(
                        status_code=502,
                        detail=f"模型服务返回 HTTP {response.status_code}，第 {episode_index} 集生成失败",
                    )
                try:
                    content = response.json()["choices"][0]["message"]["content"]
                    episode = ScreenplayEpisode.model_validate(extract_json_object(content))
                except (KeyError, IndexError, TypeError, ValueError, ValidationError) as error:
                    raise HTTPException(
                        status_code=502,
                        detail=f"模型返回的第 {episode_index} 集结构不完整",
                    ) from error
                if (
                    episode.episodeNumber != episode_index
                    or episode.targetSeconds != payload.targetSeconds
                    or not episode.scenes
                ):
                    raise HTTPException(
                        status_code=502,
                        detail=f"模型没有按参数返回第 {episode_index} 集完整剧本",
                    )
                if [scene.index for scene in episode.scenes] != list(
                    range(1, len(episode.scenes) + 1)
                ):
                    raise HTTPException(
                        status_code=502,
                        detail=f"模型返回的第 {episode_index} 集场次编号不连续",
                    )
                allowed_references = set(chapter_headings)
                for scene in episode.scenes:
                    if not scene.beats or not scene.sourceRefs:
                        raise HTTPException(
                            status_code=502,
                            detail=f"模型返回的第 {episode_index} 集场次缺少正文或原文依据",
                        )
                    invalid_references = {
                        reference
                        for reference in scene.sourceRefs
                        if allowed_references and reference not in allowed_references
                    }
                    invalid_references.update(
                        beat.sourceRef
                        for beat in scene.beats
                        if allowed_references and beat.sourceRef not in allowed_references
                    )
                    if invalid_references:
                        raise HTTPException(
                            status_code=502,
                            detail=(
                                f"第 {episode_index} 集包含不存在的章节依据："
                                f"{'、'.join(sorted(invalid_references))}"
                            ),
                        )
                episode.sourceRange = source_range
                episodes.append(episode)

        screenplay = ScreenplayPayload(
            adaptationMode=payload.adaptationMode,
            targetSeconds=payload.targetSeconds,
            episodeCount=payload.episodeCount,
            episodes=episodes,
            continuityNotes=[
                f"第 {episode.episodeNumber} 集结束：{episode.endingState}"
                + (f"；待兑现：{episode.hook}" if episode.hook else "")
                for episode in episodes
            ],
        )

        screenplay = apply_screenplay_quality_checks(
            normalize_screenplay_timing(screenplay)
        )
        with connect(database_path) as connection:
            lock_script_result(connection, project_id, previous["updated_at"] if previous else "",
                               source["updated_at"], plan_row["updated_at"])
            now = utc_now()
            connection.execute(
                """
                INSERT INTO project_screenplays (
                    project_id, model, payload, source_updated_at, plan_updated_at,
                    status, approved_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, 'draft', NULL, ?)
                ON CONFLICT(project_id) DO UPDATE SET
                    model = excluded.model,
                    payload = excluded.payload,
                    source_updated_at = excluded.source_updated_at,
                    plan_updated_at = excluded.plan_updated_at,
                    status = 'draft',
                    approved_at = NULL,
                    updated_at = excluded.updated_at
                """,
                (
                    project_id,
                    settings.model,
                    screenplay.model_dump_json(),
                    source["updated_at"],
                    plan_row["updated_at"],
                    now,
                ),
            )
            row = connection.execute(
                "SELECT * FROM project_screenplays WHERE project_id = ?", (project_id,)
            ).fetchone()
            connection.execute(
                "UPDATE projects SET stage = 'script', updated_at = ? WHERE id = ?",
                (now, project_id),
            )
        return row_to_screenplay(row)

    @application.get(
        "/api/projects/{project_id}/storyboards", response_model=list[StoryboardOut]
    )
    def get_storyboards(project_id: str) -> list[StoryboardOut]:
        with connect(database_path) as connection:
            project = connection.execute(
                "SELECT id FROM projects WHERE id = ?", (project_id,)
            ).fetchone()
            if project is None:
                raise HTTPException(status_code=404, detail="项目不存在")
            rows = connection.execute(
                """
                SELECT * FROM project_storyboards
                WHERE project_id = ?
                ORDER BY episode_number
                """,
                (project_id,),
            ).fetchall()
        return [row_to_storyboard(row) for row in rows]

    revisions = register_storyboard_revisions(application, database_path, connect, get_storyboards,
                                              utc_now, assert_asset_automation_idle, row_to_storyboard)
    if storyboard_extensions:
        storyboard_extensions(application, database_path, require_valid_published_scope, get_storyboards, revisions)

    register_director_boards(application, database_path, connect, model_transport, text_model_credentials,
                             require_valid_published_scope, utc_now, ScreenplayPayload, StoryboardPayload,
                             storyboard_group_blueprints, validate_storyboard_structure, revisions, get_storyboards)

    @application.post(
        "/api/projects/{project_id}/storyboards/{episode_number}",
        response_model=StoryboardOut,
    )
    def generate_storyboard(
        project_id: str,
        episode_number: int,
        payload: StoryboardGenerateRequest,
    ) -> StoryboardOut:
        require_valid_published_scope(project_id)
        with connect(database_path) as connection:
            if connection.execute("SELECT 1 FROM project_storyboards WHERE project_id=? AND episode_number=?",
                                  (project_id, episode_number)).fetchone():
                raise HTTPException(409, "已有分镜，请刷新后在导演分镜中预览并采用")
            screenplay_row = connection.execute(
                "SELECT * FROM project_screenplays WHERE project_id = ?", (project_id,)
            ).fetchone()
            source = connection.execute(
                "SELECT updated_at FROM project_sources WHERE project_id = ?", (project_id,)
            ).fetchone()
            plan = connection.execute(
                "SELECT updated_at FROM project_script_plans WHERE project_id = ?", (project_id,)
            ).fetchone()
        if screenplay_row is None:
            raise HTTPException(status_code=409, detail="请先生成并确认逐场剧本")
        if (
            screenplay_row["status"] != "approved"
            or source is None
            or plan is None
            or screenplay_row["source_updated_at"] != source["updated_at"]
            or screenplay_row["plan_updated_at"] != plan["updated_at"]
        ):
            raise HTTPException(
                status_code=409,
                detail="剧本尚未确认或已过期，请先完成剧本人工确认",
            )

        screenplay = ScreenplayPayload.model_validate(json.loads(screenplay_row["payload"]))
        if episode_number < 1 or episode_number > screenplay.episodeCount:
            raise HTTPException(status_code=404, detail="剧集不存在")
        episode = screenplay.episodes[episode_number - 1]
        try:
            blueprints = storyboard_group_blueprints(episode, semantic=payload.segmentationVersion==SEMANTIC_VERSION)
        except ValueError as error:
            raise HTTPException(422, f"第{episode.episodeNumber}集分镜需要调整剧本。{error}") from error

        settings, api_key = text_model_credentials()
        skill = builtin("v8")
        generated_groups: list[StoryboardGroup] = []
        continuity_notes: list[str] = []
        style_bible = ""
        episode_title = episode.title
        for batch_start in range(0, len(blueprints)):
            batch = blueprints[batch_start : batch_start + 1]
            continuity_context = ""
            if generated_groups:
                previous = generated_groups[-1]
                continuity_context = (
                    f"上一组末帧：{previous.firstFrameLock}；"
                    f"空间：{previous.spatialRelations}；"
                    f"末段动作：{previous.segments[-1].action}；"
                    f"末段表情：{previous.segments[-1].expression}"
                )
            messages = build_storyboard_messages(episode.model_dump(), batch, payload.targetModel,
                                                 payload.aspectRatio, 24, continuity_context, style_bible, skill)
            partial = model_group(model_transport, (settings, api_key), messages, StoryboardPayload)
            if len(partial.groups) != len(batch):
                raise HTTPException(
                    status_code=502,
                    detail=f"第 {batch_start + 1} 组起返回数量与时间轴不一致",
                )
            if not style_bible:
                style_bible = partial.styleBible
                episode_title = partial.episodeTitle
            generated_groups.extend(partial.groups)
            for note in partial.continuityNotes:
                if note not in continuity_notes:
                    continuity_notes.append(note)

        storyboard = StoryboardPayload(
            directorSkill=skill[0], segmentationVersion=payload.segmentationVersion,
            episodeNumber=episode.episodeNumber,
            episodeTitle=episode_title,
            styleBible=style_bible,
            groups=generated_groups,
            continuityNotes=continuity_notes,
        )
        try:
            validate_storyboard_structure(storyboard, episode, blueprints)
        except ValueError as error:
            raise HTTPException(
                status_code=502, detail=f"模型返回的分镜未通过整集校验：{error}"
            ) from error

        now = utc_now()
        with connect(database_path) as connection:
            connection.execute("BEGIN IMMEDIATE")
            if connection.execute("SELECT 1 FROM project_storyboards WHERE project_id=? AND episode_number=?",
                                  (project_id, episode_number)).fetchone():
                raise HTTPException(409, "已有分镜，请在导演分镜中预览后采用")
            if not connection.execute("SELECT 1 FROM project_screenplays WHERE project_id=? AND updated_at=? AND status='approved'",
                                      (project_id, screenplay_row["updated_at"])).fetchone():
                raise HTTPException(409, "剧本已变化，未写入分镜")
            connection.execute(
                """
                INSERT INTO project_storyboards (
                    project_id, episode_number, model, target_model, aspect_ratio,
                    fps, total_seconds, payload, screenplay_updated_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    project_id,
                    episode_number,
                    settings.model,
                    payload.targetModel,
                    payload.aspectRatio,
                    24,
                    episode.estimatedSeconds,
                    storyboard.model_dump_json(),
                    screenplay_row["updated_at"],
                    now,
                ),
            )
            connection.execute(
                "UPDATE projects SET stage = 'storyboard', updated_at = ? WHERE id = ?",
                (now, project_id),
            )
            row = connection.execute(
                """
                SELECT * FROM project_storyboards
                WHERE project_id = ? AND episode_number = ?
                """,
                (project_id, episode_number),
            ).fetchone()
        return row_to_storyboard(row)

    @application.put(
        "/api/projects/{project_id}/storyboards/{episode_number}",
        response_model=StoryboardOut,
    )
    def save_storyboard(
        project_id: str,
        episode_number: int,
        payload: StoryboardEdit,
    ) -> StoryboardOut:
        with connect(database_path) as connection:
            screenplay_row = connection.execute(
                "SELECT * FROM project_screenplays WHERE project_id = ?", (project_id,)
            ).fetchone()
            storyboard_row = connection.execute(
                """
                SELECT * FROM project_storyboards
                WHERE project_id = ? AND episode_number = ?
                """,
                (project_id, episode_number),
            ).fetchone()
        if screenplay_row is None or screenplay_row["status"] != "approved":
            raise HTTPException(status_code=409, detail="剧本未确认，不能编辑分镜")
        if storyboard_row is None:
            raise HTTPException(status_code=404, detail="本集分镜不存在")
        if storyboard_row["screenplay_updated_at"] != screenplay_row["updated_at"]:
            raise HTTPException(status_code=409, detail="剧本已更新，请重新生成本集分镜")

        screenplay = ScreenplayPayload.model_validate(json.loads(screenplay_row["payload"]))
        if episode_number < 1 or episode_number > screenplay.episodeCount:
            raise HTTPException(status_code=404, detail="剧集不存在")
        episode = screenplay.episodes[episode_number - 1]
        prior = StoryboardPayload.model_validate_json(storyboard_row["payload"])
        if 'segmentationVersion' in payload.model_fields_set and payload.segmentationVersion != prior.segmentationVersion:
            raise HTTPException(409, "编辑时不能切换分组方式，请先刷新核对")
        payload.segmentationVersion = prior.segmentationVersion
        try:
            blueprints = storyboard_group_blueprints(episode, semantic=payload.segmentationVersion==SEMANTIC_VERSION)
            validate_storyboard_structure(payload, episode, blueprints)
        except ValueError as error:
            raise HTTPException(422, f"第 {episode_number} 集分镜未保存。{error}") from error

        # The client edits the visible fields, never provenance or execution flags.
        old = {g.index:g for g in prior.groups}
        for group in payload.groups:
            group.takeSkill = old[group.index].takeSkill
        changed = [g.index for g in payload.groups if old.get(g.index) != g]
        prompts = set(prior.editedPromptIndices)
        prompts.update(g.index for g in payload.groups if old[g.index].videoPrompt != g.videoPrompt)
        edited = StoryboardPayload.model_validate(payload.model_dump())
        edited.editedPromptIndices = sorted(prompts)
        edited.directorSkill = prior.directorSkill
        edited.manuallyEdited = prior.manuallyEdited
        current, archive, _ = revisions
        with connect(database_path) as connection:
            connection.execute("BEGIN IMMEDIATE")
            latest = connection.execute("SELECT MAX(updated_at) FROM project_storyboards WHERE project_id=?", (project_id,)).fetchone()[0]
            script, rows = current(connection, project_id, RevisionRequest(
                screenplayUpdatedAt=screenplay_row["updated_at"], storyboardUpdatedAt=latest or ""))
            row = next((r for r in rows if r["episode_number"] == episode_number), None)
            if (not row or row["updated_at"] != (payload.expectedUpdatedAt or storyboard_row["updated_at"])
                    or board_version(row) != board_version(storyboard_row)
                    or script["payload"] != screenplay_row["payload"]
                    or (payload.expectedContentVersion is not None and payload.expectedContentVersion != board_version(row))):
                raise HTTPException(409, "分镜或剧本已变化，未覆盖。请先复制修改内容再刷新。")
            protect_candidate(connection, project_id, [episode_number])
            if edited == prior:
                return row_to_storyboard(row)
            edited.manuallyEdited = True
            label = f"手改第 {changed[0]} 组前" if len(changed) == 1 else "手动编辑前"
            archive(connection, project_id, script, [row], label, [episode_number])
            now = utc_now()
            connection.execute(
                "UPDATE project_storyboards SET payload = ?, updated_at = ? WHERE project_id = ? AND episode_number = ?",
                (edited.model_dump_json(), now, project_id, episode_number))
            # Reuse a current library only while its identities and bindings are intact.
            def bindings(g):
                return g.sceneIndex, g.subjects, g.authoredAssetIds
            if all(bindings(old[g.index]) == bindings(g) for g in edited.groups):
                connection.execute(
                    """UPDATE project_assets SET storyboard_updated_at=? WHERE project_id=?
                    AND screenplay_updated_at=? AND storyboard_updated_at=?""",
                    (now, project_id, script["updated_at"], latest))
            connection.execute("UPDATE projects SET updated_at=? WHERE id=?", (now, project_id))
            saved = connection.execute(
                "SELECT * FROM project_storyboards WHERE project_id = ? AND episode_number = ?",
                (project_id, episode_number)).fetchone()
        return row_to_storyboard(saved)

    def video_plan_inputs(
        project_id: str,
    ) -> tuple[list[sqlite3.Row], sqlite3.Row, sqlite3.Row | None]:
        with connect(database_path) as connection:
            project_row = connection.execute(
                "SELECT id FROM projects WHERE id = ?", (project_id,)
            ).fetchone()
            screenplay_row = connection.execute(
                "SELECT * FROM project_screenplays WHERE project_id = ?",
                (project_id,),
            ).fetchone()
            storyboard_rows = connection.execute(
                """
                SELECT * FROM project_storyboards
                WHERE project_id = ? ORDER BY episode_number
                """,
                (project_id,),
            ).fetchall()
            asset_row = connection.execute(
                "SELECT * FROM project_assets WHERE project_id = ?",
                (project_id,),
            ).fetchone()
            saved_plan = connection.execute(
                "SELECT * FROM video_production_plans WHERE project_id = ?",
                (project_id,),
            ).fetchone()
        if project_row is None:
            raise HTTPException(status_code=404, detail="项目不存在")
        if screenplay_row is None or screenplay_row["status"] != "approved":
            raise HTTPException(status_code=409, detail="请先完成人工确认剧本")
        if not storyboard_rows:
            raise HTTPException(status_code=409, detail="请先生成至少一集分镜")
        if any(
            row["screenplay_updated_at"] != screenplay_row["updated_at"]
            for row in storyboard_rows
        ):
            raise HTTPException(status_code=409, detail="剧本已更新，请重新生成分镜")
        if asset_row is None:
            raise HTTPException(status_code=409, detail="请先建立一致性资产库")
        return storyboard_rows, asset_row, saved_plan

    def build_current_video_plan(storyboard_rows, asset_row):
        with connect(database_path) as connection:
            # Preview only needs public configuration metadata. Do not access
            # credentials, contact a provider, or test a cloud workflow here.
            backend = connection.execute("SELECT model FROM model_settings WHERE kind='video-backend'").fetchone()
            if backend and backend['model'] == 'comfyui':
                selected = connection.execute('SELECT workflow_name FROM comfyui_video_settings WHERE id=1').fetchone()
                fallback = selected['workflow_name'] if selected else ''
            else:
                selected = connection.execute("SELECT model FROM model_settings WHERE kind='video'").fetchone()
                fallback = selected['model'] if selected else ''
            result = build_video_plan_items(storyboard_rows, asset_row, fallback or '')
            apply_batch_reference_choices(connection, asset_row["project_id"], result[0])
        for item in result[0]:
            for reference in item.assetReferences:
                if not reference.requiresStateSelection and asset_reference_file_path(asset_row['project_id'], reference.assetId, reference.imageId) is None:
                    item.block_reference(reference, "missingFile", f"{reference.name} 的主参考图文件不存在")
                if reference.identityMasterId and asset_identity_master_file_path(asset_row['project_id'], reference.assetId, reference.identityMasterId) is None:
                    item.block_reference(reference, "missingMaster", f"{reference.name} 的身份母版文件不存在")
        return result

    def saved_video_selection(project_id: str):
        storyboard_rows, asset_row, saved_plan = video_plan_inputs(project_id)
        items, storyboard_updated_at, asset_library_updated_at = (
            build_current_video_plan(storyboard_rows, asset_row)
        )
        if (
            saved_plan is None
            or saved_plan["storyboard_updated_at"] != storyboard_updated_at
            or saved_plan["asset_library_updated_at"] != asset_library_updated_at
        ):
            raise HTTPException(status_code=409, detail="请先保存当前版本的视频生产清单")
        selection = VideoPlanSelectionPayload.model_validate(
            json.loads(saved_plan["payload"])
        )
        apply_video_reference_image_ids(items, selection.referenceImageIds)
        items_by_id = {item.id: item for item in items}
        selected_items = [
            items_by_id[item_id]
            for item_id in selection.selectedItemIds
            if item_id in items_by_id
        ]
        if not selected_items or len(selected_items) != len(selection.selectedItemIds):
            raise HTTPException(status_code=409, detail="视频生产清单为空或包含过期镜头组")
        if any(reference.requiresStateSelection for item in selected_items for reference in item.assetReferences):
            raise HTTPException(409, "生产清单尚有多状态资产未明确选择参考图")
        if any(not item.ready for item in selected_items):
            raise HTTPException(status_code=409, detail="视频生产清单中仍有未就绪镜头组")
        expected = json.loads(saved_plan["payload"]).get("imageDigests")
        if expected is not None and expected != video_image_digests(project_id, selected_items):
            raise HTTPException(409, "已保存清单的参考图内容已变化，请核对后重新保存。")
        return selected_items, selection

    def selected_video_plan_items(project_id: str) -> list[VideoProductionPlanItem]:
        return saved_video_selection(project_id)[0]

    def video_reference_files(
        project_id: str, items: list[VideoProductionPlanItem]
    ) -> dict[str, Path]:
        files: dict[str, Path] = {}
        for item in items:
            for reference in item.assetReferences:
                if reference.identityMasterId:
                    identity_logical_id = (
                        f"identity:{reference.assetId}:{reference.identityMasterId}"
                    )
                    if identity_logical_id not in files:
                        identity_path = asset_identity_master_file_path(
                            project_id,
                            reference.assetId,
                            reference.identityMasterId,
                        )
                        if identity_path is None:
                            raise HTTPException(
                                status_code=409,
                                detail=f"{reference.name} 的身份母版文件不存在",
                            )
                        files[identity_logical_id] = identity_path
                logical_id = f"{reference.assetId}:{reference.imageId}"
                if logical_id in files:
                    continue
                image_path = asset_reference_file_path(
                    project_id, reference.assetId, reference.imageId
                )
                if image_path is None:
                    raise HTTPException(
                        status_code=409,
                        detail=f"{reference.name} 的主参考图文件不存在",
                    )
                files[logical_id] = image_path
        return files

    def video_image_digests(pid, items):
        files = video_reference_files(pid, items)
        try:
            digests = hosted_assets.fingerprints(files)
            return {key: digests[path] for key, path in files.items()}
        except (OSError, ValueError) as exc:
            raise HTTPException(409, "参考图读取失败或已变化，请核对后重试。") from exc

    def director_files(pid, items, voices, profile):
        files = video_reference_files(pid, items)
        if voices:
            if not profile:
                raise HTTPException(409, "该模型不支持音色参考，请取消附带配音。")
            for part in happywan.pack(items, profile):
                references = []
                director.bind_audio(part, references, "", voices)
                for ref in references:
                    files[ref["logicalId"]] = director.checked_audio(resolved_data_dir, pid, ref["imageId"])
        return files

    def director_inventory(pid, items, voices, profile):
        if profile and providers.automatic(resolved_data_dir,profile.baseUrl):
            files=director_files(pid, items, voices, profile)
            try:
                providers.check(providers.policy(resolved_data_dir,profile.baseUrl),[],voices)
            except ValueError as exc:
                raise HTTPException(409,str(exc)) from None
            return {"automatic":True,"total":len(files),"missing":0,
                    "voices":sum(p.suffix.lower() in (".mp3",".wav") for p in files.values())}
        if not hosted_assets.enabled(resolved_data_dir):
            if voices:
                raise HTTPException(409, "配音参考需要平台素材库，请联系管理员。")
            return None
        files = director_files(pid, items, voices, profile)
        try:
            indexed, missing = hosted_assets.inventory(resolved_data_dir, pid, files)
        except (OSError, ValueError, KeyError, TypeError, RuntimeError) as exc:
            raise HTTPException(409, "无法读取项目素材库，请联系管理员。") from exc
        return {"total": len(indexed), "missing": len(missing),
                "voices": sum(p.suffix == ".mp3" for p in indexed.values())}

    def saved_director_files(pid):
        items, selection = saved_video_selection(pid)
        with connect(database_path) as db:
            db.execute("BEGIN")
            voices = director.reviewed_tracks(db, resolved_data_dir, pid, selection.directorRevision,
                                              selection.directorAudio)
            row = db.execute("SELECT base_url,model FROM model_settings WHERE kind='video'").fetchone()
        profile = happywan.selected(resolved_data_dir, row["base_url"], row["model"]) if row else None
        return director_files(pid, items, voices, profile)

    @application.post("/api/projects/{project_id}/video-plan/preview-api")
    def preview_video_api(project_id: str, payload: VideoPlanPreview):
        rows, assets, _ = video_plan_inputs(project_id)
        validate_episode_focus(payload.episodeFocus, project_id, rows, payload.selectedItemIds)
        items, boards_version, assets_version = build_current_video_plan(rows, assets)
        if (payload.storyboardUpdatedAt not in (None, boards_version)
                or payload.assetLibraryUpdatedAt not in (None, assets_version)):
            raise HTTPException(409, "分镜或资产已变化，请刷新资料后核对本次预检。")
        with connect(database_path) as db:
            row = db.execute("SELECT base_url,model FROM model_settings WHERE kind='video'").fetchone()
        profile = happywan.selected(resolved_data_dir, row['base_url'], row['model']) if row else None
        if not profile:
            return None
        with connect(database_path) as db:
            voices = director.reviewed_tracks(db, resolved_data_dir, project_id, payload.directorRevision, payload.directorAudio)
        chosen = set(payload.selectedItemIds)
        selected = [i for i in items if i.id in chosen]
        if len(selected) != len(payload.selectedItemIds):
            raise HTTPException(409, "分镜范围已变化")
        for item in selected:
            choices = payload.referenceImageIds.get(item.id, {})
            refs = {r.assetId:r for r in item.assetReferences}
            if any(aid not in refs or image not in {v.id for v in refs[aid].availableImages}
                   for aid, image in choices.items()):
                raise HTTPException(409, f"第 {item.episodeNumber} 集第 {item.groupIndex} 组的参考图已失效，请重新核对。")
        apply_video_reference_image_ids(selected, payload.referenceImageIds)
        if any(ref.requiresStateSelection for i in selected for ref in i.assetReferences):
            raise HTTPException(409, "请先为已选镜头指定状态图，再核对分段提示词。")
        groups = happywan.group_map(rows)
        clips = [compile_api_clip(part, groups, profile, voices)[0] for part in happywan.pack(selected, profile)]
        images = video_image_digests(project_id, selected)

        def version(scope, rendered):
            keys = [ref["logicalId"] for ref in api_references(scope)]
            return quote_version(profile, scope, boards_version, assets_version,
                                 payload.directorRevision, payload.directorAudio,
                                 {key: images[key] for key in keys}, rendered)
        result = dict(clips=clips, model=profile.model, template=profile.template, quoteVersion=version(selected, clips))
        if selected:
            first = min(selected, key=lambda item: (item.episodeNumber, item.groupIndex))
            test, _ = compile_api_clip([first], groups, profile, voices)
            result["firstTest"] = dict(**test, itemId=first.id, quoteVersion=version([first], [test]))
        if payload.directorRevision is not None or hosted_assets.enabled(resolved_data_dir) or providers.automatic(resolved_data_dir,profile.baseUrl):
            result["library"] = director_inventory(project_id, selected, voices, profile)
        return result

    def cut_preview(db, pid, items, groups, profile, versions):
        return film_cut.preview(db, resolved_data_dir, pid, items, groups, profile, versions, api_references,
                                video_image_digests(pid, items))

    def current_cut(pid):
        rows, assets, saved = video_plan_inputs(pid)
        items, board, library = build_current_video_plan(rows, assets)
        if saved and saved["storyboard_updated_at"] == board and saved["asset_library_updated_at"] == library:
            apply_video_reference_image_ids(items, json.loads(saved["payload"]).get("referenceImageIds", {}))
        with connect(database_path) as db:
            items, issue = current_batch_scope(db, pid, items)
            if issue or not items:
                raise HTTPException(409, issue or "本批还没有分镜")
            settings = db.execute("SELECT base_url,model FROM model_settings WHERE kind='video'").fetchone()
            profile = happywan.selected(resolved_data_dir, settings["base_url"], settings["model"]) if settings else None
            if not profile:
                raise HTTPException(409, "请先选择可用的视频 API")
            cut = cut_preview(db, pid, items, happywan.group_map(rows), profile, (board, library))
            cut["active"] = bool(db.execute("""SELECT 1 FROM video_generation_jobs
                WHERE project_id=? AND status IN ('queued','running') LIMIT 1""", (pid,)).fetchone())
            cut["exportId"] = None
            cut["pendingExport"] = False
            cut["retryBatch"] = None
            cut["busyElsewhere"] = bool(db.execute("""SELECT 1 FROM video_generation_jobs
                WHERE status IN ('queued','running') AND backend='api' AND project_id<>? LIMIT 1""", (pid,)).fetchone())
            missing_ids = {i for c in cut["clips"] if not c["takeId"] for i in c["ids"]}
            if missing_ids:
                missing = [item for item in items if item.id in missing_ids]
                prior = find_video_submission(db, pid, board, library, missing,
                    video_signature(db, {"model":"api"}), continuation=cut["fingerprint"])
                if prior:
                    cut["retryBatch"] = prior["batch_id"]
                # A lost receipt may still be billed. Never resubmit it as a gap.
                for row in db.execute("""SELECT j.batch_id, j.plan_item_id FROM video_generation_jobs j
                        JOIN api_video_requests r ON r.job_id=j.id
                        WHERE j.project_id=? AND r.pending=1 AND j.status!='completed'""", (pid,)):
                    if missing_ids.intersection(row["plan_item_id"].split("+")):
                        cut["retryBatch"] = row["batch_id"]
                        break
            ids = [c["takeId"] for c in cut["clips"]]
            if all(ids):
                pending = db.execute("""SELECT j.id FROM video_auto_exports a
                    JOIN video_generation_jobs j ON j.batch_id=a.batch_id AND j.project_id=a.project_id
                    WHERE a.project_id=? AND a.error=''
                    AND NOT EXISTS (SELECT 1 FROM local_video_exports e
                                    WHERE e.project_id=a.project_id AND e.batch_id=a.batch_id)
                    AND NOT EXISTS (SELECT 1 FROM video_generation_jobs other
                                    WHERE other.project_id=a.project_id AND other.batch_id=a.batch_id
                                    AND other.status!='completed')""", (pid,))
                cut["pendingExport"] = bool(set(ids).intersection(r[0] for r in pending))
                for row in db.execute("""SELECT id, payload, status FROM local_video_exports
                        WHERE project_id=? ORDER BY rowid DESC""", (pid,)):
                    if [c["id"] for c in json.loads(row["payload"])["clips"]] == ids:
                        cut["exportId"] = row["id"]
                        break
        refs = {i.id: {r.assetId:r.imageId for r in i.assetReferences if r.imageId and not r.requiresStateSelection} for i in items}
        return cut, profile, board, library, refs

    @application.get("/api/projects/{pid}/film/cut")
    def film_cut_preview(pid: str):
        return current_cut(pid)[0]

    @application.post("/api/projects/{pid}/film/finish")
    def finish_film(pid: str, request: film_cut.FinishRequest, background: BackgroundTasks):
        with video_submission_lock:
            require_valid_published_scope(pid)
            cut, profile, board, library, refs = current_cut(pid)
            if request.fingerprint != cut["fingerprint"] or cut["active"]:
                raise HTTPException(409, "视频或计费计划已变化，请刷新核对，未重复提交")
            try:
                sources = film_cut.freeze(resolved_data_dir, pid, cut["clips"])
            except OSError as exc:
                raise HTTPException(409, "本机原片不可用，请刷新后重新核对") from exc
            if not sources:
                raise HTTPException(409, "没有可沿用的原片，请使用一键制作")
            missing = [i for c in cut["clips"] if not c["takeId"] for i in c["ids"]]
            if missing:
                if cut["retryBatch"]:
                    raise HTTPException(409, "本次补拍已有记录，请在任务中心恢复原任务，未重复提交")
                if not request.acceptCharges:
                    raise HTTPException(409, "还有缺段，本地粗剪不会启动付费生成")
                payload = VideoQueueRequest(autoPrepare=True, autoExport=True, itemIds=missing,
                    storyboardUpdatedAt=board, assetLibraryUpdatedAt=library,
                    referenceImageIds={i:refs[i] for i in missing})
                jobs = enqueue_video_production_plan(pid, background, payload,
                    fill=dict(**cut, sources=sources, profile=profile.model_dump(), refs=refs))
                return dict(batchId=jobs[0].batchId, local=False)
            # Local-only path. Reuse an exact source list even after an interrupted render.
            with connect(database_path) as db:
                db.execute("BEGIN IMMEDIATE")
                prior = db.execute("SELECT batch_id,status,payload FROM local_video_exports WHERE project_id=? AND id=?",
                                   (pid,cut["exportId"])).fetchone()
                same = prior and ([c["sha256"] for c in json.loads(prior["payload"])["clips"]]
                                  == [c["sha256"] for c in sources])
                if same:
                    batch = prior["batch_id"]
                else:
                    existing = db.execute("SELECT batch_id FROM film_cut_sources WHERE project_id=? AND clips=?",
                                          (pid, json.dumps(sources))).fetchone()
                    batch = existing[0] if existing else str(uuid4())
                    if not existing:
                        film_cut.save(db, resolved_data_dir, pid, batch, sources, utc_now())
            record = enqueue_local_export(pid, batch, background)
            return dict(batchId=record["batchId"], local=True, exportId=record["id"])

    @application.get(
        "/api/projects/{project_id}/video-plan",
        response_model=VideoProductionPlanOut,
    )
    def get_video_production_plan(project_id: str) -> VideoProductionPlanOut:
        storyboard_rows, asset_row, saved_plan = video_plan_inputs(project_id)
        items, storyboard_updated_at, asset_library_updated_at = (
            build_current_video_plan(storyboard_rows, asset_row)
        )
        current = bool(
            saved_plan
            and saved_plan["storyboard_updated_at"] == storyboard_updated_at
            and saved_plan["asset_library_updated_at"] == asset_library_updated_at
        )
        selection = (
            VideoPlanSelectionPayload.model_validate(json.loads(saved_plan["payload"]))
            if saved_plan
            else VideoPlanSelectionPayload(selectedItemIds=[])
        )
        # Never present a partially surviving selection as an intact saved plan.
        item_ids = {item.id for item in items}
        if current:
            chosen = set(selection.selectedItemIds)
            current = bool(chosen and len(chosen) == len(selection.selectedItemIds)
                           and chosen.issubset(item_ids))
        legacy, sources = [], {}
        for row in storyboard_rows:
            board = json.loads(row["payload"])
            number = row["episode_number"]
            skill = board.get("directorSkill") or {}
            local = row["model"].startswith("local-screenplay-compiler") and not skill
            if local and not board.get("manuallyEdited"):
                legacy.append(number)
            for group in board["groups"]:
                sources[f"e{number}-g{group['index']}"] = dict(
                    text=group["videoPrompt"], skill=(group.get("takeSkill") or skill).get("name") or "",
                    local=local, edited=bool(board.get("manuallyEdited")))
        if current:
            apply_video_reference_image_ids(items, selection.referenceImageIds)
        with connect(database_path) as connection:
            batch_items, batch_issue = current_batch_scope(connection, project_id, items)
            backend_row = connection.execute("SELECT model FROM model_settings WHERE kind='video-backend'").fetchone()
            fingerprint = submission_fingerprint(storyboard_updated_at, asset_library_updated_at, batch_items, video_signature(connection, backend_row))
            submitted = find_video_submission(connection,project_id,storyboard_updated_at,asset_library_updated_at,batch_items,video_signature(connection, backend_row))
            comfy = backend_row and backend_row['model']=='comfyui'
            blocked_starts = h3_blocked_starts(connection, project_id, h3_previous_ids(items)) if comfy else []
            channel = connection.execute("SELECT base_url,model FROM model_settings WHERE kind='video'").fetchone()
            try:
                profile = happywan.selected(resolved_data_dir, channel['base_url'], channel['model']) if channel and not comfy else None
                segments = describe_video_segments(items, comfy, profile)
            except HTTPException:
                # Keep the editor accessible on an invalid catalogue or unsupported
                # duration. Previewing selected groups still reports the exact error.
                segments = []
            continuation = latest_continuation(connection,project_id,batch_items,storyboard_updated_at,asset_library_updated_at,resolved_data_dir) if comfy else None
        # Options are shared across many groups. Check each version once for the
        # picker, without adding historical images to the job or approval digest.
        unavailable = {}
        seen = set()
        for item in items:
            for ref in item.assetReferences:
                for image in ref.availableImages:
                    key = (ref.assetId, image.id)
                    if key in seen:
                        continue
                    seen.add(key)
                    if not asset_reference_file_path(project_id, ref.assetId, image.id):
                        unavailable.setdefault(ref.assetId, {})[image.id] = "参考图文件丢失"
                    elif image.identityMasterId and not asset_identity_master_file_path(
                            project_id, ref.assetId, image.identityMasterId):
                        unavailable.setdefault(ref.assetId, {})[image.id] = "绑定的身份母版丢失"
        return VideoProductionPlanOut(
            segments=segments,
            episodeVersions={r["episode_number"]:board_version(r) for r in storyboard_rows},
            legacyEpisodeNumbers=legacy, promptSources=sources,
            unavailableImages=unavailable,
            sourceNotes={item.id: item.sourceNotes for item in items if item.sourceNotes},
            assetIssues={item.id: item.assetIssues for item in items if item.assetIssues},
            batchItemIds=[item.id for item in batch_items], batchIssue=batch_issue, batchSubmitted=bool(submitted),
            h3BlockedStarts=blocked_starts,
            continuation=continuation,
            directorRevision=selection.directorRevision if current else None,
            directorAudio=selection.directorAudio if current else False,
            projectId=project_id,
            items=items,
            selectedItemIds=[
                item_id for item_id in selection.selectedItemIds if item_id in item_ids
            ],
            referenceImageIds=selection.referenceImageIds,
            storyboardUpdatedAt=storyboard_updated_at,
            assetLibraryUpdatedAt=asset_library_updated_at,
            current=current,
            confirmedAt=saved_plan["updated_at"] if saved_plan else None,
        )

    def check_saved_plan(connection, project_id, request):
        # A missing field denotes a legacy client. Explicit null means no plan existed on load.
        if "expectedPlanUpdatedAt" not in request.model_fields_set:
            return
        row = connection.execute("SELECT updated_at FROM video_production_plans WHERE project_id=?",
                                 (project_id,)).fetchone()
        if (row[0] if row else None) != request.expectedPlanUpdatedAt:
            raise HTTPException(409, "另一窗口已更新生产清单，请刷新资料并核对所选镜头。本次未覆盖或提交。")

    @application.post(
        "/api/projects/{project_id}/video-plan",
        response_model=VideoProductionPlanOut,
    )
    def confirm_video_production_plan(
        project_id: str, payload: VideoPlanConfirm
    ) -> VideoProductionPlanOut:
        storyboard_rows, asset_row, _ = video_plan_inputs(project_id)
        validate_episode_focus(payload.episodeFocus, project_id, storyboard_rows, payload.itemIds)
        items, storyboard_updated_at, asset_library_updated_at = (
            build_current_video_plan(storyboard_rows, asset_row)
        )
        items_by_id = {item.id: item for item in items}
        if any(item_id not in payload.itemIds for item_id in payload.referenceImageIds):
            raise HTTPException(
                status_code=422, detail="状态参考图只能为本次选中的镜头组设置"
            )
        for item_id in payload.itemIds:
            item = items_by_id.get(item_id)
            if item is None:
                raise HTTPException(status_code=404, detail="生产清单包含不存在的镜头组")
            if not item.ready:
                raise HTTPException(
                    status_code=409,
                    detail=f"第 {item.episodeNumber} 集镜头组 {item.groupIndex} 尚未就绪",
                )
            for reference in item.assetReferences:
                if reference.requiresStateSelection and not payload.referenceImageIds.get(item_id, {}).get(reference.assetId):
                    raise HTTPException(409, f"{reference.name} 在本批有多个状态，请为镜头组 {item.groupIndex} 明确选择图片")
            references_by_asset = {
                reference.assetId: reference for reference in item.assetReferences
            }
            for asset_id, image_id in payload.referenceImageIds.get(
                item_id, {}
            ).items():
                reference = references_by_asset.get(asset_id)
                if reference is None:
                    raise HTTPException(
                        status_code=422,
                        detail=f"镜头组 {item.groupIndex} 不包含所选资产",
                    )
                if image_id not in {
                    image.id for image in reference.availableImages
                }:
                    raise HTTPException(
                        status_code=422,
                        detail=f"{reference.name} 的状态参考图无效",
                    )
        now = utc_now()
        selection = VideoPlanSelectionPayload(
            directorRevision=payload.directorRevision, directorAudio=payload.directorAudio,
            selectedItemIds=payload.itemIds,
            referenceImageIds=payload.referenceImageIds,
        )
        apply_video_reference_image_ids(items, selection.referenceImageIds)
        selected = [items_by_id[key] for key in selection.selectedItemIds]
        pinned = video_image_digests(project_id, selected)
        with connect(database_path) as connection:
            connection.execute("BEGIN IMMEDIATE")
            if payload.episodeFocus:
                fresh = connection.execute("SELECT * FROM project_storyboards WHERE project_id=? AND episode_number=?",
                                           (project_id, payload.episodeFocus.episodeNumber)).fetchall()
                validate_episode_focus(payload.episodeFocus, project_id, fresh, payload.itemIds)
            check_saved_plan(connection, project_id, payload)
            versions = connection.execute("""SELECT MAX(updated_at),
                (SELECT updated_at FROM project_assets WHERE project_id=?)
                FROM project_storyboards WHERE project_id=?""", (project_id, project_id)).fetchone()
            if (tuple(versions) != (storyboard_updated_at, asset_library_updated_at)
                    or payload.storyboardUpdatedAt not in (None, storyboard_updated_at)
                    or payload.assetLibraryUpdatedAt not in (None, asset_library_updated_at)):
                raise HTTPException(409, "分镜或资产已更新，请刷新资料后重新选择。未覆盖已有清单。")
            director.reviewed_tracks(connection, resolved_data_dir, project_id,
                                     selection.directorRevision, selection.directorAudio)
            connection.execute(
                """
                INSERT INTO video_production_plans (
                    project_id, payload, storyboard_updated_at,
                    asset_library_updated_at, updated_at
                ) VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(project_id) DO UPDATE SET
                    payload = excluded.payload,
                    storyboard_updated_at = excluded.storyboard_updated_at,
                    asset_library_updated_at = excluded.asset_library_updated_at,
                    updated_at = excluded.updated_at
                """,
                (
                    project_id,
                    json.dumps(dict(selection.model_dump(), imageDigests=pinned)),
                    storyboard_updated_at,
                    asset_library_updated_at,
                    now,
                ),
            )
            connection.execute(
                "UPDATE projects SET stage = 'video', updated_at = ? WHERE id = ?",
                (now, project_id),
            )
        # Keep batch boundaries and prior submissions visible after a manual save.
        return get_video_production_plan(project_id)

    @application.post("/api/projects/{pid}/film/production/{bid}/resume")
    def resume_film_production(pid: str, bid: str, request: production.Resume, background: BackgroundTasks):
        """Explicitly continue one interrupted batch, never all project tasks."""
        with video_submission_lock, connect(database_path) as db:
            db.execute("BEGIN IMMEDIATE")
            status = production.progress(db, pid)
            if not status or status["batchId"] != bid:
                raise HTTPException(404, "当前项目没有此制作批次")
            if (status["active"] or status["unknown"] or status["interrupted"] != request.expectedCount
                    or status["unsentFen"] != request.expectedFen):
                raise HTTPException(409, "原任务状态或费用已变化，请刷新核对，未重复提交")
            require_video_batch_unheld(db, pid, bid)
            if status["unsent"]:
                production.require_current(db, pid, bid)
                settings = db.execute("SELECT base_url,model FROM model_settings WHERE kind='video'").fetchone()
                profile = happywan.selected(resolved_data_dir, *settings) if settings else None
                if not profile:
                    raise HTTPException(409, "当前视频模型配置不可用。")
                for row in db.execute("""SELECT j.plan_item_id,r.profile FROM video_generation_jobs j
                    JOIN api_video_requests r ON j.id=r.job_id WHERE j.project_id=? AND j.batch_id=?
                    AND j.status='interrupted' AND COALESCE(j.provider_task_id,'')=''""",(pid,bid)):
                    if profile != happywan.Profile.model_validate_json(row["profile"]):
                        raise HTTPException(409, "视频模型或当前报价已变化，请检查原批次设置")
                    production.assert_known(db, pid, set(row["plan_item_id"].split("+")))
            count = db.execute("""UPDATE video_generation_jobs SET status='queued',error='',updated_at=?
                WHERE project_id=? AND batch_id=? AND backend='api' AND status='interrupted'
                AND id IN (SELECT job_id FROM api_video_requests WHERE pending=0)""",(utc_now(),pid,bid)).rowcount
            if count != request.expectedCount:
                raise HTTPException(409, "视频任务状态已变化，请刷新后继续")
        background.add_task(process_video_batch,bid)
        return {"resumed":count}

    @application.get("/api/projects/{project_id}/video-plan/receipts/{request_id}")
    def read_video_receipt(project_id: str, request_id: UUID):
        # Local acknowledgement only. Never poll the provider or dispatch work here.
        with connect(database_path) as db:
            row = queue_receipt(db, project_id, request_id)
        state = "accepted" if row else "checking" if video_submission_lock.locked() else "unconfirmed"
        return JSONResponse({"state": state, "count": row["job_count"] if row else 0},
                            headers={"Cache-Control": "no-store"})

    def existing_video_jobs(db, pid, bid):
        rows = db.execute("""SELECT * FROM video_generation_jobs
            WHERE project_id=? AND batch_id=? ORDER BY created_at,rowid""", (pid, bid)).fetchall()
        if not rows:
            raise HTTPException(409, "已有提交记录但无法读取任务，请核对任务中心。")
        return rows

    def verify_existing_audio(db, pid, payload, items, rows):
        # Older fingerprints predate director audio. Do not silently reuse a
        # different recording, or bill for a new batch on an ambiguous retry.
        tracks = director.reviewed_tracks(db, resolved_data_dir, pid,
                                          payload.directorRevision, payload.directorAudio)
        by_id = {item.id: item for item in items}
        current = video_image_digests(pid, items)
        for row in rows:
            stored = json.loads(row["reference_assets"])
            if any(ref.get("localSha256") and current.get(ref["logicalId"]) != ref["localSha256"] for ref in stored):
                raise HTTPException(409, "已有任务的参考图与当前内容不同，请核对任务中心。本次未重新提交。")
            previous = [ref for ref in stored if ref.get("kind") == "audio"]
            requested = []
            if tracks:
                director.bind_audio([by_id[key] for key in row["plan_item_id"].split("+")], requested, "", tracks)
            if previous != requested:
                raise HTTPException(409, "这组镜头已有不同配音的任务，请先在任务中心核对。本次未重新提交。")

    @application.post(
        "/api/projects/{project_id}/video-plan/queue",
        response_model=list[ProjectTaskOut],
    )
    def queue_video_production_plan(
        project_id: str, background_tasks: BackgroundTasks, payload: VideoQueueRequest | None = None,
    ) -> list[ProjectTaskOut]:
        with video_submission_lock:
            if payload and payload.requestId:
                with connect(database_path) as db:
                    previous = queue_receipt(db, project_id, payload.requestId)
                    if previous:
                        if previous["digest"] != queue_digest(payload):
                            raise HTTPException(409, "本次提交编号已用于另一份清单，请核对任务中心。")
                        return [row_to_video_generation_task(row) for row in
                                existing_video_jobs(db, project_id, previous["batch_id"])]
            return enqueue_video_production_plan(project_id, background_tasks, payload)

    def enqueue_video_production_plan(project_id, background_tasks, payload, *, fill=None):
        require_valid_published_scope(project_id)
        continuation = None
        continuation_data = None
        if payload and payload.continuation and (payload.itemIds is not None or payload.testClipCount or payload.replaceRejectedBatch):
            raise HTTPException(422,'整集续做不能混用重制、测试数量或手动选组')
        if payload and payload.testEpisodeNumber is not None:
            if (not payload.testClipCount or not payload.expectedScopeIds
                    or "expectedPlanUpdatedAt" not in payload.model_fields_set
                    or payload.replaceRejectedBatch or payload.continuation or fill):
                raise HTTPException(422, "分集试片需要明确集数、试片范围和清单版本，不能混用续做或整批重制。")
        if payload and payload.testClipCount and payload.itemIds is not None:
            raise HTTPException(422,'少量效果测试只能从本批第一组开始，不能混用手动选组')
        with connect(database_path) as connection:
            if payload and payload.replaceRejectedBatch:
                if payload.itemIds is not None:raise HTTPException(409,'人物纠正需要从本批首组重新制作，不能继承旧片的错误终帧')
                if not connection.execute('SELECT 1 FROM video_batch_holds WHERE project_id=? AND batch_id=?',(project_id,payload.replaceRejectedBatch)).fetchone():raise HTTPException(409,'待纠正的批次不属于本项目或未被暂停')
            elif not (payload and payload.continuation):
                latest=connection.execute('SELECT batch_id FROM video_generation_jobs WHERE project_id=? ORDER BY created_at DESC, rowid DESC LIMIT 1',(project_id,)).fetchone()
                if latest:require_video_batch_unheld(connection,project_id,latest['batch_id'])
        storyboard_rows, asset_row, saved_plan = video_plan_inputs(project_id)
        all_plan_items, storyboard_version, asset_version = build_current_video_plan(storyboard_rows, asset_row)
        if payload and payload.episodeFocus:
            if ("expectedPlanUpdatedAt" not in payload.model_fields_set or not payload.expectedScopeIds
                    or payload.replaceRejectedBatch or fill
                    or (not payload.itemIds and not payload.testEpisodeNumber and not payload.continuation)):
                raise HTTPException(422, "单集制作需要明确选择本集镜头，不能替换整批任务。")
            validate_episode_focus(payload.episodeFocus, project_id, storyboard_rows, payload.expectedScopeIds)
        saved_only = payload is None
        if saved_only:
            # Legacy clients submit the saved selection with an empty POST body.
            # Use the same version checks and duplicate protection as the editor.
            if not saved_plan:
                raise HTTPException(409, "请先保存当前版本的视频生产清单")
            saved = VideoPlanSelectionPayload.model_validate_json(saved_plan["payload"])
            payload = VideoQueueRequest(autoPrepare=True, itemIds=saved.selectedItemIds,
                directorRevision=saved.directorRevision, directorAudio=saved.directorAudio,
                storyboardUpdatedAt=saved_plan["storyboard_updated_at"],
                assetLibraryUpdatedAt=saved_plan["asset_library_updated_at"],
                referenceImageIds=saved.referenceImageIds)
        if payload.storyboardUpdatedAt != storyboard_version or payload.assetLibraryUpdatedAt != asset_version:
            raise HTTPException(409, '分镜或资产已更新，请刷新后再生成，未提交任何任务')
        with connect(database_path) as connection:
            scoped_items, scope_issue = current_batch_scope(connection, project_id, all_plan_items)
            if fill:
                if scope_issue:
                    raise HTTPException(409, scope_issue)
                apply_video_reference_image_ids(scoped_items, fill["refs"])
            if payload.continuation:
                backend_row=connection.execute("SELECT model FROM model_settings WHERE kind='video-backend'").fetchone()
                if not backend_row or backend_row['model']!='comfyui':raise HTTPException(409,'整集续做目前只支持H3通道')
                if saved_plan and saved_plan['storyboard_updated_at']==storyboard_version and saved_plan['asset_library_updated_at']==asset_version:
                    apply_video_reference_image_ids(all_plan_items,json.loads(saved_plan['payload']).get('referenceImageIds',{}))
                continuation,continuation_data,selected_items=source_context(connection,project_id,payload.continuation.sourceBatchId,scoped_items,storyboard_version,asset_version,resolved_data_dir)
                if continuation['sourceFingerprint']!=payload.continuation.sourceFingerprint:
                    raise HTTPException(409,'来源片段或验收状态已变化，请刷新后续做')
        if payload.continuation:
            pass  # The server determines precisely the remainder of one episode.
        elif payload.testEpisodeNumber is not None:
            # Derive the prefix independently. No arbitrary item IDs, no crossing
            # the episode boundary, and no fallback to the start of the season.
            selected_items = sorted(
                (i for i in scoped_items if i.episodeNumber == payload.testEpisodeNumber),
                key=lambda item: item.groupIndex,
            )[:payload.testClipCount]
            if [i.groupIndex for i in selected_items] != list(range(1, payload.testClipCount + 1)):
                raise HTTPException(409, "本批没有该集的完整试片开头，请刷新后重新核对。")
        elif payload.itemIds is None:
            if scope_issue: raise HTTPException(409, scope_issue)
            selected_items = scoped_items
        else:
            requested = set(payload.itemIds)
            selected_items = [item for item in all_plan_items if item.id in requested]
            if len(selected_items) != len(payload.itemIds):
                raise HTTPException(422, '所选镜头重复或已不存在，请刷新后重试')
        if not selected_items:
            raise HTTPException(409, '本批还没有可生成的分镜')
        if payload.testClipCount:
            selected_items = sorted(selected_items,key=lambda item:(item.episodeNumber,item.groupIndex))
            if len(selected_items)<payload.testClipCount:
                raise HTTPException(409,'本批分镜不足所选测试数量，请刷新后重选')
            selected_items=selected_items[:payload.testClipCount]
        by_id = {item.id:item for item in selected_items}
        if (payload.expectedScopeIds is not None and
                (len(payload.expectedScopeIds) != len(selected_items) or set(payload.expectedScopeIds) != set(by_id))):
            raise HTTPException(409, "本批镜头与页面选择不一致，请刷新资料后重新核对。本次未提交。")
        for item_id, choices in payload.referenceImageIds.items():
            item = by_id.get(item_id)
            if item is None: raise HTTPException(422, '状态图不属于本次镜头组')
            refs = {ref.assetId:ref for ref in item.assetReferences}
            for asset_id, image_id in choices.items():
                if asset_id not in refs or image_id not in {image.id for image in refs[asset_id].availableImages}:
                    raise HTTPException(422, '所选状态图不属于本项目镜头资产')
        apply_video_reference_image_ids(selected_items, payload.referenceImageIds)
        for item in selected_items:
            if not item.ready:
                raise HTTPException(409, f'第 {item.episodeNumber} 集第 {item.groupIndex} 组：' + '；'.join(item.blockingReasons))
            for ref in item.assetReferences:
                if ref.requiresStateSelection: raise HTTPException(409, f'第 {item.episodeNumber} 集第 {item.groupIndex} 组的 {ref.name} 有多个状态，请在镜头详情选一次参考图')
        # Duplicate detection precedes credentials/cloud preflight: refreshing
        # or retrying a response cannot spend text or GPU resources twice.
        with connect(database_path) as connection:
            backend_row = connection.execute("SELECT model FROM model_settings WHERE kind='video-backend'").fetchone()
            continuation_signature=fill['fingerprint'] if fill else continuation['sourceFingerprint'] if continuation else None
            fingerprint = submission_fingerprint(storyboard_version, asset_version, selected_items, video_signature(connection, backend_row), payload.replaceRejectedBatch,continuation_signature)
            existing = find_video_submission(connection,project_id,storyboard_version,asset_version,selected_items,video_signature(connection, backend_row),payload.replaceRejectedBatch,continuation_signature)
            if existing:
                previous = existing_video_jobs(connection, project_id, existing["batch_id"])
                verify_existing_audio(connection, project_id, payload, selected_items, previous)
                record_queue_receipt(connection, project_id, payload, existing["batch_id"])
                return [row_to_video_generation_task(row) for row in previous]
            check_saved_plan(connection, project_id, payload)
        # Validate explicit state selections before any upstream connection.
        selected_images = video_image_digests(project_id, selected_items)
        if saved_only:
            expected = json.loads(saved_plan["payload"]).get("imageDigests")
            if expected is not None and expected != selected_images:
                raise HTTPException(409, "已保存清单的参考图内容已变化，请核对后重新保存。")
        backend = video_backend_settings()
        h3_reference_count = 0
        if not backend.configured:
            raise HTTPException(status_code=409, detail="视频服务尚未配置完成，请联系管理员。")
        profile = None
        stale_quote = "模型、费用、提示词、镜头范围或参考图已变化，请重新预检。本次未提交。"
        def validated_segments(comfy, profile):
            segments = split_video_segments(selected_items, comfy, profile)
            actual = [[i.id for i in part] for part in segments]
            if payload.expectedSegments is not None and payload.expectedSegments != actual:
                raise HTTPException(409, '视频分段已变化，请刷新后重新选择。本次未提交。')
            return segments

        if payload.quoteVersion and backend.activeBackend != "api":
            raise HTTPException(409, stale_quote)
        if backend.activeBackend == "api":
            api_settings, _ = video_model_credentials()
            profile = happywan.selected(resolved_data_dir, api_settings.baseUrl, api_settings.model)
            video_batches = validated_segments(False, profile)
            tracks = []
            if payload.directorRevision is not None:
                with connect(database_path) as db:
                    db.execute("BEGIN")
                    tracks = director.reviewed_tracks(db, resolved_data_dir, project_id,
                                                      payload.directorRevision, payload.directorAudio)
            if profile:
                h8_groups = happywan.group_map(storyboard_rows)
            if payload.quoteVersion or (profile and payload.requestId):
                if not profile:
                    raise HTTPException(409, stale_quote)
                rendered = [compile_api_clip(part, h8_groups, profile, tracks)[0]
                            for part in video_batches]
                if payload.quoteVersion != quote_version(
                        profile, selected_items, storyboard_version, asset_version,
                        payload.directorRevision, payload.directorAudio, selected_images, rendered):
                    raise HTTPException(409, stale_quote)
            request_seconds = VIDEO_REQUEST_SECONDS
            require_library(api_settings.baseUrl)
            if payload.directorRevision is not None or (profile and (hosted_assets.enabled(resolved_data_dir) or providers.automatic(resolved_data_dir,profile.baseUrl))):
                status = director_inventory(project_id, selected_items, tracks, profile)
                if status and status["missing"]:
                    raise HTTPException(409, f'还有 {status["missing"]} 项参考素材待入库，请在本项目点击「准备素材」。未提交视频。')
            if profile:
                test_video_model_connection()
                request_seconds = profile.maxSeconds
            model_name = api_settings.model
            if not use_library():
                if asset_tunnel.cloudflared_path() is None:
                    raise HTTPException(
                        status_code=409, detail="尚未安装 cloudflared，无法提交本地参考素材"
                    )
                tunnel_status = asset_tunnel.status()
                if tunnel_status.running and tunnel_status.project_id != project_id:
                    raise HTTPException(status_code=409, detail="临时通道正在被其他项目使用")
        else:
            if payload.directorRevision is not None:
                with connect(database_path) as db:
                    director.reviewed_tracks(db, resolved_data_dir, project_id,
                                             payload.directorRevision, payload.directorAudio)
            video_batches = validated_segments(True, None)
            sequence_error = h3_batch_sequence_error(selected_items, all_plan_items)
            if sequence_error:
                raise HTTPException(status_code=422, detail=sequence_error)
            previous_ids = h3_previous_ids(all_plan_items)
            if not continuation:
                start = min(selected_items, key=lambda item: (item.episodeNumber, item.groupIndex))
                with connect(database_path) as db:
                    if start.id in h3_blocked_starts(db, project_id, previous_ids):
                        raise HTTPException(409, "当前所选范围缺少上一镜头组或上一集末镜头组，请先完成前序镜头或将其一起选中。")
            require_text_channel_available()
            comfy_settings = configured_comfyui_video_settings()
            require_comfyui_connection(comfy_settings)
            request_seconds = H3_REQUEST_SECONDS
            model_name = comfy_settings.model
            h3_reference_count = reference_capacity(json.loads(comfy_settings.workflowJson))
        if fill and (not profile or profile.model_dump() != fill['profile']):
            raise HTTPException(409,'视频 API 或费用已变化，请刷新后重新核对')
        if not profile and any(item.authored for item in selected_items):
            raise HTTPException(409, "当前导演稿需使用匹配的分段视频 API，请检查模型设置")
        all_plan_items_by_id = {item.id: item for item in all_plan_items}
        def check_active_video(connection):
            # Only a validated, single-episode API handoff can ignore paused
            # history that is provably disjoint. Keep live and unknown work safe.
            focus = payload.episodeFocus if backend.activeBackend == "api" else None
            for status, scope in connection.execute(
                """
                SELECT status, plan_item_id FROM video_generation_jobs
                WHERE backend = ?
                  AND (status IN ('queued', 'running')
                       OR (status = 'interrupted' AND project_id = ? AND NOT EXISTS (SELECT 1 FROM video_batch_holds h WHERE h.batch_id=video_generation_jobs.batch_id)))
                """,
                (backend.activeBackend, project_id),
            ):
                if status == "interrupted" and focus:
                    ids = (scope or "").split("+")
                    if all((m := re.fullmatch(r"e([1-9][0-9]*)-g[1-9][0-9]*", token))
                           and m[1] != str(focus.episodeNumber) for token in ids):
                        continue
                raise HTTPException(409, "已有未完成的视频任务，请先在任务中心处理")

        with connect(database_path) as connection:
            check_active_video(connection)

        batch_id = str(uuid4())
        if fill:
            actual = [([i.id for i in part], max(profile.minSeconds, sum(i.durationSeconds for i in part)),
                       happywan.compile_prompt(part, h8_groups, api_references(part), profile)) for part in video_batches]
            if actual != [(c['ids'], c['seconds'], c['prompt']) for c in fill['clips'] if not c['takeId']]:
                raise HTTPException(409, '视频分段已变化，请刷新后重新核对')
        pending_h3_jobs: dict[str, str] = {}
        with asset_library_write_lock, connect(database_path) as connection:
            connection.execute('BEGIN IMMEDIATE')
            check_active_video(connection)
            check_saved_plan(connection, project_id, payload)
            current_backend = connection.execute("SELECT model FROM model_settings WHERE kind='video-backend'").fetchone()
            if (current_backend["model"] if current_backend else "api") != backend.activeBackend:
                raise HTTPException(409, stale_quote)
            if backend.activeBackend == "api":
                config = connection.execute("SELECT base_url, model FROM model_settings WHERE kind='video'").fetchone()
                if (not config or config["model"] != api_settings.model
                        or config["base_url"].rstrip("/") != api_settings.baseUrl.rstrip("/")
                        or happywan.selected(resolved_data_dir, config["base_url"], config["model"]) != profile):
                    raise HTTPException(409, stale_quote)
            voices = director.reviewed_tracks(connection, resolved_data_dir, project_id,
                payload.directorRevision, payload.directorAudio)
            if voices and (not profile or not (providers.automatic(resolved_data_dir,profile.baseUrl) or hosted_assets.enabled(resolved_data_dir))):
                raise HTTPException(409, "音频参考需要支持音色的模型和平台素材库，请取消附带配音或联系管理员。")
            production.assert_known(connection, project_id, {item.id for item in selected_items})
            # Recheck versions after potentially slow cloud connectivity checks.
            if video_image_digests(project_id, selected_items) != selected_images:
                raise HTTPException(409, stale_quote)
            current_assets = connection.execute(
                "SELECT * FROM project_assets WHERE project_id=?", (project_id,)).fetchone()
            current_boards = connection.execute(
                "SELECT * FROM project_storyboards WHERE project_id=? ORDER BY episode_number", (project_id,)).fetchall()
            if current_assets != asset_row or current_boards != storyboard_rows:
                raise HTTPException(409, '分镜或资产已更新，请刷新后再生成，未提交任何任务')
            if fill:
                fresh = cut_preview(connection, project_id, scoped_items, h8_groups, profile,
                                    (storyboard_version, asset_version))
                if fresh["fingerprint"] != fill["fingerprint"]:
                    raise HTTPException(409, "可沿用的视频或设置已变化，请刷新后再继续")
                film_cut.save(connection, resolved_data_dir, project_id, batch_id, fill["sources"], utc_now())
            if continuation:
                fresh,_,_=source_context(connection,project_id,continuation['sourceBatchId'],scoped_items,storyboard_version,asset_version,resolved_data_dir)
                if fresh['sourceFingerprint']!=continuation['sourceFingerprint']:
                    raise HTTPException(409,'来源片段已变化，未提交续做任务')
                connection.execute('INSERT INTO video_batch_continuations VALUES(?,?,?,?,?)',
                                   (batch_id,project_id,continuation['sourceBatchId'],json.dumps(continuation_data,ensure_ascii=False),utc_now()))
            # A preview is not a replacement for the user's production list.
            # Its actual scope and chosen references are frozen in the jobs.
            # A one-episode handoff is temporary. Only explicit Save may replace
            # a production list from another episode or from director mode.
            if not saved_only and not ((payload.testClipCount or payload.episodeFocus) and saved_plan):
                selection = VideoPlanSelectionPayload(directorRevision=payload.directorRevision,
                    directorAudio=payload.directorAudio, selectedItemIds=[item.id for item in selected_items], referenceImageIds={item.id:{ref.assetId:ref.imageId for ref in item.assetReferences} for item in selected_items})
                if fill:
                    selection.referenceImageIds.update(fill["refs"])
                if continuation:
                    reused_ids={clip['planItemId'] for clip in continuation_data['clips']}
                    selection.referenceImageIds.update({item.id:{ref.assetId:ref.imageId for ref in item.assetReferences} for item in scoped_items if item.id in reused_ids})
                connection.execute('''INSERT INTO video_production_plans(project_id,payload,storyboard_updated_at,asset_library_updated_at,updated_at) VALUES(?,?,?,?,?)
                    ON CONFLICT(project_id) DO UPDATE SET payload=excluded.payload,storyboard_updated_at=excluded.storyboard_updated_at,asset_library_updated_at=excluded.asset_library_updated_at,updated_at=excluded.updated_at''', (project_id,json.dumps(dict(selection.model_dump(), imageDigests=selected_images)),storyboard_version,asset_version,utc_now()))
            connection.execute('INSERT INTO video_batch_submissions VALUES(?,?,?,?)', (batch_id,project_id,fingerprint,utc_now()))
            record_queue_receipt(connection, project_id, payload, batch_id)
            if payload.autoExport:
                request_auto_export(connection,project_id,batch_id,utc_now)
                if profile:
                    production.register(connection, project_id, batch_id, utc_now(), storyboard_version, asset_version)
            for items in video_batches:
                now = utc_now()
                job_id = str(uuid4())
                first_item = items[0]
                job_seconds = int(sum(item.durationSeconds for item in items)) if backend.activeBackend=='comfyui' else request_seconds
                if profile:
                    clip, references = compile_api_clip(items, h8_groups, profile, voices)
                    compiled, job_seconds, price = clip["prompt"], clip["seconds"], clip["priceFen"]
                    connection.execute('INSERT INTO api_video_requests(job_id,profile,estimate_fen) VALUES(?,?,?)',
                                       (job_id, profile.model_dump_json(), price))
                else:
                    references = api_references(items)
                if backend.activeBackend == "comfyui" and (
                    first_item.groupIndex > 1 or first_item.episodeNumber > 1
                ):
                    previous_plan_item_id = previous_ids[first_item.id]
                    pending_previous_id = pending_h3_jobs.get(previous_plan_item_id)
                    if pending_previous_id:
                        previous_job = {"id": pending_previous_id, "plan_item_id": previous_plan_item_id}
                    elif continuation and first_item.groupIndex > 1:
                        clip = continuation_data["clips"][-1]
                        previous_job = {"id": clip["id"], "plan_item_id": clip["planItemId"]}
                    else:
                        previous_job = connection.execute(
                            """SELECT id, plan_item_id FROM video_generation_jobs
                               WHERE project_id=? AND plan_item_id=? AND status='completed'
                               ORDER BY updated_at DESC LIMIT 1""",
                            (project_id, previous_plan_item_id),
                        ).fetchone()
                    if previous_job is None:
                        raise HTTPException(
                            status_code=409,
                            detail="请先完成并验收上一镜头组或上一集末镜头组，再生成当前 H3 视频",
                        )
                    previous_item = all_plan_items_by_id.get(
                        previous_job["plan_item_id"]
                    )
                    if h3_plan_items_share_scene(previous_item, first_item):
                        video_dir = (
                            resolved_data_dir / "generated" / project_id / "videos"
                        )
                        previous_frame = (
                            video_dir / f"{previous_job['id']}-last-frame.png"
                        )
                        if not pending_previous_id and not project_media.size(previous_frame, video_dir.parent):
                            previous_video = video_dir / f"{previous_job['id']}.mp4"
                            if project_media.size(previous_video, video_dir.parent):
                                extract_video_terminal_frame(
                                    previous_video, previous_frame
                                )
                        if not pending_previous_id and not project_media.size(previous_frame, video_dir.parent):
                            raise HTTPException(
                                status_code=409,
                                detail="上一镜头组缺少稳定终帧，暂不能生成下一条视频",
                            )
                        references.insert(
                            0,
                            {
                                "logicalId": f"continuity:{previous_job['id']}",
                                "assetId": "",
                                "imageId": previous_job["id"],
                                "name": (
                                    "上一镜头组 "
                                    f"{first_item.groupIndex - 1} 稳定终帧"
                                    if first_item.groupIndex > 1
                                    else (
                                        "上一集末镜头组 "
                                        f"{previous_job['plan_item_id']} 稳定终帧"
                                    )
                                ),
                                "role": "continuity",
                                "sourceJobId": previous_job["id"],
                                "itemIds": [item.id for item in items],
                            },
                        )
                if backend.activeBackend == "comfyui":
                    priority_text = "\n".join(
                        f"{item.purpose}\n{item.prompt}" for item in items
                    )
                    full_references = references
                    try:references = fit_h3_references(references,h3_reference_count,priority_text)
                    except ValueError as error:raise HTTPException(409,str(error)) from error
                    audit = reference_audit(full_references,references)
                else:
                    for ref in references:
                        if ref["logicalId"] in selected_images:
                            ref["localSha256"] = selected_images[ref["logicalId"]]
                last_item = items[-1]
                group_label = (
                    str(first_item.groupIndex)
                    if len(items) == 1
                    else f"{first_item.groupIndex}–{last_item.groupIndex}"
                )
                connection.execute(
                    """
                    INSERT INTO video_generation_jobs (
                        id, project_id, batch_id, plan_item_id, title, prompt,
                        seconds, aspect_ratio, reference_assets, model, backend, status,
                        created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'queued', ?, ?)
                    """,
                    (
                        job_id,
                        project_id,
                        batch_id,
                        "+".join(item.id for item in items),
                        ("效果测试 · " if payload and payload.testClipCount else "") + f"第 {first_item.episodeNumber} 集 · 镜头组 {group_label}（{job_seconds}秒）",
                        (
                            "视频提示词待后台编译（任务与进度已保存）"
                            if backend.activeBackend == "comfyui"
                            else compiled if profile else build_video_batch_prompt(
                                items, request_seconds, model_name
                            )
                        ),
                        job_seconds,
                        first_item.aspectRatio,
                        json.dumps(references, ensure_ascii=False),
                        model_name,
                        backend.activeBackend,
                        now,
                        now,
                    ),
                )
                if backend.activeBackend == "comfyui":
                    snapshot = dict(items=[item.model_dump() for item in items], standard=json.loads(asset_row['payload']).get('standard',{}), referenceAudit=audit)
                    snapshot["imageDigests"] = {r["logicalId"]: selected_images[r["logicalId"]]
                                                for r in full_references if r["logicalId"] in selected_images}
                    snapshot['assetContracts']=reference_asset_contracts(json.loads(asset_row['payload']),references)
                    if snapshot['standard'].get('visualStandard','live-action')=='live-action':
                        snapshot['promptTemplate']=user_h3_template_info()
                    connection.execute('INSERT INTO video_prompt_snapshots(job_id,payload) VALUES(?,?)', (job_id,json.dumps(snapshot,ensure_ascii=False)))
                    pending_h3_jobs[first_item.id] = job_id
            rows = connection.execute(
                """
                SELECT * FROM video_generation_jobs
                WHERE batch_id = ? ORDER BY created_at, rowid
                """,
                (batch_id,),
            ).fetchall()
        background_tasks.add_task(process_video_batch, batch_id)
        return [row_to_video_generation_task(row) for row in rows]

    @application.post(
        "/api/projects/{project_id}/asset-tunnel",
        response_model=AssetTunnelStatusOut,
    )
    def start_asset_tunnel(project_id: str) -> AssetTunnelStatusOut:
        if use_library():
            raise HTTPException(409, "平台只使用服务商素材库，临时通道已停用")
        selected_items = selected_video_plan_items(project_id)
        files = video_reference_files(project_id, selected_items)
        try:
            asset_tunnel.start(project_id, files)
        except FileNotFoundError as error:
            raise HTTPException(
                status_code=409,
                detail="尚未安装 cloudflared，无法开启临时公网通道",
            ) from error
        except (OSError, RuntimeError, ValueError) as error:
            raise HTTPException(status_code=502, detail=str(error)) from error
        return asset_tunnel_status()

    @application.delete(
        "/api/projects/{project_id}/asset-tunnel",
        response_model=AssetTunnelStatusOut,
    )
    def stop_asset_tunnel(project_id: str) -> AssetTunnelStatusOut:
        if asset_tunnel is None:
            return asset_tunnel_status()
        status = asset_tunnel.status()
        if status.running and status.project_id != project_id:
            raise HTTPException(status_code=409, detail="临时通道正在被其他项目使用")
        asset_tunnel.stop()
        return asset_tunnel_status()

    @application.get(
        "/api/projects/{project_id}/assets", response_model=AssetLibraryOut | None
    )
    def get_asset_library(project_id: str) -> AssetLibraryOut | None:
        with connect(database_path) as connection:
            project = connection.execute(
                "SELECT id FROM projects WHERE id = ?", (project_id,)
            ).fetchone()
            if project is None:
                raise HTTPException(status_code=404, detail="项目不存在")
            row = connection.execute(
                "SELECT * FROM project_assets WHERE project_id = ?", (project_id,)
            ).fetchone()
        return row_to_asset_library(row) if row else None

    @application.get(
        "/api/projects/{project_id}/assets/batch-plan",
        response_model=AssetBatchPlanOut | None,
    )
    def get_asset_batch_plan(project_id: str) -> AssetBatchPlanOut | None:
        with connect(database_path) as connection:
            project = connection.execute(
                "SELECT id FROM projects WHERE id = ?", (project_id,)
            ).fetchone()
            if project is None:
                raise HTTPException(status_code=404, detail="项目不存在")
            asset_row = connection.execute(
                "SELECT updated_at FROM project_assets WHERE project_id = ?",
                (project_id,),
            ).fetchone()
            plan_row = connection.execute(
                "SELECT * FROM asset_batch_plans WHERE project_id = ?",
                (project_id,),
            ).fetchone()
        if plan_row is None:
            return None
        if asset_row is None:
            raise HTTPException(status_code=409, detail="资产库不存在，不能读取生产清单")
        return row_to_asset_batch_plan(plan_row, asset_row["updated_at"])

    @application.post(
        "/api/projects/{project_id}/assets/batch-plan",
        response_model=AssetBatchPlanOut,
    )
    def confirm_asset_batch_plan(
        project_id: str, request: AssetBatchPlanCreate
    ) -> AssetBatchPlanOut:
        with connect(database_path) as connection:
            screenplay_row = connection.execute(
                "SELECT status, updated_at FROM project_screenplays WHERE project_id = ?",
                (project_id,),
            ).fetchone()
            asset_row = connection.execute(
                "SELECT * FROM project_assets WHERE project_id = ?", (project_id,)
            ).fetchone()
        if screenplay_row is None or screenplay_row["status"] != "approved":
            raise HTTPException(status_code=409, detail="剧本未确认，不能确认批量生产清单")
        if asset_row is None:
            raise HTTPException(status_code=404, detail="请先从剧本整理资产")
        if asset_row["screenplay_updated_at"] != screenplay_row["updated_at"]:
            raise HTTPException(status_code=409, detail="剧本已更新，请重新整理资产")

        library = AssetLibraryPayload.model_validate(json.loads(asset_row["payload"]))
        expected_signature = asset_standard_signature(library.standard)
        assets_by_id = {item.id: item for item in library.items}
        selected: list[AssetItem] = []
        for asset_id in request.assetIds:
            try:
                UUID(asset_id)
            except ValueError as error:
                raise HTTPException(status_code=422, detail="生产清单包含无效资产编号") from error
            asset = assets_by_id.get(asset_id)
            if asset is None:
                raise HTTPException(status_code=404, detail="生产清单包含不存在的资产")
            if asset.status != "confirmed":
                raise HTTPException(status_code=409, detail=f"{asset.name} 尚未确认，不能加入生产清单")
            if not asset.referencePrompt.strip():
                raise HTTPException(status_code=422, detail=f"{asset.name} 的生图提示词为空")
            if asset.promptStandardSignature != expected_signature:
                raise HTTPException(
                    status_code=409,
                    detail=f"{asset.name} 尚未按当前资产标准重编提示词",
                )
            checked_card(asset, library.standard, asset_aspect_ratio(
                library.standard.visualStandard, asset.kind, asset.name, asset.visualAnchor), asset.referencePrompt)
            selected.append(asset)

        cost_samples = [
            image.cost
            for item in library.items
            for image in item.referenceImages
            if image.cost is not None
        ]
        estimated_unit_cost = (
            round(sum(cost_samples) / len(cost_samples), 4) if cost_samples else None
        )
        estimated_total_cost = (
            round(estimated_unit_cost * len(selected), 4)
            if estimated_unit_cost is not None
            else None
        )
        now = utc_now()
        payload = AssetBatchPlanPayload(
            items=[
                AssetBatchPlanItem(
                    assetId=item.id,
                    assetKind=item.kind,
                    name=item.name,
                    prompt=item.referencePrompt,
                    aspectRatio=asset_aspect_ratio(
                        library.standard.visualStandard, item.kind, item.name, item.visualAnchor
                    ),
                    existingVersionCount=len(item.referenceImages),
                )
                for item in selected
            ],
            estimatedUnitCost=estimated_unit_cost,
            estimatedTotalCost=estimated_total_cost,
            costSampleCount=len(cost_samples),
            assetLibraryUpdatedAt=asset_row["updated_at"],
            confirmedAt=now,
        )
        with connect(database_path) as connection:
            connection.execute(
                """
                INSERT INTO asset_batch_plans (project_id, payload, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(project_id) DO UPDATE SET
                    payload = excluded.payload,
                    updated_at = excluded.updated_at
                """,
                (project_id, payload.model_dump_json(), now),
            )
            saved = connection.execute(
                "SELECT * FROM asset_batch_plans WHERE project_id = ?",
                (project_id,),
            ).fetchone()
        return row_to_asset_batch_plan(saved, asset_row["updated_at"])

    @application.post(
        "/api/projects/{project_id}/assets/batch-plan/queue",
        response_model=list[ProjectTaskOut],
    )
    def queue_asset_batch_plan(
        project_id: str, background_tasks: BackgroundTasks
    ) -> list[ProjectTaskOut]:
        require_valid_published_scope(project_id)
        with connect(database_path) as automation_connection:
            assert_asset_automation_idle(automation_connection, project_id)
        settings, _ = image_model_credentials()
        with connect(database_path) as connection:
            asset_row = connection.execute(
                "SELECT * FROM project_assets WHERE project_id = ?", (project_id,)
            ).fetchone()
            plan_row = connection.execute(
                "SELECT * FROM asset_batch_plans WHERE project_id = ?", (project_id,)
            ).fetchone()
            active = connection.execute(
                """
                SELECT id FROM asset_generation_jobs
                WHERE project_id = ? AND status IN ('queued', 'running', 'interrupted')
                LIMIT 1
                """,
                (project_id,),
            ).fetchone()
        if asset_row is None:
            raise HTTPException(status_code=404, detail="资产库不存在")
        if plan_row is None:
            raise HTTPException(status_code=409, detail="请先确认批量生产清单")
        plan = row_to_asset_batch_plan(plan_row, asset_row["updated_at"])
        if not plan.current:
            raise HTTPException(status_code=409, detail="资产已更新，请重新审查并确认生产清单")
        if active is not None:
            raise HTTPException(status_code=409, detail="已有未完成的生成队列，请先处理任务中心中的任务")

        library = AssetLibraryPayload.model_validate(json.loads(asset_row["payload"]))
        expected_signature = asset_standard_signature(library.standard)
        assets_by_id = {item.id: item for item in library.items}
        for plan_item in plan.items:
            asset = assets_by_id.get(plan_item.assetId)
            if (
                asset is None
                or asset.status != "confirmed"
                or asset.referencePrompt != plan_item.prompt
                or asset.promptStandardSignature != expected_signature
            ):
                raise HTTPException(
                    status_code=409,
                    detail=f"{plan_item.name} 已发生变化，请重新确认生产清单",
                )
            checked_card(asset, library.standard, plan_item.aspectRatio, plan_item.prompt)
            if (
                asset.kind == "character"
                and not is_collective_character(asset.kind, asset.name, asset.visualAnchor)
                and asset.referenceImages
            ):
                raise HTTPException(
                    status_code=409,
                    detail=f"{asset.name} 已有资产卡，后续版本请使用剧情状态图生成",
                )

        # Check the saved channel once before concurrent paid submissions.
        # Never hold a SQLite write lock while waiting on the provider.
        if check_image_batch().updatedAt != settings.updatedAt:
            raise HTTPException(409,"图像配置已变化，请刷新后核对。")
        batch_id = str(uuid4())
        with connect(database_path) as connection:
            connection.execute("BEGIN IMMEDIATE")
            assert_asset_automation_idle(connection,project_id)
            if (connection.execute("SELECT * FROM project_assets WHERE project_id=?",(project_id,)).fetchone()!=asset_row
                or connection.execute("SELECT * FROM asset_batch_plans WHERE project_id=?",(project_id,)).fetchone()!=plan_row
                or connection.execute("SELECT 1 FROM asset_generation_jobs WHERE project_id=? AND status IN ('queued','running','interrupted')",(project_id,)).fetchone()):
                raise HTTPException(409,"预检期间资产、清单或队列已更新，请刷新核对。未提交新任务。")
            for item in plan.items:
                now = utc_now()
                connection.execute(
                    """
                    INSERT INTO asset_generation_jobs (
                        id, project_id, batch_id, asset_id, asset_kind, title,
                        prompt, aspect_ratio, model, status, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'queued', ?, ?)
                    """,
                    (
                        str(uuid4()),
                        project_id,
                        batch_id,
                        item.assetId,
                        item.assetKind,
                        f"{item.name}参考图 V{item.existingVersionCount + 1}",
                        item.prompt,
                        item.aspectRatio,
                        settings.model,
                        now,
                        now,
                    ),
                )
            rows = connection.execute(
                """
                SELECT * FROM asset_generation_jobs
                WHERE batch_id = ? ORDER BY created_at, rowid
                """,
                (batch_id,),
            ).fetchall()
        background_tasks.add_task(process_generation_batch, batch_id)
        return [row_to_generation_task(row) for row in rows]

    @application.get("/api/projects/{project_id}/video-takes/{task_id}")
    def video_take(project_id: str, task_id: str):
        with connect(database_path) as db:
            row = db.execute(
                "SELECT prompt, seconds, reference_assets FROM video_generation_jobs WHERE project_id=? AND id=?",
                (project_id, task_id),
            ).fetchone()
        if row is None:
            raise HTTPException(404, "本项目中没有该视频任务")
        refs = json.loads(row["reference_assets"] or "[]")
        return {"prompt": row["prompt"], "seconds": row["seconds"],
                "references": [{k: ref.get(k, "") for k in ("assetId","imageId","name","role")} for ref in refs]}

    @application.get(
        "/api/projects/{project_id}/tasks", response_model=list[ProjectTaskOut]
    )
    def get_project_tasks(project_id: str) -> list[ProjectTaskOut]:
        with connect(database_path) as connection:
            # Status and retry eligibility must come from one SQLite snapshot.
            connection.execute("BEGIN")
            project = connection.execute(
                "SELECT id FROM projects WHERE id = ?", (project_id,)
            ).fetchone()
            if project is None:
                raise HTTPException(status_code=404, detail="项目不存在")
            asset_row = connection.execute(
                "SELECT * FROM project_assets WHERE project_id = ?", (project_id,)
            ).fetchone()
            job_rows = connection.execute(
                """
                SELECT * FROM asset_generation_jobs
                WHERE project_id = ? ORDER BY created_at DESC
                """,
                (project_id,),
            ).fetchall()
            video_rows = connection.execute(
                """
                SELECT * FROM video_generation_jobs
                WHERE project_id = ? ORDER BY created_at DESC
                """,
                (project_id,),
            ).fetchall()
            holds = dict(connection.execute(
                "SELECT batch_id,reason FROM video_batch_holds WHERE project_id=?", (project_id,)
            ))
            guarded = {row[0] for row in connection.execute(
                "SELECT job_id FROM image_submission_guard WHERE project_id=?", (project_id,)
            )}
            pending = {row[0] for row in connection.execute(
                """SELECT r.job_id FROM api_video_requests r
                   JOIN video_generation_jobs j ON j.id=r.job_id
                   WHERE j.project_id=? AND r.pending=1""", (project_id,)
            )}
            prepared = {row[0] for row in connection.execute(
                "SELECT batch_id FROM prepared_films WHERE project_id=?", (project_id,)
            )} if use_library() else set()
        jobs = [row_to_generation_task(row) for row in job_rows]
        for task in jobs:
            if task.status in ("interrupted", "failed") and task.id in guarded:
                task.recoveryBlock = "unknown"
        failed = {row["batch_id"] for row in video_rows if row["status"] == "failed"}
        video_jobs = []
        for row in video_rows:
            task = row_to_video_generation_task(row)
            task.holdReason = holds.get(task.batchId, "")
            if task.status in ("interrupted", "failed") and task.id in pending:
                task.recoveryBlock = "unknown"
            elif task.status == "failed" and task.batchId in prepared:
                task.recoveryBlock = "refund"
            elif task.status == "interrupted" and row["backend"] == "comfyui" and task.batchId in failed:
                task.recoveryBlock = "predecessor"
            video_jobs.append(task)
        job_ids = {task.id for task in jobs}
        images = asset_library_tasks(asset_row) if asset_row else []
        versions = {(image.assetId, image.id): image for image in images}
        # An imported image can take the originally planned slot during a retry.
        for task in jobs:
            saved = versions.get((task.assetId, task.id))
            if task.status == "completed" and saved and saved.providerTaskId == task.providerTaskId:
                task.title = saved.title
        legacy = [
            task.model_copy(update={"recoveryBlock":"history"}) if task.status in ("failed","interrupted") else task
            for task in images
            if task.id not in job_ids
        ]
        return sorted(
            [*video_jobs, *jobs, *legacy],
            key=lambda task: task.createdAt,
            reverse=True,
        )

    @application.post(
        "/api/projects/{project_id}/tasks/{task_id}/retry",
        response_model=ProjectTaskOut,
    )
    def retry_generation_task(
        project_id: str, task_id: str, background_tasks: BackgroundTasks,
        payload: TaskRetryCheck | None = None,
    ) -> ProjectTaskOut:
        with connect(database_path) as db:
            previous = db.execute("""SELECT * FROM asset_generation_jobs WHERE id=? AND project_id=?
                AND status='failed' AND provider_task_id='' AND NOT EXISTS
                (SELECT 1 FROM image_submission_guard WHERE job_id=?)""",(task_id,project_id,task_id)).fetchone()
        if previous and re.search(r"HTTP (401|403)\b|^同批图像鉴权失败",previous["error"]):
            if payload and previous["updated_at"] != payload.expectedUpdatedAt:
                raise HTTPException(409,"任务已变化，请先刷新。")
            if check_image_batch().model != previous["model"]:
                raise HTTPException(409,"图片模型已更换，请回到资产工作台按新模型重新核对。")
        with connect(database_path) as connection:
            connection.execute("BEGIN IMMEDIATE")
            image_row = connection.execute(
                """
                SELECT * FROM asset_generation_jobs
                WHERE id = ? AND project_id = ?
                """,
                (task_id, project_id),
            ).fetchone()
            video_row = (
                connection.execute(
                    """
                    SELECT * FROM video_generation_jobs
                    WHERE id = ? AND project_id = ?
                    """,
                    (task_id, project_id),
                ).fetchone()
                if image_row is None
                else None
            )
            row = image_row or video_row
            if row is None:
                raise HTTPException(status_code=404, detail="生成任务不存在")
            if video_row is not None:require_video_batch_unheld(connection,project_id,video_row['batch_id'])
            if image_row is not None and previous is not None and image_row != previous:
                raise HTTPException(409,"预检期间任务已变化，未重试。")
            if row["status"] != "failed":
                raise HTTPException(status_code=409, detail="只有失败任务可以重新生成")
            if payload and row["updated_at"] != payload.expectedUpdatedAt:
                raise HTTPException(409, "该任务已在其他窗口更新，请刷新记录后再核对。本次未重试。")
            if image_row is not None and connection.execute(
                "SELECT 1 FROM image_submission_guard WHERE project_id=? AND job_id=?", (project_id, task_id)
            ).fetchone():
                raise HTTPException(409, "图片提交结果未知，已阻止重发，请核对服务商记录")
            if video_row is not None and video_row['backend'] == 'comfyui':
                snapshot = connection.execute('SELECT status FROM video_prompt_snapshots WHERE job_id=?', (task_id,)).fetchone()
                if snapshot and snapshot['status'] == 'pending':
                    # Check before changing any saved task. An unavailable channel
                    # must not turn one clear error into 73 paused rows again.
                    require_text_channel_available(refresh=True)
            if image_row is not None:
                connection.execute(
                    """
                    UPDATE asset_generation_jobs
                    SET status = 'queued', provider_task_id = '', result_url = '',
                        cost = NULL, error = '', attempt_count = attempt_count + 1,
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (utc_now(), task_id),
                )
                saved = connection.execute(
                    "SELECT * FROM asset_generation_jobs WHERE id = ?", (task_id,)
                ).fetchone()
            else:
                pricing = connection.execute("SELECT * FROM api_video_requests WHERE job_id=?", (task_id,)).fetchone()
                if pricing:
                    if use_library() and connection.execute(
                        "SELECT 1 FROM prepared_films WHERE project_id=? AND batch_id=?",
                        (project_id, video_row["batch_id"])).fetchone():
                        raise HTTPException(409, "请到一键成片核对原单退款并补交，不能直接重试")
                    if pricing['pending']:
                        raise HTTPException(409, '提交结果未知，已阻止重复扣费，请核对服务商订单')
                    require_library(json.loads(pricing["profile"])["baseUrl"])
                    connection.execute('UPDATE api_video_requests SET attempts=attempts+1 WHERE job_id=?', (task_id,))
                connection.execute(
                    """
                    UPDATE video_generation_jobs
                    SET status = 'queued', provider_task_id = '', result_url = '',
                        cost = NULL, error = '', attempt_count = attempt_count + 1,
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (utc_now(), task_id),
                )
                if row["backend"] == "comfyui":
                    connection.execute(
                        """
                        UPDATE video_generation_jobs
                        SET status = 'queued', error = '', updated_at = ?
                        WHERE batch_id = ? AND status = 'interrupted'
                        """,
                        (utc_now(), row["batch_id"]),
                    )
                saved = connection.execute(
                    "SELECT * FROM video_generation_jobs WHERE id = ?", (task_id,)
                ).fetchone()
        if image_row is not None:
            background_tasks.add_task(process_generation_batch, row["batch_id"])
            return row_to_generation_task(saved)
        background_tasks.add_task(process_video_batch, row["batch_id"])
        return row_to_video_generation_task(saved)

    @application.post(
        "/api/projects/{project_id}/tasks/resume",
        response_model=list[ProjectTaskOut],
    )
    def resume_generation_tasks(
        project_id: str, background_tasks: BackgroundTasks,
        payload: TaskResumeCheck | None = None,
    ) -> list[ProjectTaskOut]:
        with connect(database_path) as connection:
            connection.execute("BEGIN IMMEDIATE")
            image_rows = connection.execute(
                """
                SELECT * FROM asset_generation_jobs
                WHERE project_id = ? AND status IN ('queued', 'interrupted')
                  AND NOT EXISTS (SELECT 1 FROM image_submission_guard g WHERE g.job_id=asset_generation_jobs.id)
                ORDER BY created_at, rowid
                """,
                (project_id,),
            ).fetchall()
            video_rows = connection.execute(
                """
                SELECT * FROM video_generation_jobs
                WHERE project_id = ? AND status IN ('queued', 'interrupted')
                  AND NOT EXISTS (SELECT 1 FROM video_batch_holds h WHERE h.batch_id=video_generation_jobs.batch_id)
                  AND NOT EXISTS (SELECT 1 FROM api_video_requests r WHERE r.job_id=video_generation_jobs.id AND r.pending=1)
                  AND (backend != 'comfyui' OR NOT EXISTS (
                    SELECT 1 FROM video_generation_jobs failed
                    WHERE failed.batch_id = video_generation_jobs.batch_id
                      AND failed.status = 'failed'
                  ))
                ORDER BY created_at, rowid
                """,
                (project_id,),
            ).fetchall()
            if payload:
                eligible = [*image_rows, *video_rows]
                versions = {row["id"]:row["updated_at"] for row in eligible if row["status"] == "interrupted"}
                if len(eligible) != len(versions) or versions != payload.expectedInterrupted:
                    raise HTTPException(409, "可恢复任务已变化，请刷新记录后重新核对。本次未恢复。")
            if not image_rows and not video_rows:
                if connection.execute("SELECT 1 FROM image_submission_guard WHERE project_id=?", (project_id,)).fetchone():
                    raise HTTPException(409, "图片提交结果未知，已阻止重发，请核对服务商记录")
                raise HTTPException(status_code=409, detail="没有可恢复的生成任务")
            connection.execute(
                """
                UPDATE asset_generation_jobs
                SET status = 'queued', error = '', updated_at = ?
                WHERE project_id = ? AND status = 'interrupted'
                  AND NOT EXISTS (SELECT 1 FROM image_submission_guard g WHERE g.job_id=asset_generation_jobs.id)
                """,
                (utc_now(), project_id),
            )
            connection.execute(
                """
                UPDATE video_generation_jobs
                SET status = 'queued', error = '', updated_at = ?
                WHERE project_id = ? AND status = 'interrupted'
                  AND NOT EXISTS (SELECT 1 FROM video_batch_holds h WHERE h.batch_id=video_generation_jobs.batch_id)
                  AND NOT EXISTS (SELECT 1 FROM api_video_requests r WHERE r.job_id=video_generation_jobs.id AND r.pending=1)
                  AND (backend != 'comfyui' OR NOT EXISTS (
                    SELECT 1 FROM video_generation_jobs failed
                    WHERE failed.batch_id = video_generation_jobs.batch_id
                      AND failed.status = 'failed'
                  ))
                """,
                (utc_now(), project_id),
            )
            saved_images = connection.execute(
                """
                SELECT * FROM asset_generation_jobs
                WHERE project_id = ? AND status = 'queued'
                  AND NOT EXISTS (SELECT 1 FROM image_submission_guard g WHERE g.job_id=asset_generation_jobs.id)
                ORDER BY created_at, rowid
                """,
                (project_id,),
            ).fetchall()
            eligible_video_ids = {row["id"] for row in video_rows}
            # Do not pick up unrelated queued jobs when a sequential batch is blocked.
            saved_videos = [row for row in connection.execute(
                "SELECT * FROM video_generation_jobs WHERE project_id=? AND status='queued' ORDER BY created_at,rowid",
                (project_id,),
            ) if row["id"] in eligible_video_ids]
        for batch_id in dict.fromkeys(row["batch_id"] for row in saved_images):
            background_tasks.add_task(process_generation_batch, batch_id)
        for batch_id in dict.fromkeys(row["batch_id"] for row in saved_videos):
            background_tasks.add_task(process_video_batch, batch_id)
        return [
            *[row_to_generation_task(row) for row in saved_images],
            *[row_to_video_generation_task(row) for row in saved_videos],
        ]

    @application.get(
        "/api/projects/{project_id}/assets/{asset_id}/identity-masters/{master_id}"
    )
    def get_asset_identity_master(
        project_id: str, asset_id: str, master_id: str
    ) -> FileResponse:
        try:
            UUID(project_id)
            UUID(asset_id)
            UUID(master_id)
        except ValueError as error:
            raise HTTPException(status_code=404, detail="身份母版不存在") from error
        with connect(database_path) as connection:
            row = connection.execute(
                "SELECT * FROM project_assets WHERE project_id = ?", (project_id,)
            ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="资产库不存在")
        library = AssetLibraryPayload.model_validate(json.loads(row["payload"]))
        asset = next((item for item in library.items if item.id == asset_id), None)
        if asset is None or not any(
            master.id == master_id for master in asset.identityMasters
        ):
            raise HTTPException(status_code=404, detail="身份母版不存在")
        image_path = asset_identity_master_file_path(project_id, asset_id, master_id)
        if image_path is None:
            raise HTTPException(status_code=404, detail="本地身份母版文件不存在")
        return FileResponse(image_path)

    @application.get(
        "/api/projects/{project_id}/assets/{asset_id}/images/{image_id}"
    )
    def get_asset_reference_image(
        project_id: str, asset_id: str, image_id: str
    ) -> FileResponse:
        try:
            UUID(project_id)
            UUID(asset_id)
            UUID(image_id)
        except ValueError as error:
            raise HTTPException(status_code=404, detail="参考图不存在") from error
        with connect(database_path) as connection:
            row = connection.execute(
                "SELECT * FROM project_assets WHERE project_id = ?", (project_id,)
            ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="资产库不存在")
        library = AssetLibraryPayload.model_validate(json.loads(row["payload"]))
        asset = next((item for item in library.items if item.id == asset_id), None)
        if asset is None or not any(image.id == image_id for image in asset.referenceImages):
            raise HTTPException(status_code=404, detail="参考图不存在")
        image = asset_reference_file_path(project_id, asset_id, image_id)
        if not image:
            raise HTTPException(status_code=404, detail="本地参考图文件不存在")
        return FileResponse(image)

    prepared_film.register(application,database_path,resolved_data_dir,connect,utc_now,video_model_settings,video_backend_settings,process_video_batch,video_model_credentials,model_transport,
                           library_only=asset_tunnel is None)
    finish_automatic_exports, enqueue_local_export = register_local_exports(application,database_path,resolved_data_dir,connect,utc_now)

    @application.get("/api/projects/{project_id}/videos/{task_id}/content")
    def get_generated_video(project_id: str, task_id: str) -> FileResponse:
        try:
            UUID(project_id)
            UUID(task_id)
        except ValueError as error:
            raise HTTPException(status_code=404, detail="视频成品不存在") from error
        with connect(database_path) as connection:
            row = connection.execute(
                """
                SELECT status FROM video_generation_jobs
                WHERE id = ? AND project_id = ?
                """,
                (task_id, project_id),
            ).fetchone()
        if row is None or row["status"] != "completed":
            raise HTTPException(status_code=404, detail="视频成品不存在")
        video_path = (
            resolved_data_dir
            / "generated"
            / project_id
            / "videos"
            / f"{task_id}.mp4"
        )
        if not project_media.size(video_path, resolved_data_dir / "generated" / project_id):
            raise HTTPException(status_code=404, detail="本地视频文件不存在")
        return FileResponse(video_path, media_type="video/mp4")

    @application.post(
        "/api/projects/{project_id}/assets/extract", response_model=AssetLibraryOut
    )
    def extract_asset_library(
        project_id: str, expectedUpdatedAt: str | None = None,
        expectedScreenplayUpdatedAt: str | None = None,
        expectedStoryboardUpdatedAt: str | None = None,
    ) -> AssetLibraryOut:
        def inputs(db):
            assert_asset_automation_idle(db, project_id)
            if db.execute("SELECT 1 FROM project_trash WHERE project_id=?", (project_id,)).fetchone():
                raise HTTPException(409, "该项目已移入回收站。")
            script = db.execute(
                "SELECT * FROM project_screenplays WHERE project_id=?", (project_id,)
            ).fetchone()
            plan = db.execute(
                "SELECT * FROM project_script_plans WHERE project_id=?", (project_id,)
            ).fetchone()
            boards = db.execute(
                """SELECT episode_number, updated_at, payload FROM project_storyboards
                   WHERE project_id=? AND screenplay_updated_at=? ORDER BY episode_number""",
                (project_id, script["updated_at"] if script else ""),
            ).fetchall()
            assets = db.execute(
                "SELECT * FROM project_assets WHERE project_id=?", (project_id,)
            ).fetchone()
            return script, plan, boards, assets

        # A blank expected stamp means the editor saw no prior version.
        # Older callers may omit it, but still get the same commit-time check.
        with connect(database_path) as connection:
            connection.execute("BEGIN")
            snapshot = inputs(connection)
        screenplay_row, plan_row, storyboard_rows, previous_row = snapshot
        storyboard_updated_at = max((row["updated_at"] for row in storyboard_rows), default=None)
        stale = "剧本、分镜或资产已变化，未覆盖已有资料。请刷新后重新核对。"
        for expected, actual in (
            (expectedUpdatedAt, previous_row and previous_row["updated_at"]),
            (expectedScreenplayUpdatedAt, screenplay_row and screenplay_row["updated_at"]),
            (expectedStoryboardUpdatedAt, storyboard_updated_at),
        ):
            if expected is not None and expected != (actual or ""):
                raise HTTPException(409, stale)
        if screenplay_row is None or screenplay_row["status"] != "approved":
            raise HTTPException(status_code=409, detail="请先完成人工确认剧本")

        screenplay = ScreenplayPayload.model_validate(json.loads(screenplay_row["payload"]))
        plan = (
            ScriptPlanPayload.model_validate(json.loads(plan_row["payload"]))
            if plan_row else None
        )
        previous = (
            AssetLibraryPayload.model_validate(json.loads(previous_row["payload"]))
            if previous_row else None
        )
        library = build_asset_library(
            project_id, screenplay, plan, storyboard_rows, previous
        )
        try:
            validate_asset_library(library)
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error

        # Build outside the write lock. A competing edit, image completion or
        # changed script must be noticed even when timestamps coincide.
        with asset_library_write_lock, connect(database_path) as connection:
            connection.execute("BEGIN IMMEDIATE")
            if inputs(connection) != snapshot:
                raise HTTPException(409, stale)
            if (previous_row and library == previous
                    and previous_row["screenplay_updated_at"] == screenplay_row["updated_at"]
                    and previous_row["storyboard_updated_at"] == storyboard_updated_at):
                return row_to_asset_library(previous_row)
            now = utc_now()
            connection.execute(
                """
                INSERT INTO project_assets (
                    project_id, payload, screenplay_updated_at,
                    storyboard_updated_at, updated_at
                ) VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(project_id) DO UPDATE SET
                    payload = excluded.payload,
                    screenplay_updated_at = excluded.screenplay_updated_at,
                    storyboard_updated_at = excluded.storyboard_updated_at,
                    updated_at = excluded.updated_at
                """,
                (
                    project_id,
                    library.model_dump_json(),
                    screenplay_row["updated_at"],
                    storyboard_updated_at,
                    now,
                ),
            )
            connection.execute(
                "UPDATE projects SET stage = 'assets', updated_at = ? WHERE id = ?",
                (now, project_id),
            )
            saved = connection.execute(
                "SELECT * FROM project_assets WHERE project_id = ?", (project_id,)
            ).fetchone()
        return row_to_asset_library(saved)

    @application.post(
        "/api/projects/{project_id}/assets/enrich",
        response_model=AssetCardEnrichmentOut,
    )
    def enrich_asset_library(
        project_id: str, standard: AssetStandardSettings
    ) -> AssetCardEnrichmentOut:
        require_valid_published_scope(project_id)
        with connect(database_path) as automation_connection:
            assert_asset_automation_idle(automation_connection, project_id)
        with connect(database_path) as connection:
            project_row = connection.execute(
                "SELECT name FROM projects WHERE id = ?", (project_id,)
            ).fetchone()
            screenplay_row = connection.execute(
                "SELECT * FROM project_screenplays WHERE project_id = ?", (project_id,)
            ).fetchone()
            library_row = connection.execute(
                "SELECT * FROM project_assets WHERE project_id = ?", (project_id,)
            ).fetchone()
        if project_row is None:
            raise HTTPException(status_code=404, detail="项目不存在")
        if screenplay_row is None or screenplay_row["status"] != "approved":
            raise HTTPException(status_code=409, detail="请先完成人工确认剧本")
        if library_row is None:
            raise HTTPException(status_code=404, detail="请先从剧本整理资产")
        if library_row["screenplay_updated_at"] != screenplay_row["updated_at"]:
            raise HTTPException(status_code=409, detail="剧本已更新，请重新整理资产")

        library = AssetLibraryPayload.model_validate(json.loads(library_row["payload"]))
        screenplay = ScreenplayPayload.model_validate(
            json.loads(screenplay_row["payload"])
        )
        settings, api_key = text_model_credentials()
        chat_url = (
            f"{settings.baseUrl}/chat/completions"
            if settings.baseUrl.endswith("/v1")
            else f"{settings.baseUrl}/v1/chat/completions"
        )
        drafts_by_id: dict[str, AssetCardDraft] = {}
        kind_labels = {"character": "角色", "scene": "场景", "prop": "道具"}

        for kind in ("character", "scene", "prop"):
            items = [item for item in library.items if item.kind == kind]
            if not items:
                continue
            messages = build_asset_card_messages(
                project_row["name"],
                standard.visualStandard,
                standard.costumeEra,
                [item.model_dump(mode="json") for item in items],
                screenplay.model_dump(mode="json"),
            )
            try:
                with httpx.Client(
                    transport=model_transport, timeout=180, follow_redirects=True
                ) as client:
                    response = client.post(
                        chat_url,
                        headers={
                            "Authorization": f"Bearer {api_key}",
                            "Content-Type": "application/json",
                        },
                        json={
                            "model": settings.model,
                            "messages": messages,
                            "temperature": 0.15,
                            "max_tokens": 8000,
                        },
                    )
            except httpx.RequestError as error:
                raise HTTPException(
                    status_code=502,
                    detail=(
                        f"{kind_labels[kind]}资产卡完善请求失败："
                        f"{type(error).__name__}"
                    ),
                ) from error
            if not response.is_success:
                raise HTTPException(
                    status_code=502,
                    detail=(
                        f"模型服务返回 HTTP {response.status_code}，"
                        f"{kind_labels[kind]}资产卡未更新"
                    ),
                )
            try:
                content = response.json()["choices"][0]["message"]["content"]
                result = AssetCardBatchResult.model_validate(
                    extract_json_object(content)
                )
            except (KeyError, IndexError, TypeError, ValueError, ValidationError) as error:
                raise HTTPException(
                    status_code=502,
                    detail=f"模型返回的{kind_labels[kind]}资产卡结构不完整",
                ) from error

            requested = {item.id: item for item in items}
            returned_ids = [draft.id for draft in result.assets]
            if len(returned_ids) != len(set(returned_ids)) or set(returned_ids) != set(
                requested
            ):
                raise HTTPException(
                    status_code=502,
                    detail=f"模型遗漏或重复了{kind_labels[kind]}资产",
                )
            for draft in result.assets:
                source_item = requested[draft.id]
                if draft.kind != source_item.kind or draft.name != source_item.name:
                    raise HTTPException(
                        status_code=502,
                        detail=f"模型改变了资产名称或类型：{source_item.name}",
                    )
                drafts_by_id[draft.id] = draft

        enriched_items = []
        for item in library.items:
            draft = drafts_by_id.get(item.id)
            if draft is None:
                raise HTTPException(status_code=502, detail=f"模型遗漏资产：{item.name}")
            enriched_items.append(
                item.model_copy(
                    update={
                        "description": draft.description,
                        "visualAnchor": draft.visualAnchor,
                        "continuityNotes": draft.continuityNotes,
                        "promptStandardSignature": "",
                        "status": "draft",
                    }
                )
            )
        return AssetCardEnrichmentOut(items=enriched_items)

    def save_manual_assets(row, payload, expected, now):
        """A stale editor or a simultaneous batch must never replace newer images."""
        pid = row["project_id"]
        stale = "资产清单已更新。请先复制未保存的修改，刷新后重新核对。"
        if expected is not None and row["updated_at"] != expected:
            raise HTTPException(409, stale)
        with asset_library_write_lock, connect(database_path) as connection:
            connection.execute("BEGIN IMMEDIATE")
            assert_asset_automation_idle(connection, pid)
            result = connection.execute(
                """UPDATE project_assets SET payload=?,updated_at=?
                   WHERE project_id=? AND updated_at=? AND payload=?
                   AND NOT EXISTS (SELECT 1 FROM project_trash WHERE project_id=?)""",
                (payload.model_dump_json(), now, pid, row["updated_at"], row["payload"], pid),
            )
            if result.rowcount != 1:
                raise HTTPException(409, stale)
            connection.execute("UPDATE projects SET updated_at=? WHERE id=?", (now, pid))
            saved = connection.execute("SELECT * FROM project_assets WHERE project_id=?", (pid,)).fetchone()
        return row_to_asset_library(saved)

    @application.put(
        "/api/projects/{project_id}/assets/{asset_id}/video-card", response_model=AssetLibraryOut
    )
    def edit_video_asset_card(project_id: str, asset_id: str, edit: VideoAssetCardEdit):
        # Edit the one card the user actually saw. An unrelated legacy card
        # may be incomplete and must neither block this edit nor be rewritten.
        with asset_library_write_lock, connect(database_path) as connection:
            connection.execute("BEGIN IMMEDIATE")
            assert_asset_automation_idle(connection, project_id)
            row = connection.execute(
                "SELECT * FROM project_assets WHERE project_id=? AND NOT EXISTS "
                "(SELECT 1 FROM project_trash WHERE project_id=?)", (project_id, project_id)
            ).fetchone()
            if not row or row["updated_at"] != edit.expectedUpdatedAt:
                raise HTTPException(409, "资产库已更新，未写入修改。请先复制未保存的内容，返回视频预检重新核对。")
            script = connection.execute(
                "SELECT updated_at FROM project_screenplays WHERE project_id=? AND status='approved'", (project_id,)
            ).fetchone()
            board = connection.execute(
                "SELECT * FROM project_storyboards WHERE project_id=? AND episode_number=?",
                (project_id, edit.episodeNumber),
            ).fetchone()
            if (not script or not board or script["updated_at"] != board["screenplay_updated_at"]
                    or script["updated_at"] != row["screenplay_updated_at"]
                    or board_version(board) != edit.contentVersion):
                raise HTTPException(409, "原剧本或分镜已更新。请复制未保存的内容，重新核对镜头。")
            raw = json.loads(row["payload"])
            matches = [item for item in raw["items"] if item["id"] == asset_id]
            if (len(matches) != 1 or matches[0]["name"] != edit.expectedName
                    or matches[0]["kind"] != edit.expectedKind):
                raise HTTPException(409, "无法唯一确定该资产，未修改其他同名项。")
            card = matches[0]
            fields = {"description", "visualAnchor", "continuityNotes", "referencePrompt",
                      "promptStandardSignature", "status"}
            card.update(edit.model_dump(include=fields), confirmationSource="manual")
            try:
                validate_asset_library(AssetLibraryPayload(items=[AssetItem.model_validate(card)]))
            except ValueError as error:
                raise HTTPException(422, str(error)) from error
            now = utc_now()
            connection.execute("UPDATE project_assets SET payload=?,updated_at=? WHERE project_id=?",
                               (json.dumps(raw, ensure_ascii=False), now, project_id))
            connection.execute("UPDATE projects SET updated_at=? WHERE id=?", (now, project_id))
            saved = connection.execute("SELECT * FROM project_assets WHERE project_id=?", (project_id,)).fetchone()
            return row_to_asset_library(saved)

    @application.put(
        "/api/projects/{project_id}/assets", response_model=AssetLibraryOut
    )
    def save_asset_library(
        project_id: str, payload: AssetLibraryPayload, expectedUpdatedAt: str | None = None
    ) -> AssetLibraryOut:
        with connect(database_path) as automation_connection:
            assert_asset_automation_idle(automation_connection, project_id)
        try:
            validate_asset_library(payload)
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        with connect(database_path) as connection:
            screenplay_row = connection.execute(
                "SELECT * FROM project_screenplays WHERE project_id = ?", (project_id,)
            ).fetchone()
            library_row = connection.execute(
                "SELECT * FROM project_assets WHERE project_id = ?", (project_id,)
            ).fetchone()
        if screenplay_row is None or screenplay_row["status"] != "approved":
            raise HTTPException(status_code=409, detail="剧本未确认，不能保存资产")
        if library_row is None:
            raise HTTPException(status_code=404, detail="请先从剧本整理资产")
        if library_row["screenplay_updated_at"] != screenplay_row["updated_at"]:
            raise HTTPException(status_code=409, detail="剧本已更新，请重新整理资产")

        return save_manual_assets(library_row, payload, expectedUpdatedAt, utc_now())

    @application.post(
        "/api/projects/{project_id}/assets/{asset_id}/identity-masters",
        response_model=AssetLibraryOut,
    )
    def create_asset_identity_master(
        project_id: str,
        asset_id: str,
        request: AssetIdentityMasterCreate,
        expectedUpdatedAt: str | None = None,
    ) -> AssetLibraryOut:
        try:
            UUID(project_id)
            UUID(asset_id)
            UUID(request.sourceImageId)
        except ValueError as error:
            raise HTTPException(status_code=404, detail="角色参考图不存在") from error
        with connect(database_path) as connection:
            row = connection.execute(
                "SELECT * FROM project_assets WHERE project_id = ?", (project_id,)
            ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="资产库不存在")
        library = AssetLibraryPayload.model_validate(json.loads(row["payload"]))
        asset = next((item for item in library.items if item.id == asset_id), None)
        if asset is None:
            raise HTTPException(status_code=404, detail="角色不存在")
        if asset.kind != "character" or is_collective_character(asset.kind, asset.name, asset.visualAnchor):
            raise HTTPException(status_code=409, detail="身份母版只适用于单人角色")
        if not any(
            image.id == request.sourceImageId for image in asset.referenceImages
        ):
            raise HTTPException(status_code=404, detail="身份母版来源图不存在")

        if not asset_reference_file_path(project_id, asset_id, request.sourceImageId):
            raise HTTPException(409, "来源图已丢失，请恢复文件或选择其他版本。")

        matched = re.fullmatch(
            r"data:(image/(?:png|jpeg|webp));base64,([A-Za-z0-9+/=]+)",
            request.imageData,
        )
        if matched is None:
            raise HTTPException(status_code=422, detail="身份母版必须是 PNG、JPEG 或 WebP 图片")
        mime_type, encoded = matched.groups()
        try:
            image_bytes = base64.b64decode(encoded, validate=True)
        except (binascii.Error, ValueError) as error:
            raise HTTPException(status_code=422, detail="身份母版图片数据无效") from error
        signatures = {
            "image/png": (b"\x89PNG\r\n\x1a\n", ".png"),
            "image/jpeg": (b"\xff\xd8\xff", ".jpg"),
            "image/webp": (b"RIFF", ".webp"),
        }
        signature, suffix = signatures[mime_type]
        if (
            not image_bytes.startswith(signature)
            or not image_bytes
            or len(image_bytes) > 10 * 1024 * 1024
        ):
            raise HTTPException(status_code=422, detail="身份母版图片为空、格式错误或超过 10MB")

        now = utc_now()
        master_id = str(uuid4())
        image_dir = resolved_data_dir / "generated" / project_id / asset_id
        ensure_media_dir(image_dir)
        image_path = image_dir / f"identity-{master_id}{suffix}"
        temporary_path = image_dir / f".identity-{master_id}.tmp"
        temporary_path.write_bytes(image_bytes)
        temporary_path.replace(image_path)
        master = AssetIdentityMaster(
            id=master_id,
            url=(
                f"/api/projects/{project_id}/assets/{asset_id}/"
                f"identity-masters/{master_id}"
            ),
            sourceImageId=request.sourceImageId,
            createdAt=now,
        )
        updated_library = library.model_copy(
            update={
                "items": [
                    item.model_copy(
                        update={
                            "identityMasters": [*item.identityMasters, master],
                            "identityMasterId": master.id,
                        }
                    )
                    if item.id == asset_id
                    else item
                    for item in library.items
                ]
            }
        )
        try:
            return save_manual_assets(row, updated_library, expectedUpdatedAt, now)
        except (sqlite3.Error, HTTPException):
            image_path.unlink(missing_ok=True)
            raise

    @application.post(
        "/api/projects/{project_id}/assets/{asset_id}/images",
        response_model=AssetLibraryOut,
    )
    def generate_asset_reference_image(
        project_id: str,
        asset_id: str,
        request: AssetImageGenerateRequest | None = None,
    ) -> AssetLibraryOut:
        require_valid_published_scope(project_id)
        with connect(database_path) as automation_connection:
            assert_asset_automation_idle(automation_connection, project_id)
        try:
            UUID(project_id)
            UUID(asset_id)
        except ValueError as error:
            raise HTTPException(status_code=404, detail="资产不存在") from error
        with connect(database_path) as connection:
            screenplay_row = connection.execute(
                "SELECT * FROM project_screenplays WHERE project_id = ?", (project_id,)
            ).fetchone()
            library_row = connection.execute(
                "SELECT * FROM project_assets WHERE project_id = ?", (project_id,)
            ).fetchone()
        if screenplay_row is None or screenplay_row["status"] != "approved":
            raise HTTPException(status_code=409, detail="剧本未确认，不能生成资产参考图")
        if library_row is None:
            raise HTTPException(status_code=404, detail="请先从剧本整理资产")
        if library_row["screenplay_updated_at"] != screenplay_row["updated_at"]:
            raise HTTPException(status_code=409, detail="剧本已更新，请重新整理资产")

        library = AssetLibraryPayload.model_validate(json.loads(library_row["payload"]))
        asset = next((item for item in library.items if item.id == asset_id), None)
        if asset is None:
            raise HTTPException(status_code=404, detail="资产不存在")
        if asset.status != "confirmed":
            raise HTTPException(status_code=409, detail="请先确认资产文字规范再生成参考图")
        if not asset.referencePrompt.strip():
            raise HTTPException(status_code=422, detail="资产生图提示词不能为空")
        if asset.promptStandardSignature != asset_standard_signature(library.standard):
            raise HTTPException(
                status_code=409,
                detail="该资产尚未按当前资产标准重编提示词",
            )

        generation_request = request or AssetImageGenerateRequest()
        if (
            generation_request.mode == "asset-card"
            and asset.kind == "character"
            and not is_collective_character(asset.kind, asset.name, asset.visualAnchor)
            and asset.referenceImages
        ):
            raise HTTPException(
                status_code=409,
                detail="单人角色只生成一张初始资产卡，后续必须从身份母版生成剧情状态图",
            )
        if generation_request.mode == "state":
            if is_collective_character(asset.kind, asset.name, asset.visualAnchor):
                raise HTTPException(status_code=409, detail="群体状态请建立独立群像资产")
            base_prompt = state_image_prompt(asset, generation_request)
        else:
            base_prompt = asset.referencePrompt

        settings, api_key = image_model_credentials()
        aspect_ratio = asset_aspect_ratio(
            library.standard.visualStandard, asset.kind, asset.name, asset.visualAnchor
        )
        if generation_request.mode == "asset-card":
            base_prompt = checked_card(asset, library.standard, aspect_ratio, base_prompt)
        request_prompt, reference_params, identity_reference_id = (
            generation_request_for_asset(project_id, asset, base_prompt)
        )
        if generation_request.mode == "state" and asset.kind != "character":
            reference_path = asset_reference_file_path(project_id, asset.id, asset.primaryReferenceImageId or "")
            if reference_path is None:
                raise HTTPException(409, "请先生成并选择当前场景或道具的基准图片")
            image_bytes = reference_path.read_bytes()
            if len(image_bytes) > 10 * 1024 * 1024:
                raise HTTPException(409, "基准图片超过10MB，请先调整图片")
            mime = "image/png" if reference_path.suffix.lower() == ".png" else "image/webp" if reference_path.suffix.lower() == ".webp" else "image/jpeg"
            reference_params["images"] = [f"data:{mime};base64,{base64.b64encode(image_bytes).decode('ascii')}"]
        api_root = settings.baseUrl if settings.baseUrl.endswith("/v1") else f"{settings.baseUrl}/v1"
        headers = {"Authorization": f"Bearer {api_key}"}
        task_id = ""
        status_payload: dict = {}
        try:
            with httpx.Client(
                transport=model_transport, timeout=30, follow_redirects=True
            ) as client:
                created = client.post(
                    f"{api_root}/media/generate",
                    headers=headers,
                    json={
                        "model": settings.model,
                        "prompt": request_prompt,
                        "params": {
                            "version": "flare",
                            "aspect_ratio": aspect_ratio,
                            "resolution": "1K",
                            "quality": "auto",
                            "background": "opaque",
                            **reference_params,
                        },
                    },
                )
                if not created.is_success:
                    raise HTTPException(
                        status_code=502,
                        detail=image_service_error("创建任务", created.status_code),
                    )
                try:
                    task_id = str(created.json().get("data", {}).get("task_id", ""))
                except (TypeError, ValueError) as error:
                    raise HTTPException(status_code=502, detail="图像服务返回了无法识别的任务数据") from error
                if not task_id:
                    raise HTTPException(status_code=502, detail="图像服务没有返回任务编号")

                deadline = time.monotonic() + 300
                while time.monotonic() < deadline:
                    status_response = client.get(
                        f"{api_root}/media/status",
                        headers=headers,
                        params={"task_id": task_id},
                    )
                    if not status_response.is_success:
                        raise HTTPException(
                            status_code=502,
                            detail=image_service_error("查询任务", status_response.status_code),
                        )
                    try:
                        status_payload = status_response.json()
                        if not isinstance(status_payload, dict):
                            raise ValueError("非对象状态")
                    except ValueError as error:
                        raise HTTPException(status_code=502, detail="图像任务状态无法识别") from error
                    if status_payload.get("is_final") is True:
                        break
                    time.sleep(3)
                else:
                    raise HTTPException(
                        status_code=504,
                        detail=f"图像任务等待超时，任务号：{task_id}；请勿重复生成",
                    )

                if status_payload.get("state") != "success":
                    detail = str(status_payload.get("error") or "图像任务生成失败")
                    raise HTTPException(status_code=502, detail=detail)
                result_url = str(status_payload.get("result_url", ""))
                parsed_result_url = urlparse(result_url)
                if parsed_result_url.scheme not in {"http", "https"} or not parsed_result_url.netloc:
                    raise HTTPException(status_code=502, detail="图像任务没有返回有效结果地址")
                image_response = client.get(result_url)
                if not image_response.is_success:
                    raise HTTPException(
                        status_code=502,
                        detail=f"生成成功，但下载参考图失败（HTTP {image_response.status_code}）",
                    )
        except httpx.RequestError as error:
            suffix = f"，任务号：{task_id}；请勿重复生成" if task_id else ""
            raise HTTPException(
                status_code=502,
                detail=f"图像服务连接中断：{type(error).__name__}{suffix}",
            ) from error

        mime_type = image_response.headers.get("content-type", "").split(";", 1)[0]
        suffix_by_mime = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp"}
        suffix = suffix_by_mime.get(mime_type)
        if suffix is None:
            raise HTTPException(status_code=502, detail="图像服务返回的文件格式不受支持")
        if not image_response.content or len(image_response.content) > 30 * 1024 * 1024:
            raise HTTPException(status_code=502, detail="图像服务返回了空文件或文件过大")

        now = utc_now()
        image_id = str(uuid4())
        image_dir = resolved_data_dir / "generated" / project_id / asset_id
        ensure_media_dir(image_dir)
        image_path = image_dir / f"{image_id}{suffix}"
        temporary_path = image_dir / f".{image_id}.tmp"
        temporary_path.write_bytes(image_response.content)
        temporary_path.replace(image_path)
        raw_cost = status_payload.get("cost")
        cost = float(raw_cost) if isinstance(raw_cost, (int, float)) else None
        image = AssetImageVersion(
            id=image_id,
            url=f"/api/projects/{project_id}/assets/{asset_id}/images/{image_id}",
            prompt=request_prompt,
            model=settings.model,
            taskId=task_id,
            aspectRatio=aspect_ratio,
            resolution="1K",
            cost=cost,
            identityReferenceImageId=identity_reference_id,
            role=generation_request.mode,
            stateLabel=(
                generation_request.stateLabel
                if generation_request.mode == "state"
                else ""
            ),
            createdAt=now,
        )
        updated_library = library.model_copy(
            update={
                "items": [
                    item.model_copy(
                        update={"referenceImages": [*item.referenceImages, image],
                                "primaryReferenceImageId": item.primaryReferenceImageId or image.id}
                    )
                    if item.id == asset_id
                    else item
                    for item in library.items
                ]
            }
        )
        try:
            with connect(database_path) as connection:
                connection.execute(
                    "UPDATE project_assets SET payload = ?, updated_at = ? WHERE project_id = ?",
                    (updated_library.model_dump_json(), now, project_id),
                )
                connection.execute(
                    "UPDATE projects SET updated_at = ? WHERE id = ?", (now, project_id)
                )
                saved = connection.execute(
                    "SELECT * FROM project_assets WHERE project_id = ?", (project_id,)
                ).fetchone()
        except sqlite3.Error:
            image_path.unlink(missing_ok=True)
            raise
        return row_to_asset_library(saved)

    @application.put(
        "/api/projects/{project_id}/assets/{asset_id}/images/{image_id}/primary",
        response_model=AssetLibraryOut,
    )
    def set_primary_asset_reference_image(
        project_id: str, asset_id: str, image_id: str, expectedUpdatedAt: str | None = None,
        confirmTemplate: bool = False,
    ) -> AssetLibraryOut:
        try:
            UUID(project_id)
            UUID(asset_id)
            UUID(image_id)
        except ValueError as error:
            raise HTTPException(status_code=404, detail="参考图不存在") from error
        with connect(database_path) as connection:
            row = connection.execute(
                "SELECT * FROM project_assets WHERE project_id = ?", (project_id,)
            ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="资产库不存在")
        library = AssetLibraryPayload.model_validate(json.loads(row["payload"]))
        asset = next((item for item in library.items if item.id == asset_id), None)
        if asset is None or not any(image.id == image_id for image in asset.referenceImages):
            raise HTTPException(status_code=404, detail="参考图不存在")
        if not asset_reference_file_path(project_id, asset_id, image_id):
            raise HTTPException(409, "所选参考图文件丢失，请恢复文件或选择其他版本。")
        target = next(image for image in asset.referenceImages if image.id == image_id)
        changes = {"primaryReferenceImageId": image_id}
        if confirmTemplate:
            ratio = asset_aspect_ratio(library.standard.visualStandard, asset.kind, asset.name, asset.visualAnchor)
            prompt = compile_auto_prompt(asset, library.standard,
                is_collective_character(asset.kind, asset.name, asset.visualAnchor), ratio)
            if (not expectedUpdatedAt or target.role != "asset-card" or target.aspectRatio != ratio
                    or target.prompt != prompt or not target.taskId):
                raise HTTPException(409, "资产资料与此版本不一致，请先核对模板和图片。")
            changes.update(status="confirmed",referencePrompt=prompt,
                           promptStandardSignature=asset_standard_signature(library.standard))
        master_id = target.identityReferenceImageId
        if not any(m.id == master_id for m in asset.identityMasters):
            master_id = asset.identityMasterId
        if master_id and not asset_identity_master_file_path(project_id, asset_id, master_id):
            raise HTTPException(409, "所选版本的身份母版丢失，请恢复母版或选择其他版本。")
        updated_library = library.model_copy(
            update={
                "items": [
                    item.model_copy(update=changes)
                    if item.id == asset_id
                    else item
                    for item in library.items
                ]
            }
        )
        return save_manual_assets(row, updated_library, expectedUpdatedAt, utc_now())

    register_asset_recast(application,database_path,connect,library_type=AssetLibraryPayload,
        credentials=image_model_credentials,signature=asset_standard_signature,aspect_ratio=asset_aspect_ratio,
        is_collective=is_collective_character,process_batch=process_generation_batch,row_to_task=row_to_generation_task,
        now=utc_now,write_lock=asset_library_write_lock,require_scope=require_valid_published_scope)
    film_assets = register_asset_automation_routes(application, database_path, connect,
        library_type=AssetLibraryPayload, card_result_type=AssetCardBatchResult,
        text_credentials=text_model_credentials, image_credentials=image_model_credentials,
        check_image_batch=check_image_batch, transport=model_transport, standard_signature=asset_standard_signature,
        aspect_ratio=asset_aspect_ratio, is_collective=is_collective_character,
        process_batch=process_generation_batch, write_lock=asset_library_write_lock,
        plan_type=AssetBatchPlanPayload, plan_item_type=AssetBatchPlanItem)

    film_longform = register_longform_routes(application, database_path, connect, text_model_credentials,
                             model_transport, ScreenplayEpisode, ScreenplayPayload,
                             normalize_screenplay_timing, apply_screenplay_quality_checks,
                             validate_screenplay_structure, AssetLibraryPayload, AssetItem, asset_library_write_lock)

    from server import film

    asset_library_routes.register(application, resolved_data_dir, connect, database_path,
        lambda pid: video_reference_files(pid, selected_video_plan_items(pid)), video_job_reference_files, model_transport, saved_director_files, reusable_images)

    def film_config():
        if video_backend_settings().activeBackend != 'api':
            raise HTTPException(409, "当前视频服务不支持一键成片，请联系管理员。")
        settings = video_model_settings()
        if not settings.configured or not happywan.selected(resolved_data_dir, settings.baseUrl, settings.model):
            raise HTTPException(409, "视频服务尚未就绪，请联系管理员。")
        require_library(settings.baseUrl)
        return settings

    film.register(application, database_path, connect, utc_now, source=get_project_source,
        screenplay=get_screenplay, library=get_asset_library, extract=extract_asset_library,
        approve=lambda pid, version: approve_screenplay(pid, ScreenplayApprovalRequest(
            acceptCurrentDraft=True, automatic=True, expectedUpdatedAt=version)),
        assets=film_assets, longform=film_longform, config=film_config, plan=get_video_production_plan,
        queue=lambda pid, bg, preview: queue_video_production_plan(pid, bg, VideoQueueRequest(
            autoPrepare=True, autoExport=True, storyboardUpdatedAt=preview.storyboardUpdatedAt,
            assetLibraryUpdatedAt=preview.assetLibraryUpdatedAt, referenceImageIds={
                k:v for k,v in preview.referenceImageIds.items() if k in preview.batchItemIds})),
        verify=test_video_model_connection, tunnel=asset_tunnel,
        use_library=use_library,
        gateway_factory=lambda: asset_tunnel if isinstance(asset_tunnel, TemporaryAssetTunnel) else None)

    canvas.models = canvas_models.CanvasModels(
        resolved_data_dir, connect, database_path,
        {"text":text_model_credentials, "image":image_model_credentials, "video":video_model_credentials},
        model_transport, (lambda: asset_tunnel) if asset_tunnel is not None else None)

    resolved_static_dir = static_dir
    if resolved_static_dir is None:
        candidate = Path(__file__).resolve().parent.parent / "dist"
        resolved_static_dir = candidate if candidate.is_dir() else None

    if resolved_static_dir and resolved_static_dir.is_dir():
        @application.get("/operator")
        def operator_page():
            return FileResponse(resolved_static_dir / "index.html", headers={"Cache-Control":"no-store"})

        application.mount("/", StaticFiles(directory=resolved_static_dir, html=True), name="web")

    return application


app = create_app()
