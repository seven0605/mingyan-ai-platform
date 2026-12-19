import {
  BadgeCheck,
  Clock3,
  FileCheck2,
  ListChecks,
  Pencil,
  Save,
  ScrollText,
  Sparkles,
  X,
} from "lucide-react";
import { useState } from "react";
import type { Screenplay, ScreenplayOrigin } from "../types";

interface ScreenplayPanelProps {
  screenplay: Screenplay;
  stale: boolean;
  saving: boolean;
  approving: boolean;
  refiningEpisode: number | null;
  batchRefining: boolean; batchRefineProgress: { done: number; total: number };
  onRefineBatch: () => Promise<void>;
  onSave: (screenplay: Screenplay) => Promise<void>;
  onApprove: () => Promise<void>;
  onRefineEpisode: (episodeNumber: number) => Promise<void>;
}

const originLabels: Record<ScreenplayOrigin, string> = {
  source: "原著事实",
  translation: "合理转译",
  suggestion: "建议补全",
};

function formatGeneratedAt(value: string) {
  return new Intl.DateTimeFormat("zh-CN", {
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  }).format(new Date(value));
}

function readableContinuity(note: string): string {
  const start = note.indexOf('{');
  if (start < 0) return note;
  try {
    const data = JSON.parse(note.slice(start)) as Record<string, unknown>;
    const fields = [['timeAndPlace', '时间地点'], ['characterStates', '人物状态'], ['relationships', '关系'],
      ['knownInformation', '知情状态'], ['props', '道具'], ['unresolvedThreads', '未解决伏笔']];
    const parts = fields.flatMap(([key, label]) => typeof data[key] === 'string' ? [`${label}：${data[key]}`]
      : Array.isArray(data[key]) && data[key].every((v: unknown) => typeof v === 'string') ? [`${label}：${data[key].join('；')}`] : []);
    return parts.length ? note.slice(0, start) + parts.join('；') : note;
  } catch { return note; }
}

