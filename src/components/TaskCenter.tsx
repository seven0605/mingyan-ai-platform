import { Modal } from "./Modal";
import { useEffect, useMemo, useRef, useState } from "react";
import {
  AlertCircle,
  ArrowLeft,
  CheckCircle2,
  Clock3,
  FolderKanban,
  Image as ImageIcon,
  LoaderCircle,
  PauseCircle,
  RefreshCw,
  RotateCcw,
  Video,
  X,
} from "lucide-react";
import { VideoBatchProgress } from "./VideoBatchProgress";
import { getProjectTasks, resumeProjectTasks, retryProjectTask } from "../lib/api";
import type { Project, ProjectTask } from "../types";

interface TaskCenterProps {
  project?: Project;
  onBack: () => void;
  onOpenAssets: () => void;
  onOpenExport: () => void;
}

type TaskFilter = "all" | "image" | "video";

const ASSET_KIND_LABEL = {
  character: "角色",
  scene: "场景",
  prop: "物品",
  video: "视频",
} as const;

const TASK_STATUS_META = {
  queued: { label: "排队中", icon: Clock3 },
  running: { label: "生成中", icon: LoaderCircle },
  completed: { label: "已完成", icon: CheckCircle2 },
  failed: { label: "失败", icon: AlertCircle },
  interrupted: { label: "可恢复", icon: PauseCircle },
} as const;

const blockedLabels = { unknown: "待核单", refund: "待核退款", predecessor: "等待前序修复", history: "历史记录" } as const;

function formatTaskTime(value: string) {
  return new Intl.DateTimeFormat("zh-CN", {
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  }).format(new Date(value));
}

