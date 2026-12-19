import { useEffect, useState } from "react";
import type { LongformRun } from "../types";

export interface ActiveLongformStep { label: string; startedAt: number }

export function describeLongformStep(run: LongformRun): string {
  if (run.phase === "analysis") {
    const next = run.batches[run.analyzedBatches];
    return `理解第${run.analyzedBatches + 1}/${run.batches.length}段${next ? ` · ${next.title}` : ""}`;
  }
  if (run.phase === "bible") return "汇总当前批的故事设定与连续性";
  if (run.phase === "outline") return `编排第${run.outline.length + 1}集起的分集规划`;
  if (run.phase === "episodes") {
    const start = (run.episodeOffset ?? 0) + run.episodes.length + 1;
    if (run.settings.generationMode === 'direct') {
      let size = 0;
      const maximum = Math.min(3, Math.max(1, Math.floor(360 / run.settings.targetSeconds)));
      const selected = run.ranges.slice(run.episodes.length, run.episodes.length + maximum).filter((range, index) => {
        size += range.end - range.start;
        return index === 0 || size <= run.settings.inputBudget;
      }).length;
      return `生成全剧第${start}${selected > 1 ? `—${start + selected - 1}` : ''}集正文 · 已保存${run.episodes.length}/${run.settings.episodeCount}集`;
    }
    return `生成全剧第${start}集正文`;
  }
  return "处理当前步骤";
}

export function LongformProgress({ run, active, busy, pauseRequested, error }: {
  run: LongformRun | null; active: ActiveLongformStep | null; busy: boolean;
  pauseRequested: boolean; error: string | null;
}) {
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    if (!active) return;
    setNow(Date.now());
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [active?.startedAt]);
  if (!run) return busy ? <p role="status">正在建立本批任务，请稍候…</p> : null;
  const analysis = run.phase === "analysis";
  const bible = run.phase === "bible";
  const outline = run.phase === "outline" || run.phase === "outline_review";
  const total = analysis ? run.batches.length : bible ? (run.bibleProgress?.total ?? 0) : run.settings.episodeCount;
  const completed = analysis ? run.analyzedBatches : bible ? (run.bibleProgress?.completed ?? 0) : outline ? run.outline.length : run.episodes.length;
  const percent = bible && !run.bibleProgress ? null : total === 0 ? 100 : Math.min(100, Math.floor(completed / total * 100));
  const title = analysis ? "准备 1/3 · 原文理解" : bible ? "准备 2/3 · 汇总故事设定"
    : outline ? "准备 3/3 · 分集规划" : "剧本正文生成";
  const awaitingReview = Boolean(run.pendingReview && !run.pendingReview.assetsOnly && !run.pendingReview.deferred);
  const paused = pauseRequested && !busy && ["analysis", "bible", "outline", "episodes"].includes(run.phase);
  const state = active ? pauseRequested ? "本步完成后暂停" : "正在处理"
    : busy ? "正在保存或读取" : awaitingReview ? "等待核对原文依据" : error ? "已停止，请查看报错"
    : run.phase === "batch_review" ? "等待你整批确认" : run.phase === "outline_review" ? "等待你采用分集规划"
    : run.phase === "complete" ? "逐集剧本已完成" : paused ? "已暂停，进度已保存" : "等待继续";
  const seconds = active ? Math.max(0, Math.floor((now - active.startedAt) / 1000)) : 0;
  const elapsed = `${String(Math.floor(seconds / 60)).padStart(2, "0")}:${String(seconds % 60).padStart(2, "0")}`;
  return <section className={`longform-live-progress ${active ? "is-running" : ""}`} aria-label="当前任务进度">
    <header><strong>{title}</strong><span role="status">{state}</span></header>
    <div className="live-progress-count">
      <span>{bible && total === 0 ? "无需分组合并，等待保存设定" : `已保存 ${completed}/${total} ${analysis ? "段" : bible ? "次合并" : "集"}`}</span>
      <strong>{percent === null ? "无细分百分比" : `${percent}%`}</strong>
    </div>
    <progress aria-label={`${title}进度`} max={100} value={percent === null ? undefined : percent} />
    {active ? <><p className="live-progress-current">{active.label}</p>
      <div className="live-progress-wait"><span className="progress-wait-dot" aria-hidden="true" /><span>等待本步服务回复</span><span aria-live="off">本步已等待 {elapsed}</span></div>
      <small>{pauseRequested ? "已收到暂停请求；当前请求完成并保存后停止，不会继续提交下一步。" : "每完成并保存一段、一次合并或一组分集后更新进度；本步回复中没有可用的细分进度。"}</small></>
      : <p>{run.pendingReview?.importPreview ? "已收到本段回复，可以在本机保存，后续章节不会自动提交。" : awaitingReview ? "先处理下方待核对项，再继续。已完成内容保留。" : run.phase === "batch_review" ? "本批全部剧本已保存，可直接统一确认进入分镜；无需逐集确认或再次调用AI复核。" : run.phase === "outline_review" ? "分集规划已保存，请在下方修改或确认；不会自动生成剧本正文。"
 : run.phase === "complete" ? "逐集生成已完成，继续汇总或最终确认完整剧本。"
        : paused ? "点击当前阶段的继续按钮，从已保存的位置继续。" : "点击继续后执行下一步，已有进度会保留。"}</p>}
  </section>;
}
