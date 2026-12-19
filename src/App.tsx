import { SyncSettings } from "./components/SyncSettings";
import { EditorGuard } from "./components/EditorGuard";
import { PageBoundary } from "./components/PageBoundary";
import { FeatureHome } from "./components/FeatureHome";
import { pages, projectTools } from "./navigation";
import { ProjectHome } from "./components/ProjectHome";
import { CreativeCanvas } from "./components/CreativeCanvas";
import { lazy, Suspense, useEffect, useRef, useState } from "react";
import { FilmStudio } from "./components/FilmStudio";
import { CreateProjectDialog } from "./components/CreateProjectDialog";
import { PromptTemplates } from "./components/PromptTemplates";
import { ExportWorkspace } from "./components/ExportWorkspace";
import { PlaceholderPage } from "./components/PlaceholderPage";
import { Sidebar } from "./components/Sidebar";
import { TaskCenter } from "./components/TaskCenter";
import { TopBar } from "./components/TopBar";
import { Workspace } from "./components/Workspace";
import { useProjects } from "./hooks/useProjects";
import { runtimeModels, type Capabilities } from "./lib/api";
import type {PageId} from "./types";
import { useNavigation } from "./hooks/useNavigation";

const SkillLibrary = lazy(() => import("./components/SkillLibrary"));
const Director = lazy(() => import("./components/Director"));

const AssetWorkspace = lazy(() => import("./components/AssetWorkspace").then(m => ({default:m.AssetWorkspace})));
const VideoWorkspace = lazy(() => import("./components/VideoWorkspace").then(m => ({default:m.VideoWorkspace})));
const SourceEditor = lazy(() => import("./components/SourceEditor").then(m => ({default:m.SourceEditor})));
const StoryboardWorkspace = lazy(() => import("./components/StoryboardWorkspace").then(m => ({default:m.StoryboardWorkspace})));
const MediaLibrary = lazy(() => import("./components/MediaLibrary"));