export function TaskCenter({ project, onBack, onOpenAssets, onOpenExport }: TaskCenterProps) {
  const [tasks, setTasks] = useState<ProjectTask[]>([]);
  const [filter, setFilter] = useState<TaskFilter>("all");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [previewTask, setPreviewTask] = useState<ProjectTask | null>(null);
  const [actingId, setActingId] = useState<string | null>(null);
  const [resumeSelection, setResumeSelection] = useState<ProjectTask[] | null>(null);
  const requestSeq = useRef(0);
  const actionLock = useRef(false);

  const loadTasks = async (quiet = false) => {
    if (!project) {
      setTasks([]);
      return;
    }
    const ticket = ++requestSeq.current;
    if (!quiet) { setLoading(true); setError(null); }
    try {
      const current = await getProjectTasks(project.id);
      if (ticket === requestSeq.current) setTasks(current);
    } catch (loadError) {
      if (ticket === requestSeq.current) setError(loadError instanceof Error ? loadError.message : "任务记录读取失败");
    } finally {
      if (ticket === requestSeq.current) setLoading(false);
    }
  };

  useEffect(() => {
    void loadTasks();
    return () => { requestSeq.current++; };
  }, [project?.id]);

  const hasActiveTasks = tasks.some((task) => task.status === "queued" || task.status === "running");

  useEffect(() => {
    if (!project || !hasActiveTasks) return;
    const timer = window.setInterval(() => void loadTasks(true), 2000);
    return () => window.clearInterval(timer);
  }, [project?.id, hasActiveTasks]);

  const filteredTasks = useMemo(() => {
    if (filter === "image") return tasks.filter((task) => task.type === "asset-image");
    if (filter === "video") return tasks.filter((task) => task.type === "video");
    return tasks;
  }, [filter, tasks]);

  const localOnly = (task: ProjectTask) => task.type === "asset-image" && task.status === "completed"
    && !task.providerTaskId && !task.batchId;
  const localCount = tasks.filter(localOnly).length;
  const completedCount = tasks.filter(task => task.status === "completed" && !localOnly(task)).length;
  const activeCount = tasks.filter((task) => task.status === "queued" || task.status === "running").length;
  const failedCount = tasks.filter((task) => task.status === "failed").length;
  const resumable = tasks.filter(task => task.status === "interrupted" && !task.holdReason && !task.recoveryBlock);
  const authFailures = tasks.filter(task => task.type==="asset-image" && task.status==="failed"
    && !task.providerTaskId && /HTTP (401|403)\b/.test(task.error || ""));
  const unknownCount = tasks.filter(task => task.recoveryBlock === "unknown").length;
  const withReceipt = resumeSelection?.filter(task => task.providerTaskId).length ?? 0;
  const interruptedCount = tasks.filter((task) => task.status === "interrupted").length;

  const handleRetry = async (task: ProjectTask) => {
    if (!project || task.holdReason || task.recoveryBlock || actionLock.current) return;
    actionLock.current = true;
    setActingId(task.id);
    setError(null);
    try {
      await retryProjectTask(project.id, task);
      await loadTasks(true);
    } catch (retryError) {
      setError(retryError instanceof Error ? retryError.message : "任务重试失败");
    } finally {
      actionLock.current = false;
      setActingId(null);
    }
  };

  const handleResume = async () => {
    if (!project || !resumeSelection?.length || actionLock.current) return;
    actionLock.current = true;
    setResumeSelection(null);
    setActingId("resume");
    setError(null);
    try {
      await resumeProjectTasks(project.id, resumeSelection);
      await loadTasks(true);
    } catch (resumeError) {
      setError(resumeError instanceof Error ? resumeError.message : "队列恢复失败");
    } finally {
      actionLock.current = false;
      setActingId(null);
    }
  };

  return (
    <main className="task-page">
      <header className="task-page-heading">
        <div>
          <button className="text-action" type="button" onClick={onBack}>
            <ArrowLeft size={15} /> 返回首页
          </button>
          <h1>任务中心</h1>
          <p>集中查看图像与视频生成记录。刷新和预览不会调用模型或消耗额度。</p>
        </div>
        <div className="task-heading-actions">
          {resumable.length ? (
            <button className="button primary compact" type="button" onClick={() => setResumeSelection(resumable)} disabled={actingId !== null || loading || hasActiveTasks}>
              {actingId === "resume" ? <LoaderCircle className="spinning" size={15} /> : <RotateCcw size={15} />}
              核对恢复队列（{resumable.length} 条）
            </button>
          ) : null}
          <button className="button secondary compact" type="button" onClick={() => void loadTasks()} disabled={!project || loading}>
            <RefreshCw className={loading ? "spinning" : ""} size={15} />
            {loading ? "正在刷新…" : "刷新记录"}
          </button>
        </div>
      </header>

      {!project ? (
        <section className="task-empty">
          <FolderKanban size={28} />
          <h2>请先选择项目</h2>
          <p>任务记录按项目保存在本机。</p>
        </section>
      ) : (
        <>
          <VideoBatchProgress tasks={tasks} busy={actingId !== null} onRetry={(task) => void handleRetry(task)} />
          {tasks.some((task) => task.type === "video") ? <button className="button secondary" type="button" onClick={onOpenExport}>查看成片与本地拼接进度</button> : null}
          <section className="task-summary" aria-label="任务统计">
            <div><span>全部任务</span><strong>{tasks.length}</strong></div>
            <div><span>已完成</span><strong>{completedCount}</strong>{localCount > 0 && <small>另有 {localCount} 张本地图片</small>}</div>
            <div><span>执行中</span><strong>{activeCount}</strong></div>
            <div><span>需处理</span><strong>{failedCount + interruptedCount}</strong></div>
          </section>

          {filter !== "video" && authFailures.length > 0 && <section className="task-recovery-warning" aria-label="图像服务鉴权失败">
            <strong>有 {authFailures.length} 张图曾被图像服务拒绝，未取得任务号</strong>
            <div>先打开管理中心，在「图像生成模型」点「免生图测试连接」。若提示鉴权失败，请核对图像 API 密钥，更新配置后再测试。</div>
            <div>测试通过后，回到这里先重试一张。确认新图可预览，再继续其余任务。重试会消耗生成额度。</div>
            <a href="/operator#api-image" target="_blank" rel="noopener noreferrer" style={{color:"inherit", textDecoration:"underline"}}>在新窗口打开管理中心</a>
          </section>}
          {unknownCount > 0 && <p className="task-recovery-warning" role="status">
            有 {unknownCount} 条任务未收到服务商回执，已阻止重发。请联系管理员核对原订单，恢复其他任务时会跳过这些记录。
          </p>}
          <section className="task-board">
            <header>
              <div>
                <h2>{project.name}</h2>
                <span>本机任务记录</span>
              </div>
              <nav className="task-filters" aria-label="任务类型筛选">
                <button aria-pressed={filter === "all"} className={filter === "all" ? "active" : ""} type="button" onClick={() => setFilter("all")}>全部</button>
                <button aria-pressed={filter === "image"} className={filter === "image" ? "active" : ""} type="button" onClick={() => setFilter("image")}>图像</button>
                <button aria-pressed={filter === "video"} className={filter === "video" ? "active" : ""} type="button" onClick={() => setFilter("video")}>视频</button>
              </nav>
            </header>

            {error ? <div className="form-error task-error">{error}</div> : null}
            {loading && !tasks.length ? (
              <div className="task-loading"><LoaderCircle className="spinning" size={22} /> 正在读取任务记录…</div>
            ) : filteredTasks.length ? (
              <div className="task-list" role="table" aria-label="生成任务记录">
                <div className="task-list-head" role="row">
                  <span>任务</span><span>状态</span><span>模型 / 任务号</span><span>创建时间</span><span>结果</span>
                </div>
                {filteredTasks.map((task) => {
                  const statusMeta = TASK_STATUS_META[task.status];
                  const StatusIcon = statusMeta.icon;
                  const TaskIcon = task.type === "video" ? Video : ImageIcon;
                  return (
                  <article className="task-row" role="row" key={task.id}>
                    <div className="task-name-cell">
                      <span className="task-type-icon"><TaskIcon size={17} /></span>
                      <div>
                        <strong>{task.title}</strong>
                        <span>{task.type === "video" ? "视频生成" : `${ASSET_KIND_LABEL[task.assetKind]}资产`} · {localOnly(task) ? "本地图片" : `第 ${task.attemptCount} 次执行`}</span>
                        {task.error ? <small>{task.error}</small> : null}
                      </div>
                    </div>
                    <span className={`task-status ${task.status}`}>
                      <StatusIcon className={task.status === "running" ? "spinning" : ""} size={14} />
                      {localOnly(task) ? "本地记录" : task.holdReason ? (task.status === "completed" ? "已生成·待重制" : "人物核验暂停") : task.recoveryBlock ? blockedLabels[task.recoveryBlock] : statusMeta.label}
                    </span>
                    <div className="task-model-cell"><strong>{task.model}</strong><span>{localOnly(task) ? "未计入平台生成" : task.providerTaskId || "无服务商任务号"}</span></div>
                    <span className="task-time"><Clock3 size={13} /> {formatTaskTime(task.createdAt)}</span>
                    {task.status === "completed" && task.resultUrl ? (
                      <button className="task-preview-button" type="button" onClick={() => setPreviewTask(task)}>查看结果</button>
                    ) : task.recoveryBlock === "unknown" ? (
                      <span className="task-no-result">已阻止重发</span>
                    ) : task.recoveryBlock === "refund" ? (
                      <span className="task-no-result">到一键成片核对</span>
                    ) : task.status === "failed" && !task.holdReason && !task.recoveryBlock ? (
                      <button className="task-preview-button retry" type="button" disabled={actingId !== null} onClick={() => handleRetry(task)}>
                        {actingId === task.id ? "重试中…" : "重试（消耗额度）"}
                      </button>
                    ) : (
                      <span className="task-no-result">—</span>
                    )}
                  </article>
                  );
                })}
              </div>
            ) : (
              <div className="task-empty compact">
                {filter === "video" ? <Video size={25} /> : <ImageIcon size={25} />}
                <h2>{filter === "video" ? "尚无视频任务" : "尚无生成任务"}</h2>
                <p>{filter === "video" ? "从视频生产工作台提交后，状态与成品会显示在这里。" : "完成第一张资产参考图后，记录会自动出现在这里。"}</p>
                {filter !== "video" ? <button className="button secondary compact" type="button" onClick={onOpenAssets}>前往资产工作台</button> : null}
              </div>
            )}
          </section>
        </>
      )}

      {resumeSelection && <Modal className="task-resume-dialog" aria-labelledby="resume-title" initialFocus=".secondary" onDismiss={() => setResumeSelection(null)}>
        <h2 id="resume-title">核对本项目可恢复的 {resumeSelection.length} 条任务</h2>
        <p>范围包括「{project?.name}」的图像与视频，不受当前筛选影响。已完成、待核单和暂停核验的任务不会重发。</p>
        <p>已有任务号 {withReceipt} 条，未取号 {resumeSelection.length - withReceipt} 条。恢复未取号任务可能消耗额度。</p>
        <ul>{resumeSelection.map(task => <li key={task.id}>
          <strong>{task.type === "video" ? "视频" : "图像"} · {task.title}</strong>
          <span>{task.providerTaskId ? "已有任务号" : "未取号"}</span>
        </li>)}</ul>
        <div>
          <button className="button secondary" onClick={() => setResumeSelection(null)}>取消</button>
          <button className="button primary" disabled={actingId!==null} onClick={handleResume}>确认恢复 {resumeSelection.length} 条</button>
        </div>
      </Modal>}
      {previewTask ? (
        <Modal className="task-preview-lightbox" aria-label={`${previewTask.title}预览`} onDismiss={() => setPreviewTask(null)}>
          <div className="task-preview-panel" onClick={(event) => event.stopPropagation()}>
            <header>
              <div><strong>{previewTask.title}</strong><span>{previewTask.model} · {previewTask.cost === null ? "无费用记录" : `费用记录 ${previewTask.cost}`}</span></div>
              <button type="button" aria-label="关闭任务结果预览" onClick={() => setPreviewTask(null)}><X size={20} /></button>
            </header>
            {previewTask.type === "video" ? (
              <video src={previewTask.resultUrl} controls preload="metadata" />
            ) : (
              <img src={previewTask.resultUrl} alt={`${previewTask.title}生成结果`} />
            )}
          </div>
        </Modal>
      ) : null}
    </main>
  );
}
