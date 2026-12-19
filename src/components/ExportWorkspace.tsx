import { EpisodeDownloads } from "./EpisodeDownloads";
import { useCallback, useEffect, useState } from "react";
import { ArrowLeft, Download, Film, RefreshCw } from "lucide-react";
import { getLocalExportBatches, getLocalExports, retryLocalExport, startLocalExport } from "../lib/api";
import type { LocalExportBatch, LocalVideoExport, Project } from "../types";

export function ExportWorkspace({ project, onBack, onOpenVideo }: {
  project: Project | null; onBack: () => void; onOpenVideo: () => void;
}) {
  const [batches, setBatches] = useState<LocalExportBatch[]>([]);
  const [exports, setExports] = useState<LocalVideoExport[]>([]);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const load = useCallback(async () => {
    if (!project) return;
    const [nextBatches, nextExports] = await Promise.all([getLocalExportBatches(project.id), getLocalExports(project.id)]);
    setBatches(nextBatches); setExports(nextExports); setError("");
  }, [project]);
  useEffect(() => {
    let active = true;
    if (!project) { setLoading(false); return; }
    Promise.all([getLocalExportBatches(project.id), getLocalExports(project.id)])
      .then(([nextBatches, nextExports]) => { if (active) { setBatches(nextBatches); setExports(nextExports); } })
      .catch((reason: unknown) => { if (active) setError(reason instanceof Error ? reason.message : "读取导出状态失败"); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [project]);
  const active = exports.some((item) => item.status === "queued" || item.status === "running");
  const waitingForAutomatic = batches.some((batch) => batch.autoExportPending);
  useEffect(() => {
    if (!active && !waitingForAutomatic) return;
    let stopped = false;
    let timer: ReturnType<typeof setTimeout>;
    const poll = async () => {
      try { if (!stopped) await load(); }
      catch (reason) { if (!stopped) setError(reason instanceof Error ? reason.message : "刷新进度失败"); }
      finally { if (!stopped) timer = setTimeout(() => void poll(), 2000); }
    };
    timer = setTimeout(() => void poll(), 1000);
    return () => { stopped = true; clearTimeout(timer); };
  }, [active, waitingForAutomatic, load]);
  async function start(batchId: string, retryId?: string) {
    if (!project || busy) return;
    setBusy(true); setError("");
    try {
      if (retryId) await retryLocalExport(project.id, retryId);
      else await startLocalExport(project.id, batchId);
      await load();
    } catch (reason) { setError(reason instanceof Error ? reason.message : "启动导出失败"); }
    finally { setBusy(false); }
  }
  return <main className="local-export-page">
    <button className="text-back" onClick={onBack}><ArrowLeft size={16} /> 返回首页</button>
    <header><h1>成片导出</h1><p>{project ? `${project.name} · 按集数、镜头顺序拼接本机视频` : "请先在「我的项目」中选择项目"}</p></header>
    {error ? <p className="local-export-error" role="alert">{error}</p> : null}
    {project ? <>
      <section className="local-export-panel" aria-label="可导出视频批次">
        <div className="local-export-title"><h2><Film size={20} /> 一键本地成片</h2><button className="button secondary compact" disabled={busy || loading} onClick={() => void load().catch((reason: unknown) => setError(reason instanceof Error ? reason.message : "刷新失败"))}><RefreshCw size={16} /> 刷新</button></div>
        <p>一键生成的新批次完成后，会自动在本机拼接成片，无需再次确认。旧批次也可手动导出；保留原片和原声，不调用模型。</p>
        <p className="local-export-hint">画幅沿用第一条片段，统一为24帧 MP4；保留原声，缺少声音的片段补静音。当前提供直接拼接，暂不添加转场、配乐或字幕。</p>
        {loading ? <p role="status">正在读取本机视频…</p> : !batches.length ? <div className="local-export-empty"><p>本项目还没有视频批次。完成视频制作后，可在这里整批导出。</p><button className="button secondary" onClick={onOpenVideo}>前往视频工作台</button></div> : batches.map((batch) => <article className="local-export-batch" key={batch.batchId}>
          <div><h3>{new Date(batch.createdAt).toLocaleString()} · {batch.clipCount}条片段</h3><p>已完成 {batch.completedCount}/{batch.clipCount} 条</p>
            {batch.reusedClipCount ? <p>沿用已完成 {batch.reusedClipCount} 条 + 本次制作 {batch.newClipCount} 条，按镜头顺序整集合成。</p> : null}
            {batch.autoExportPending ? <p role="status">{batch.ready ? "视频已齐，正在启动自动拼接…" : "视频全部完成后将自动拼接，无需再次点击。"}</p> : batch.autoExportRequested ? <p className="local-export-hint">本批已开启自动成片，处理结果见下方导出记录。</p> : null}
            {batch.autoExportError ? <p className="local-export-error">自动拼接未启动：{batch.autoExportError} 可修复后本地导出，不会重新生成视频。</p> : null}
            {batch.reasons.map((reason) => <p className="local-export-hint" key={reason}>{reason}</p>)}
            <details><summary>查看拼接顺序</summary><ol>{batch.clips.map((clip) => <li key={clip.id}>{clip.title}</li>)}</ol></details>
          </div>
          <button className="button primary" disabled={!batch.ready || busy || active || batch.autoExportPending} onClick={() => void start(batch.batchId)}>{batch.autoExportPending ? "等待自动成片" : "一键拼接并导出（本地免费）"}</button>
        </article>)}
      </section>
      <section className="local-export-panel" aria-label="成片导出记录"><h2>导出进度与记录</h2>
        {!exports.length ? <p>导出开始后，这里会显示处理进度和成片下载入口。</p> : exports.map((item) => <article className="local-export-record" key={item.id}>
          <h3>{new Date(item.createdAt).toLocaleString()} · {item.clipCount}条片段</h3>
          <p role="status">{item.stage} · {item.completedSteps}/{item.stepCount}项处理完成</p>
          <progress max={item.stepCount} value={item.completedSteps} aria-label="本地导出处理进度" />
          {item.error ? <p className="local-export-error">{item.error}</p> : null}
          {item.downloadUrl && item.result ? <><p>{item.result.durationSeconds.toFixed(2)}秒 · {item.result.width}×{item.result.height}</p><video controls preload="metadata" src={item.downloadUrl} /><a className="button primary" href={item.downloadUrl + "?download=true"}><Download size={16} /> 下载 MP4 成片</a></> : null}
          <EpisodeDownloads item={item} />
          {item.status === "failed" || item.status === "interrupted" ? <button className="button secondary" disabled={busy || active} onClick={() => void start(item.batchId, item.id)}>重试本地导出（免费）</button> : null}
        </article>)}
      </section>
    </> : null}
  </main>;
}
