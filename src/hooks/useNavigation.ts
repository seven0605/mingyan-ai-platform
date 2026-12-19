import { useEffect, useRef, useState } from "react";
import { pageIds } from "../navigation";
import type { EpisodeFocus, OpenEpisode, PageId } from "../types";

function route() {
  const hash = window.location.hash.slice(1);
  const page = pageIds.find(id=>id===hash) ?? "workspace";
  const project = window.history.state?.mingyanProject;
  const focus:EpisodeFocus|undefined = window.history.state?.mingyanEpisode;
  const scoped = focus && project && project===focus.projectId && Number.isSafeInteger(focus.episodeNumber)
    && focus.episodeNumber>0 && /^[0-9a-f]{64}$/.test(focus.contentVersion);
  return { page, project: clearsSelection(page) || typeof project !== "string" ? "" : project,
    focus:scoped ? focus : undefined };
}

function clearsSelection(page: PageId) {
  return page === "workspace" || page === "projects";
}

export type LeaveGuard = (resume:()=>void)=>boolean;

// Native indexes cover direct hash edits too. Older webviews use our own
// position in history.state. A picker and a project can share the same hash.
function position(fallback:number) {
  const navigation = (window as Window & {navigation?:{currentEntry?:{index:number}}}).navigation;
  const index = navigation?.currentEntry?.index;
  if (typeof index === "number" && index >= 0) return index;
  const saved = history.state?.mingyanIndex;
  if (Number.isSafeInteger(saved)) return saved as number;
  history.replaceState({...history.state, mingyanIndex:fallback}, "");
  return fallback;
}

export function useNavigation() {
  const [current, setCurrent] = useState(route);
  const guard = useRef<LeaveGuard|null>(null);
  const index = useRef(0);
  const modalBack = useRef<(() => void) | null>(null);

  useEffect(() => {
    index.current = position(0);
    let reverting = false;
    let approved: number | null = null;
    const restore = () => {
      const destination = position(index.current+1);
      if (reverting) {
        if (destination === index.current) {
          reverting = false;
          if (approved !== null) history.go(approved - index.current);
        }
        return;
      }
      if (destination === index.current) return; // hashchange following popstate
      const delta = destination-index.current;
      if (modalBack.current) {
        reverting = true;
        history.go(-delta);
        modalBack.current();
        return;
      }
      if (approved !== destination && guard.current?.(()=>{
        approved = destination;
        if (!reverting) history.go(delta);
      })) {
        // Keep the editor mounted. Restore the actual entry, so cancelling
        // does not duplicate it or erase the user's forward history.
        reverting = true;
        history.go(-delta);
        return;
      }
      approved = null;
      index.current = destination;
      setCurrent(route());
    };
    window.addEventListener("popstate", restore);
    window.addEventListener("hashchange", restore);
    return () => {
      window.removeEventListener("popstate", restore);
      window.removeEventListener("hashchange", restore);
    };
  }, []);

  function navigate(page: PageId, selected = current.project, focus?:EpisodeFocus) {
    if(!pageIds.includes(page))return;
    const project = clearsSelection(page) ? "" : selected;
    if (current.page === page && current.project === project && current.focus === focus) return;
    const canvasOrigin = page === "canvas" ? { ...current, length: history.length+1 } : null;
    const mingyanIndex = index.current+1;
    const state = { mingyanProject: project, mingyanEpisode:focus, canvasOrigin, mingyanIndex };
    window.history.pushState(state, "", "#" + page);
    // Reopening a canvas after Back discards forward entries. An iframe
    // navigation can then make history.length match our predicted size
    // again. Never use a one-step Back for such an ambiguous entry.
    if (canvasOrigin && history.length !== canvasOrigin.length) {
      canvasOrigin.length = -1;
      window.history.replaceState(state, "");
    }
    index.current = position(mingyanIndex);
    setCurrent({ page, project, focus });
  }

  const openEpisode:OpenEpisode=(page,source)=>{
    const {projectId,episodeNumber,contentVersion}=source;
    if(projectId!==current.project)return;
    // Never include a board, script, prompt or private rule in browser history.
    const focus={projectId,episodeNumber,contentVersion};
    const go=()=>{
      if(current.page==="storyboard" || current.page==="director")
        history.replaceState({...history.state,mingyanEpisode:focus},"");
      navigate(page,projectId,focus);
    };
    if(!guard.current?.(go))go();
  };

  function fromSidebar(page:PageId) {
    if (page===current.page && page!=="director" && !current.focus) return;
    const go = ()=>navigate(page, page === "director" ? "" : current.project);
    if (!guard.current?.(go)) go();
  }

  function leaveCanvas() {
    const origin = window.history.state?.canvasOrigin;
    if (origin && history.length === origin.length && history.length > 1) {
      window.history.back();
      return;
    }
    // A nested editor may push its own history entries. Leave the editor
    // in one click even in that case, or when opened from a direct link.
    const page = origin && pageIds.includes(origin.page) ? origin.page : "workspace";
    index.current = position(index.current);
    history.replaceState({ mingyanProject: origin?.project, mingyanIndex:index.current }, "", "#" + page);
    setCurrent(route());
  }

  return { focus:current.focus, openEpisode, activePage: current.page, currentProjectId: current.project, navigate, fromSidebar, guard, modalBack, leaveCanvas };
}
