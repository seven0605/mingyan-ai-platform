import { AlertCircle, CheckCircle2, LoaderCircle, RotateCcw } from "lucide-react";
import { useEffect, useState } from "react";
import { getTextChannelAvailability } from "../lib/api";
import { latestVideoBatch } from "../lib/videoBatchProgress";
import type { ProjectTask } from "../types";

export function VideoBatchProgress({ tasks, busy, onRetry, onOpenTasks }: {
  tasks: ProjectTask[];
  busy: boolean;
  onRetry: (task: ProjectTask) => void;
  onOpenTasks?: () => void;
}) {
  const batch = latestVideoBatch(tasks);
  const holdReason=batch?.items.find((task) => task.holdReason)?.holdReason;
  const failureId = batch?.failed?.id;
  const failureError = batch?.failed?.error ?? "";
  const [channelMessage, setChannelMessage] = useState("");
  const [channelDetail, setChannelDetail] = useState("");
  useEffect(() => {
    setChannelMessage(""); setChannelDetail("");
    if (holdReason || !failureId || !/H3 提示词|文本/.test(failureError)) return;
    let active = true;
    void getTextChannelAvailability().then((result) => {
      if (active && result.available === false) { setChannelMessage(result.message); setChannelDetail(result.detail ?? result.code ?? ""); }
    }).catch(() => {});
    return () => { active = false; };
  }, [failureId, failureError, holdReason]);
  if (!batch) return null;
  const complete = batch.completed === batch.total;
  return <section className={`video-batch-progress${batch.failed ? " has-failure" : ""}`} aria-label="本批视频进度" aria-live="polite">
    <div className="video-batch-progress-heading">
      <strong>{batch.failed ? <AlertCircle size={19} /> : complete ? <CheckCircle2 size={19} /> : batch.active ? <LoaderCircle className="spinning" size={19} /> : <AlertCircle size={19} />}
        {holdReason ? "本批已暂停，进度已保留" : batch.failed ? "本批已暂停：先处理这一处错误" : complete ? "本批视频已全部完成" : batch.active ? "正在自动制作本批视频" : "本批已暂停，进度已保留"}
      </strong>
      <span>{holdReason ? "已保存视频" : "视频完成"} {batch.completed}/{batch.total}</span>
    </div>
    <progress max={batch.total} value={batch.completed} aria-label="本批视频完成进度" />
    {holdReason ? <div className="video-batch-root-cause"><p>{holdReason}</p><p>原视频和任务记录保留。仅在明确选择续做或重制后建立新任务，不会自动恢复旧队列。</p></div> : batch.failed ? <div className="video-batch-root-cause">
      <b>{batch.failed.title}</b>
      <p>{channelMessage || batch.failed.error || "该任务失败，错误详情暂不可用。"}</p>
      {channelDetail ? <details><summary>查看接口错误详情</summary><p>{channelDetail}</p></details> : null}
      <p>{batch.interrupted.length} 组因前序失败而暂停；已完成视频保留，继续时不会重新生成已完成项。</p>
      <button className="button primary compact" type="button" disabled={busy || batch.active} onClick={() => onRetry(batch.failed!)}>
        {busy ? <LoaderCircle className="spinning" size={15} /> : <RotateCcw size={15} />}
        {busy ? "正在继续原队列…" : "检查通道并继续本批（生成会消耗额度）"}
      </button>
    </div> : batch.running ? <p>当前：{batch.running.title}。{batch.running.providerTaskId ? "已提交云机，等待生成结果。" : "正在准备提示词和参考图，尚未取得视频任务号。"} 后续 {batch.queued} 组会自动继续。</p>
      : batch.queued ? <p>已保存 {batch.queued} 组待执行任务，正在等待队列处理。</p>
      : !complete ? <p>队列中断，已有视频和任务记录均已保留。</p> : null}
    {onOpenTasks ? <button className="button secondary compact" type="button" onClick={onOpenTasks}>查看全部任务与结果</button> : null}
  </section>;
}