export default function App() {
  const { focus, openEpisode, activePage, currentProjectId, navigate: navigatePage, fromSidebar, guard, modalBack, leaveCanvas } = useNavigation();
  const [createDialogOpen, setCreateDialogOpen] = useState(false);
  const [models, setModels] = useState<Capabilities>();
  const {text:textModelSettings, image:imageModelSettings, video:videoModelSettings,
    comfy:comfyUIVideoSettings, backend:videoBackendSettings}=models??{};
  const {
    projects,
    currentProject,
    loading,
    error,
    createProject,
    deleteProject,
    restoreProject,
    refreshProjects,
    refreshing,
    updateStage,
  } = useProjects(currentProjectId);
  const stageKey=[currentProjectId,focus?.episodeNumber,focus?.contentVersion].join("/");
  const stageLink=(page:"storyboard"|"assets"|"video")=>()=>focus?openEpisode(page,focus):fromSidebar(page);
  const editorHost = useRef<HTMLDivElement>(null);
  const home = activePage === "workspace";
  const choosingProject = activePage === "projects" || (projectTools.includes(activePage) && !currentProject);
  const openProject = (id: string, page: PageId) => {
    navigatePage(page, id);
  };
  useEffect(() => {
    window.scrollTo(0, 0);
  }, [activePage, choosingProject]);

  useEffect(() => {
    let live=true;
    function read(){void runtimeModels().then(value=>{if(live)setModels(value)}).catch(()=>{if(live)setModels(undefined)})}
    read();
    window.addEventListener("focus",read);
    return ()=>{live=false;window.removeEventListener("focus",read)};
  },[]);

  if (activePage === "canvas") {
    return <CreativeCanvas onBack={leaveCanvas} guard={guard} />;
  }

  return (
    <>
      <div className="app-shell">
        <Sidebar activePage={activePage} onNavigate={fromSidebar} />
        <div className="app-main" ref={editorHost}>
          {!home && !choosingProject && activePage !== "director" && activePage !== "library" && <TopBar />}
          <PageBoundary key={activePage} home={() => navigatePage("workspace")}>
          <Suspense fallback={<p className="ph-empty" role="status">正在打开工作台…</p>}>
          {(activePage==="skills" || (currentProject && ["source","storyboard","assets","video"].includes(activePage))) &&
            <EditorGuard key={currentProjectId} host={editorHost} guard={guard} section={pages[activePage].label}/>}
          {home ? (
            <FeatureHome projects={projects} onOpen={openProject} navigate={navigatePage} onCreate={() => setCreateDialogOpen(true)}
              loading={loading} error={error} />
          ) : activePage === "director" && currentProject ? (
            <Suspense fallback={<p className="ph-empty">正在打开导演模式…</p>}>
              <Director refreshProjects={refreshProjects} openEpisode={openEpisode} initialEpisode={focus?.episodeNumber} guard={guard} key={currentProject.id} project={currentProject} models={models}
                choose={() => navigatePage("director", "")} navigate={navigatePage}
                onCreate={() => setCreateDialogOpen(true)} updateStage={updateStage} />
            </Suspense>
          ) : choosingProject ? (
            <ProjectHome key={activePage} projects={projects} loading={loading} error={error}
              refresh={refreshProjects} refreshing={refreshing}
              destination={activePage}
              onOpen={openProject}
              onDelete={deleteProject} onRestore={restoreProject}
              onCreate={() => setCreateDialogOpen(true)} />
          ) : activePage === "library" && currentProject ? (
            <MediaLibrary key={currentProject.id} project={currentProject}
              choose={() => navigatePage("library", "")} navigate={navigatePage}/>
          ) : activePage === "overview" ? (
            <Workspace
              key={currentProject?.id ?? "no-project"}
              projects={projects}
              currentProject={currentProject ?? undefined}
              loading={loading}
              backendError={error}
              onCreateProject={() => setCreateDialogOpen(true)}
              onSelectProject={id => openProject(id, "film")}
              onUpdateStage={updateStage}
              onContinueProject={() => navigatePage("film")}
              onOpenTasks={() => navigatePage("tasks")}
              textModelConfigured={textModelSettings?.configured ?? false}
              imageModelConfigured={imageModelSettings?.configured ?? false}
              videoModelConfigured={videoBackendSettings?.configured ?? false}
            />
          ) : activePage === "film" ? (
            <FilmStudio key={currentProject?.id} project={currentProject} projects={projects} select={id => openProject(id, "film")}
              navigate={navigatePage} create={() => setCreateDialogOpen(true)}
              video={videoBackendSettings?.activeBackend === "api" ? videoModelSettings??null : null} />
          ) : activePage === "source" ? (
            <SourceEditor
              key={currentProject?.id ?? "no-project"}
              project={currentProject ?? undefined}
              onBack={() => fromSidebar("workspace")}
              onCreateProject={() => setCreateDialogOpen(true)}
              onAdvanceToStoryboard={async () => {
                await updateStage("storyboard");
                navigatePage("storyboard");
              }}
            />
          ) : activePage === "storyboard" ? (
            <StoryboardWorkspace openEpisode={openEpisode} initialEpisode={focus?.episodeNumber}
              key={stageKey}
              project={currentProject}
              defaultTargetModel={videoBackendSettings?.activeBackend === "comfyui"
                ? comfyUIVideoSettings?.model ?? ""
                : videoModelSettings?.model ?? ""}
              onBack={() => fromSidebar("workspace")}
              onOpenScreenplay={() => fromSidebar("source")}
              onOpenAssets={() => fromSidebar("assets")}
              onOpenFilm={() => fromSidebar("film")}
              onOpenSkills={() => fromSidebar("skills")}
            />
          ) : activePage === "assets" ? (
            <AssetWorkspace focus={focus} showFull={()=>fromSidebar("assets")}
              key={stageKey}
              project={currentProject}
              onBack={() => fromSidebar("workspace")}
              onOpenScreenplay={() => fromSidebar("source")}
              onOpenVideo={stageLink("video")}
              onOpenBoards={stageLink("storyboard")}
              onAssetsReady={() => updateStage("assets")}
              imageModelConfigured={imageModelSettings?.configured ?? false}
            />
          ) : activePage === "video" ? (
            <VideoWorkspace assetTools={{imageModelConfigured:!!imageModelSettings?.configured,refreshProjects}} focus={focus} showFull={()=>fromSidebar("video")}
              key={stageKey}
              project={currentProject}
              onBack={() => fromSidebar("workspace")}
              onOpenAssets={stageLink("assets")}
              onOpenBoards={stageLink("storyboard")}
              onOpenTasks={() => fromSidebar("tasks")}
              onQueued={() => navigatePage("tasks")}
              onPlanReady={() => updateStage("video")}
              videoModelConfigured={videoBackendSettings?.configured ?? false}
              activeVideoBackend={videoBackendSettings?.activeBackend ?? "api"}
            />
          ) : activePage === "export" ? (
            <ExportWorkspace key={currentProject?.id ?? "no-project"} project={currentProject} onBack={() => navigatePage("workspace")} onOpenVideo={() => navigatePage("video")} />
          ) : activePage === "skills" ? (
            <SkillLibrary projectId={currentProjectId} back={()=>fromSidebar("storyboard")}
              open={id=>openProject(id,"storyboard")}/>
          ) : activePage === "prompts" ? (
            <PromptTemplates onBack={() => navigatePage("workspace")} />
          ) : activePage === "sync" ? (
            <SyncSettings/>
          ) : activePage === "tasks" ? (
            <TaskCenter
              key={currentProject?.id ?? "no-project"}
              project={currentProject ?? undefined}
              onBack={() => navigatePage("workspace")}
              onOpenAssets={() => navigatePage("assets")}
              onOpenExport={() => navigatePage("export")}
            />
          ) : (
            <PlaceholderPage title={pages[activePage].label} onBack={() => navigatePage("workspace")} />
          )}
          </Suspense>
          </PageBoundary>
        </div>
      </div>
      <CreateProjectDialog
        open={createDialogOpen} back={modalBack} director={activePage === "director"}
        onClose={() => setCreateDialogOpen(false)}
        onCreate={async input => {
          const project = await createProject(input);
          openProject(project.id, projectTools.includes(activePage) ? activePage : "film");
        }}
      />
    </>
  );
}
