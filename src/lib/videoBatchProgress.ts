import type { ProjectTask } from "../types";

export function latestVideoBatch(tasks: ProjectTask[]) {
  const videos = tasks.filter((task) => task.type === "video" && task.batchId);
  const newest = [...videos].sort((a, b) => b.createdAt.localeCompare(a.createdAt))[0];
  if (!newest) return null;
  const items = videos.filter((task) => task.batchId === newest.batchId)
    .sort((a, b) => a.createdAt.localeCompare(b.createdAt) || a.id.localeCompare(b.id));
  const failed = items.find((task) => task.status === "failed");
  const running = items.find((task) => task.status === "running");
  const interrupted = items.filter((task) => task.status === "interrupted");
  const completed = items.filter((task) => task.status === "completed").length;
  return { id: newest.batchId, items, failed, running, interrupted,
    completed, total: items.length,
    active: items.some((task) => task.status === "running" || task.status === "queued"),
    queued: items.filter((task) => task.status === "queued").length,
  };
}
