import { useState } from "react";
import type { StoryboardGroup } from "../types";
import { getSemanticPreview, adoptSemanticBoards, listStoryboardRevisions, restoreStoryboardRevision } from "../lib/api";

export interface StoryboardRevision { id: string; label: string; createdAt: string; episodeCount: number; groupCount: number; }

export interface SemanticPreviewData {
  screenplayUpdatedAt: string;
  storyboardUpdatedAt: string;
  boards: { episodeNumber: number; episodeTitle: string; groups: StoryboardGroup[] }[];
  missingCharacters: { episodeNumber: number; name: string }[];
  persisted: boolean;
}

export function SemanticPreview({ projectId, episodeNumber, onChanged }: { projectId: string; episodeNumber: number; onChanged: () => void }) {
  const [data, setData] = useState<SemanticPreviewData | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [revisions, setRevisions] = useState<StoryboardRevision[]>([]);
  const board = data?.boards.find((item) => item.episodeNumber === episodeNumber);
  async function load() {
    setBusy(true); setError(""); setMessage("");
    try { const [preview, history] = await Promise.all([getSemanticPreview(projectId), listStoryboardRevisions(projectId)]); setData(preview); setRevisions(history); }
    catch (reason) { setError(reason instanceof Error ? reason.message : "预览失败"); }
    finally { setBusy(false); }
  }
  async function changeVersion(revisionId?: string) {
    if (!data || busy) return;
    setBusy(true); setError(""); setMessage("");
    try {
      const versions = { screenplayUpdatedAt: data.screenplayUpdatedAt, storyboardUpdatedAt: data.storyboardUpdatedAt };
      if (revisionId) await restoreStoryboardRevision(projectId, revisionId, versions);
      else await adoptSemanticBoards(projectId, versions);
      const [preview, history] = await Promise.all([getSemanticPreview(projectId), listStoryboardRevisions(projectId)]);
      setData(preview); setRevisions(history); onChanged();
      setMessage(revisionId ? "已恢复历史版本；切换前的分镜也已保留。" : "已采用本批新分段，旧版已保留；未调用模型。");
    } catch (reason) { setError(reason instanceof Error ? reason.message : "版本切换失败"); }
    finally { setBusy(false); }
  }
  return <details className="semantic-preview">
    <summary>预览按完整台词整理的新分段</summary>
    <p>本地结构预览，保留现有剧本与分镜；实际镜内拍法将在导演模板编译时细化。</p>
    <button className="button secondary compact" type="button" disabled={busy} onClick={() => void load()}>{busy ? "正在整理…" : "读取新分段预览（不调用模型）"}</button>
    {error ? <p role="alert">{error}</p> : null}
    {message ? <p role="status">{message}</p> : null}
    {board ? <section aria-label="新分段预览">
      <button className="button primary compact" type="button" disabled={busy} onClick={() => void changeVersion()}>采用本批新分段（旧版自动保留）</button>
      <details><summary>分镜历史版本（{revisions.length}）</summary>
        {revisions.length ? revisions.map((revision) => <div className="semantic-revision" key={revision.id}>
          <p>{new Date(revision.createdAt).toLocaleString()} · {revision.label} · {revision.episodeCount}集 · {revision.groupCount}组</p>
          <button className="button secondary compact" type="button" disabled={busy} onClick={() => void changeVersion(revision.id)}>恢复此版本</button>
        </div>) : <p>采用新分段时会自动保留当前版本。</p>}
      </details>
      <h3>第{board.episodeNumber}集 · {board.groups.length}组 · {board.groups.reduce((sum,group) => sum+group.durationSeconds,0)}秒</h3>
      {data?.missingCharacters.filter((item) => item.episodeNumber === episodeNumber).length ? <p role="status">待补角色资产：{data.missingCharacters.filter((item) => item.episodeNumber === episodeNumber).map((item) => item.name).join("、")}</p> : null}
      {board.groups.map((group) => <details key={group.index} className="semantic-preview-group">
        <summary>第{group.index}组 · {group.startSeconds}—{group.endSeconds}秒 · {group.keyDialogue || "动作段"}</summary>
        <p>出镜：{group.subjects.join("、")}</p>
        {group.segments.map((segment,index) => <p key={index}>{segment.startSeconds}—{segment.endSeconds}秒：{segment.action}</p>)}
        {group.keyDialogue ? <pre>{group.keyDialogue}</pre> : null}
      </details>)}
    </section> : null}
  </details>;
}
