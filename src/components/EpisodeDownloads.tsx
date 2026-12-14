import type { LocalVideoExport } from "../types";
import "./film.css";

export function EpisodeDownloads({ item }: { item: LocalVideoExport }) {
  if (!item.episodes?.length) return null;
  return <details className="episode-downloads">
    <summary>分集下载 · {item.episodes.length} 集</summary>
    <div>{item.episodes.map(episode =>
      <a key={episode.episodeNumber} href={episode.downloadUrl + "?download=true"} download>
        <strong>第 {episode.episodeNumber} 集</strong>
        <span>{episode.durationSeconds.toFixed(1)} 秒 · MP4 ↓</span>
      </a>
    )}</div>
  </details>;
}
