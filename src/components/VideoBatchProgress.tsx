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
  const blocked = batch?.items.find(t=>t.recoveryBlock==="unknown") ?? batch?.items.find(t=>t.recoveryBlock==="refund");
  const failureId = blocked ? undefined : batch?.failed?.id;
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
  const running = batch.items.filter(task => task.status === "running");
  const submitted = running.filter(task => task.providerTaskId).length;
  const pending = running.length - submitted;
  return <section className={`video-batch-progress${batch.failed ? " has-failure" : ""}`} aria-label="本批视频进度" aria-live="polite">
    <div className="video-batch-progress-heading">
      <strong>{batch.failed ? <AlertCircle size={19} /> : complete ? <CheckCircle2 size={19} /> : batch.active ? <LoaderCircle className="spinning" size={19} /> : <AlertCircle size={19} />}
        {holdReason ? "本批已暂停，进度已保留" : blocked ? "本批有待核对的订单" : batch.failed ? "本批有任务失败" : complete ? "本批视频已全部完成" : batch.active ? "正在自动制作本批视频" : "本批已暂停，进度已保留"}
      </strong>
      <span>{holdReason ? "已保存视频" : "视频完成"} {batch.completed}/{batch.total}</span>
    </div>
    <progress max={batch.total} value={batch.completed} aria-label="本批视频完成进度" />
    {holdReason ? <div className="video-batch-root-cause"><p>{holdReason}</p><p>原视频和任务记录保留。仅在明确选择续做或重制后建立新任务，不会自动恢复旧队列。</p></div> : blocked ? <div className="video-batch-root-cause">
      <b>{blocked.title}</b>
      <p>{blocked.recoveryBlock === "unknown" ? "提交结果未知，已阻止重复提交。请联系管理员核对服务商订单。" : "请到一键成片核对原订单退款状态，确认后再处理补交。"}</p>
      {batch.interrupted.some(task=>!task.recoveryBlock) && <p>其余可恢复任务可以在任务中心单独核对。</p>}
    </div> : batch.failed ? <div className="video-batch-root-cause">
      <b>{batch.failed.title}</b>
      <p>{channelMessage || batch.failed.error || "该任务失败，错误详情暂不可用。"}</p>
      {channelDetail ? <details><summary>查看接口错误详情</summary><p>{channelDetail}</p></details> : null}
      <p>已完成的视频会保留。{batch.interrupted.length ? `另有 ${batch.interrupted.length} 组暂停，详情见任务中心。` : ""}</p>
      <button className="button primary compact" type="button" disabled={busy || batch.active} onClick={() => onRetry(batch.failed!)}>
        {busy ? <LoaderCircle className="spinning" size={15} /> : <RotateCcw size={15} />}
        {busy ? "正在继续原队列…" : "重试失败任务（消耗额度）"}
      </button>
    </div> : batch.running ? <p>
      {running.length === 1 ? batch.running.title + "。" : `正在处理 ${running.length} 段视频。`}
      {submitted > 0 && `${submitted} 段已收到任务号，等待生成结果。`}
      {pending > 0 && `${pending} 段尚未收到任务号，请勿重复提交。`}
      {batch.queued > 0 && `另有 ${batch.queued} 段排队中，将自动继续。`}
    </p>
      : batch.queued ? <p>已保存 {batch.queued} 组待执行任务，正在等待队列处理。</p>
      : !complete ? <p>队列中断，已有视频和任务记录均已保留。</p> : null}
    {onOpenTasks ? <button className="button secondary compact" type="button" onClick={onOpenTasks}>查看全部任务与结果</button> : null}
  </section>;
}
