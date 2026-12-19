import { useCallback, useEffect, useRef, useState } from "react";
import {
  createProject as createProjectRequest,
  deleteProject as deleteProjectRequest,
  restoreProject as restoreProjectRequest,
  listProjects,
  LocalApiError,
  updateProjectStage,
  type NewProjectInput,
} from "../lib/api";
import type { Project, ProjectStage } from "../types";

export function useProjects(currentProjectId: string) {
  const [projects, setProjects] = useState<Project[]>([]);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const request = useRef(0);
  const channel = useRef<BroadcastChannel | null>(null);

  const refreshProjects = useCallback(async () => {
    const version = ++request.current;
    setRefreshing(true);
    try {
      const latest = await listProjects(AbortSignal.timeout(12000));
      if (version !== request.current) return;
      setProjects(latest);
      setError(null);
    } catch {
      if (version === request.current) setError("请检查本地服务后重试。");
    } finally {
      if (version === request.current) {
        setLoading(false);
        setRefreshing(false);
      }
    }
  }, []);

  useEffect(() => {
    void refreshProjects();
    const bus = typeof BroadcastChannel !== "undefined" ? new BroadcastChannel("mingyan-project-list") : null;
    channel.current = bus;
    return () => { ++request.current; bus?.close(); channel.current = null; };
  }, [refreshProjects]);

  // Refresh pickers across windows without replacing an editor or its unsaved draft.
  const previous = useRef(currentProjectId);
  useEffect(() => {
    const fromProject = previous.current;
    previous.current = currentProjectId;
    if (currentProjectId) {
      if (!fromProject) setRefreshing(false);
      return;
    }
    if (fromProject) void refreshProjects();
    const bus = channel.current;
    const reload = () => void refreshProjects();
    window.addEventListener("focus", reload);
    bus?.addEventListener("message", reload);
    return () => {
      window.removeEventListener("focus", reload);
      bus?.removeEventListener("message", reload);
      // A delayed list response must not unmount the newly selected project.
      ++request.current;
    };
  }, [currentProjectId, refreshProjects]);

  function changed() {
    ++request.current;
    setLoading(false);
    setRefreshing(false);
    setError(null);
    channel.current?.postMessage("refresh");
  }

  const currentProject = projects.find((project) => project.id === currentProjectId) ?? null;
  const createProject = async (input: NewProjectInput) => {
    let project: Project;
    try {
      project = await createProjectRequest(input);
    } catch (failure) {
      if (failure instanceof LocalApiError && failure.status < 500) throw failure;
      // A disconnected POST may have committed locally. Read once and never
      // automatically resubmit. Manual retry keeps the same creation ID.
      const latest = await listProjects(AbortSignal.timeout(6000)).catch(() => []);
      const found = latest.find(p => p.id === input.creationId && p.name === input.name
        && p.description === (input.description || "AI 视频项目"));
      if (!found) throw Error("暂未确认创建结果。保留当前内容重试，不会重复创建。");
      project = found;
    }
    changed();
    setProjects(current => [project, ...current.filter(p => p.id !== project.id)]);
    return project;
  };

  const deleteProject = async (id: string) => {
    await deleteProjectRequest(id);
    changed();
    setProjects(items => items.filter(item => item.id !== id));
  };

  const restoreProject = async (id: string) => {
    const restored = await restoreProjectRequest(id);
    changed();
    setProjects(items => [restored, ...items.filter(item => item.id !== id)]);
  };

  const updateStage = async (stage: ProjectStage) => {
    if (!currentProject) return;
    const updatedProject = await updateProjectStage(currentProject.id, stage);
    changed();
    setProjects(current => current.map(project => project.id === updatedProject.id ? updatedProject : project));
  };

  return {
    projects, currentProject, loading, error, createProject, deleteProject, restoreProject,
    updateStage, refreshProjects, refreshing,
  };
}