export function ScreenplayPanel({
  screenplay,
  stale,
  saving,
  approving,
  refiningEpisode, batchRefining, batchRefineProgress, onRefineBatch,
  onSave,
  onApprove,
  onRefineEpisode,
}: ScreenplayPanelProps) {
  const [activeEpisodeNumber, setActiveEpisodeNumber] = useState(
    screenplay.episodes[0]?.episodeNumber ?? 1,
  );
  const [draft, setDraft] = useState(screenplay);
  const [editing, setEditing] = useState(false);
  const [dirty, setDirty] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const episode =
    draft.episodes.find((item) => item.episodeNumber === activeEpisodeNumber)
    ?? draft.episodes[0];
  const timingOutsideTolerance = draft.episodes.filter(
    (item) => Math.abs(item.estimatedSeconds - item.targetSeconds) > 10,
  );
  const fidelityPending = draft.episodes.filter(
    (item) => item.fidelityStatus !== "passed",
  );

  if (!episode) return null;

  const updateBeat = (
    sceneIndex: number,
    beatIndex: number,
    field: "speaker" | "text" | "estimatedSeconds",
    value: string | number,
  ) => {
    setDraft((current) => ({
      ...current,
      episodes: current.episodes.map((currentEpisode) => (
        currentEpisode.episodeNumber !== episode.episodeNumber
          ? currentEpisode
          : {
              ...currentEpisode,
              scenes: currentEpisode.scenes.map((scene) => (
                scene.index !== sceneIndex
                  ? scene
                  : {
                      ...scene,
                      beats: scene.beats.map((beat, index) => {
                        if (index !== beatIndex) return beat;
                        if (field === "estimatedSeconds") {
                          return { ...beat, estimatedSeconds: Number(value) };
                        }
                        return { ...beat, [field]: String(value) };
                      }),
                    }
              )),
            }
      )),
    }));
    setDirty(true);
    setActionError(null);
  };

  const cancelEditing = () => {
    setDraft(screenplay);
    setEditing(false);
    setDirty(false);
    setActionError(null);
  };

  const saveEditing = async () => {
    const hasBlankBeat = draft.episodes.some((item) =>
      item.scenes.some((scene) => scene.beats.some((beat) => !beat.text.trim())),
    );
    if (hasBlankBeat) {
      setActionError("动作、对白或旁白内容不能为空。");
      return;
    }
    try {
      setActionError(null);
      await onSave(draft);
      setEditing(false);
      setDirty(false);
    } catch (error: unknown) {
      setActionError(error instanceof Error ? error.message : "剧本保存失败");
    }
  };

  const approveDraft = async () => {
    try {
      setActionError(null);
      await onApprove();
    } catch (error: unknown) {
      setActionError(error instanceof Error ? error.message : "剧本确认失败");
    }
  };

  const refineEpisode = async () => {
    try {
      setActionError(null);
      await onRefineEpisode(episode.episodeNumber);
    } catch (error: unknown) {
      setActionError(error instanceof Error ? error.message : "单集 AI 定稿失败");
    }
  };

  return (
    <section className="screenplay-panel" inert={saving} data-director-edit={dirty} data-director-pending={dirty || saving || batchRefining || refiningEpisode !== null} aria-label="逐场剧本结果">
      <header className="screenplay-heading">
        <div>
          <div className="screenplay-title-line">
            <h2>完整剧本 · 修改与确认</h2>
            <span className={`screenplay-status ${screenplay.status}`}>
              {screenplay.sourceScopeIssue ? "原文范围错误 · 旧稿保留" : screenplay.status === "approved" ? "已人工确认" : "编辑草稿"}
            </span>
          </div>
          <p>
            {screenplay.model} · {screenplay.adaptationMode === "faithful" ? "忠实改编" : "商业短剧强化"}
            {" · "}更新于 {formatGeneratedAt(screenplay.updatedAt)}
          </p>
        </div>
        <div className="screenplay-heading-actions">
          {stale ? <span className="analysis-stale">原文或策划已更新，需要重新生成</span> : null}
          {editing ? (
            <>
              <button className="button secondary compact" type="button" disabled={saving} onClick={cancelEditing}>
                <X size={15} /> 取消
              </button>
              <button className="button primary compact" type="button" disabled={!dirty || saving} onClick={saveEditing}>
                <Save size={15} /> {saving ? "保存中…" : "保存并重算"}
              </button>
            </>
          ) : (
            <>
              <button className="button secondary compact" type="button" disabled={stale || approving || refiningEpisode !== null || batchRefining} onClick={() => setEditing(true)}>
                <Pencil size={15} /> 编辑剧本
              </button>
              <button
                className="button primary compact"
                type="button"
                disabled={
                  stale
                  || Boolean(screenplay.sourceScopeIssue)
                  || saving
                  || approving
                  || refiningEpisode !== null
                  || screenplay.status === "approved"
                  || batchRefining
                }
                onClick={approveDraft}
              >
                <BadgeCheck size={15} /> {approving ? "确认中…" : "确认当前稿并进入分镜"}
              </button>
            </>
          )}
        </div>
      </header>

      <div className="screenplay-workflow-note">
        <div>
          {screenplay.sourceScopeIssue ? <strong role="alert">{screenplay.sourceScopeIssue} 此处旧稿仅供查阅；以上方正文任务为准，重新出稿后再确认。</strong> : editing ? (
            <span>可修改每条画面、对白、旁白及秒数；保存后由本地服务重新汇总场次与单集时长。</span>
          ) : screenplay.status === "approved" ? (
            <span>本版已人工确认，可以制作分镜；再次编辑并保存会恢复为草稿。</span>
          ) : (
            <span>本批 {draft.episodes.length} 集已生成，可直接采用当前稿进入分镜。AI复核和压缩为可选项，不影响确认。
              {timingOutsideTolerance.length > 0 ? ` ${timingOutsideTolerance.length}集估算时长与目标有偏差。` : ''}
              {fidelityPending.length > 0 ? ' 尚有内容未经AI复核，确认不代表AI检查通过。' : ''}
            </span>
          )}
          {actionError ? <strong role="alert">{actionError}</strong> : null}
        </div>
        <details className="screenplay-optional-review"><summary>可选：AI复核与压缩（消耗文本额度）</summary>
        <div className="screenplay-batch-review">
          <button className="button secondary compact" disabled={editing || stale || saving || approving || refiningEpisode !== null || screenplay.status === 'approved' || (!fidelityPending.length && !timingOutsideTolerance.length)}
            onClick={() => { setActionError(null); void onRefineBatch().catch((e: unknown) => setActionError(e instanceof Error ? e.message : '整批复核中断')); }}>
            {batchRefining ? `正在整批复核 ${batchRefineProgress.done}/${batchRefineProgress.total} 集…` : '批量AI复核本批（可选，消耗文本额度）'}
          </button>
          {batchRefining ? <div role="status"><progress aria-label="整批复核进度" max={batchRefineProgress.total || 1} value={batchRefineProgress.done} />
            <small>已保存 {batchRefineProgress.done}/{batchRefineProgress.total} 集复核结果；当前第 {refiningEpisode} 集。失败后已完成结果保留。</small></div> : null}
          <details><summary>单集复核（可选）</summary>
        <button
          className="button secondary compact screenplay-refine-button"
          type="button"
          disabled={
            editing
            || stale
            || saving
            || approving
            || refiningEpisode !== null
            || screenplay.status === "approved"
          }
          onClick={refineEpisode}
        >
          <Sparkles size={14} />
          {refiningEpisode === episode.episodeNumber
            ? `正在定稿第 ${episode.episodeNumber} 集…`
            : Math.abs(episode.estimatedSeconds - episode.targetSeconds) > 10
              ? "AI压缩并复核本集（消耗文本额度）"
              : "AI复核本集（消耗文本额度）"}
        </button>
          </details>
        </div>
        </details>
      </div>

      <div className="screenplay-episode-tabs" role="tablist" aria-label="剧集选择">
        {draft.episodes.map((item) => (
          <button
            className={item.episodeNumber === episode.episodeNumber ? "active" : ""}
            type="button"
            role="tab"
            aria-selected={item.episodeNumber === episode.episodeNumber}
            key={item.episodeNumber}
            onClick={() => setActiveEpisodeNumber(item.episodeNumber)}
          >
            <span>
              第 {item.episodeNumber} 集 · {
                item.fidelityStatus === "passed"
                  ? "忠实度通过"
                  : item.fidelityStatus === "review"
                    ? "需人工复核"
                    : "待复核"
              }
            </span>
            <strong>{item.title}</strong>
            <small>{item.estimatedSeconds}s / {item.targetSeconds}s</small>
          </button>
        ))}
      </div>

      <div className="screenplay-episode-overview">
        <div>
          <span>原文范围</span>
          <strong>{episode.sourceRange}</strong>
        </div>
        <div>
          <span>本集任务</span>
          <p>{episode.objective}</p>
        </div>
        <div>
          <span>核心冲突</span>
          <p>{episode.centralConflict}</p>
        </div>
        <div>
          <span>状态变化</span>
          <p>{episode.stateChange}</p>
        </div>
      </div>

      <div className="screenplay-scene-list">
        {episode.scenes.map((scene) => (
          <article className="screenplay-scene" key={`${episode.episodeNumber}-${scene.index}`}>
            <header>
              <div className="screenplay-scene-index">{String(scene.index).padStart(2, "0")}</div>
              <div>
                <h3>{scene.heading}</h3>
                <p>{scene.characters.join("、")}{scene.props.length ? ` · 道具：${scene.props.join("、")}` : ""}</p>
              </div>
              <span><Clock3 size={14} /> {scene.estimatedSeconds}s</span>
            </header>

            <div className="screenplay-scene-purpose">
              <p><b>目标</b>{scene.objective}</p>
              <p><b>阻力</b>{scene.obstacle}</p>
            </div>

            <div className={`screenplay-beats ${editing ? "editing" : ""}`}>
              {scene.beats.map((beat, index) => (
                <div className={`screenplay-beat ${beat.kind}`} key={`${scene.index}-${index}`}>
                  <div className="screenplay-beat-body">
                    {beat.kind === "action" ? <span className="screenplay-beat-label">画面</span> : null}
                    {beat.kind !== "action" && !editing ? <strong>{beat.speaker || "旁白"}</strong> : null}
                    {editing && beat.kind !== "action" ? (
                      <input
                        aria-label={`第 ${episode.episodeNumber} 集第 ${scene.index} 场第 ${index + 1} 条说话人`}
                        className="screenplay-speaker-input"
                        value={beat.speaker}
                        onChange={(event) => updateBeat(scene.index, index, "speaker", event.target.value)}
                      />
                    ) : null}
                    {editing ? (
                      <textarea
                        aria-label={`第 ${episode.episodeNumber} 集第 ${scene.index} 场第 ${index + 1} 条内容`}
                        value={beat.text}
                        rows={2}
                        onChange={(event) => updateBeat(scene.index, index, "text", event.target.value)}
                      />
                    ) : <p>{beat.text}</p>}
                  </div>
                  <div className="screenplay-beat-meta">
                    <span className={`origin-${beat.origin}`}>{originLabels[beat.origin]}</span>
                    <span>{beat.sourceRef}</span>
                    {editing ? (
                      <label className="screenplay-seconds-input">
                        <input
                          aria-label={`第 ${episode.episodeNumber} 集第 ${scene.index} 场第 ${index + 1} 条秒数`}
                          type="number"
                          min={1}
                          max={120}
                          value={beat.estimatedSeconds}
                          onChange={(event) => updateBeat(scene.index, index, "estimatedSeconds", event.target.value)}
                        />
                        秒
                      </label>
                    ) : <span>{beat.estimatedSeconds}s</span>}
                  </div>
                </div>
              ))}
            </div>

            <footer><FileCheck2 size={14} /> <b>场次结果</b>{scene.result}</footer>
          </article>
        ))}
      </div>

      <div className="screenplay-ending-grid">
        <section>
          <h3><ScrollText size={16} /> 本集收束</h3>
          <p><b>结束状态</b>{episode.endingState}</p>
          {episode.hook ? <p><b>结尾钩子</b>{episode.hook}</p> : null}
        </section>
        <section>
          <h3><ListChecks size={16} /> 质量与连续性</h3>
          <ul>
            {episode.qualityNotes.map((note, index) => <li key={`${index}-${note}`}>{readableContinuity(note)}</li>)}
            {episode.fidelityNotes.length ? episode.fidelityNotes.map((note, index) => (
              <li className={`fidelity-${episode.fidelityStatus}`} key={`fidelity-${index}-${note}`}>
                忠实度复核：{note}
              </li>
            )) : <li className="fidelity-unchecked">忠实度复核：尚未执行。</li>}
            {draft.continuityNotes.map((note, index) => <li key={`continuity-${index}-${note}`}>{readableContinuity(note)}</li>)}
          </ul>
        </section>
      </div>
    </section>
  );
}
