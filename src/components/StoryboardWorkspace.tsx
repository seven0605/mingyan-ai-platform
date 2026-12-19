import { projectCode } from "../lib/projectLabel";
import { useEffect, useMemo, useRef, useState } from "react";
import { EpisodeNavigator } from "./BoardEpisodes";
import { boardEpisodes, type BatchEpisode } from "../lib/boardEpisodes";
import { EpisodeViewer, exportEpisode } from "./DirectorReview";
import { DirectorBoards, type BoardSetup } from "./DirectorBoards";
import { StoryboardHistory } from "./SemanticPreview";
import {
  ArrowLeft,
  CheckCircle2,
  Clapperboard,
  Clock3,
  LoaderCircle,
  Pencil,
  Save,
  ShieldCheck,
  Sparkles,
  X,
} from "lucide-react";
import { getScreenplay, getStoryboards, saveStoryboard } from "../lib/api";
import type {
  EpisodeFocus, OpenEpisode, Project,
  Screenplay,
  Storyboard,
  StoryboardAspectRatio,
  StoryboardGroup,
  StoryboardTargetModel,
} from "../types";

export type BoardNext = {
  setup?:BoardSetup;
  pending:boolean;
  uncertain:boolean;
  missing:number;
  busy:boolean;
  saved?:EpisodeFocus;
};
interface StoryboardWorkspaceProps {
  directorNote?:string;
  onBoardNext?:(next:BoardNext)=>void;
  openEpisode: OpenEpisode;
  initialEpisode?: number;
  project: Project | null;
  defaultTargetModel: string;
  onBack: () => void;
  onOpenScreenplay: () => void;
  onOpenAssets: () => void;
  onOpenFilm?: () => void;
  onOpenSkills: () => void;
}

type StoryboardSegmentTextField = Exclude<
  keyof StoryboardGroup["segments"][number],
  "startSeconds" | "endSeconds"
>;

function boardLabel(board:Storyboard) {
  return (board.directorSkill ? "AI 已采用 · "+board.directorSkill.name :
    board.model.startsWith("local-screenplay-compiler") ? "本地草稿" : "已有分镜") + (board.manuallyEdited?" · 手动修改":"");
}

function timeLabel(seconds: number) {
  const minutes = Math.floor(seconds / 60);
  const remainder = seconds % 60;
  return `${String(minutes).padStart(2, "0")}:${String(remainder).padStart(2, "0")}`;
}

export function StoryboardWorkspace({
  openEpisode, initialEpisode, onBoardNext, directorNote,
  project,
  defaultTargetModel,
  onBack,
  onOpenScreenplay,
  onOpenAssets,
  onOpenFilm,
  onOpenSkills,
}: StoryboardWorkspaceProps) {
  const [screenplay, setScreenplay] = useState<Screenplay | null>(null);
  const [storyboards, setStoryboards] = useState<Storyboard[]>([]);
  const [selectedEpisode, setSelectedEpisode] = useState(1);
  const [targetModel, setTargetModel] = useState<StoryboardTargetModel>(defaultTargetModel);
  const [aspectRatio, setAspectRatio] = useState<StoryboardAspectRatio>("16:9");
  const [loading, setLoading] = useState(true);
  const [generating, setGenerating] = useState(false);
  const [historyBusy, setHistoryBusy] = useState(false);
  const [uncertain,setUncertain]=useState(false);
  const [setup,setSetup]=useState<BoardSetup>();
  const [batch,setBatch]=useState<BatchEpisode[]>([]);
  const reserved=batch.map(e=>e.number);
  const episodes=useMemo(()=>screenplay?boardEpisodes(screenplay,storyboards,batch):[],[screenplay,storyboards,batch]);
  const reopen=useRef<((board:Storyboard,index:number)=>void)|null>(null);
  const candidate=useRef<((n:number)=>void) | null>(null);
  const browser=useRef<HTMLElement>(null);
  const director=useRef<HTMLElement>(null);
  const [review, setReview] = useState(false);
  const [editNotice, setEditNotice] = useState("");
  const viewer = useRef<HTMLElement>(null);
  const editor = useRef<HTMLElement>(null);
  const [viewLocal, setViewLocal] = useState(false);
  const [copied, setCopied] = useState("");
  const [editingGroup, setEditingGroup] = useState<StoryboardGroup | null>(null);
  const [savingEdit, setSavingEdit] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    if (!project) {
      setLoading(false);
      return;
    }
    setLoading(true);
    setError(null);
    Promise.all([getScreenplay(project.id), getStoryboards(project.id)])
      .then(([screenplayResult, storyboardResult]) => {
        if (!active) return;
        setScreenplay(screenplayResult);
        setStoryboards(storyboardResult);
        if (screenplayResult?.episodes.length) {
          const first=screenplayResult.episodes.find(ep=>ep.episodeNumber===initialEpisode)?.episodeNumber
            ?? screenplayResult.episodes[0].episodeNumber;
          setSelectedEpisode(first);
          // Browsing another episode must not change an operator's model or aspect ratio.
          const saved=storyboardResult.find(board=>board.episodeNumber===first);
          setTargetModel(saved?.targetModel || defaultTargetModel);
          setAspectRatio(saved?.aspectRatio ?? "16:9");
        }
      })
      .catch((loadError: unknown) => {
        if (!active) return;
        setError(loadError instanceof Error ? loadError.message : "分镜数据读取失败");
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [project?.id]);

  const selectedStoryboard = useMemo(
    () => storyboards.find((item) => item.episodeNumber === selectedEpisode) ?? null,
    [selectedEpisode, storyboards],
  );
  const selectedScreenplayEpisode = screenplay?.episodes.find(
    (episode) => episode.episodeNumber === selectedEpisode,
  );
  const storyboardIsCurrent = Boolean(
    selectedStoryboard && screenplay && selectedStoryboard.screenplayUpdatedAt === screenplay.updatedAt,
  );
  // As in the film workflow, untouched legacy drafts do not count as finished
  // episodes. Preserve the existing hand-edited workflow and its saved versions.
  const missingStoryboards=episodes.filter(e=>e.status!=="已保存"&&!(e.status==="旧草稿"&&e.edited)).length;

  const localDraft = selectedStoryboard?.model.startsWith("local-screenplay-compiler");
  const reviewing = review && !localDraft && storyboardIsCurrent;
  const progress=batch.find(e=>e.number===selectedEpisode);
  const awaitingCandidate=!!progress;
  useEffect(()=>{
    if(!onBoardNext)return;
    const board=storyboardIsCurrent&&!localDraft?selectedStoryboard:null;
    onBoardNext({
      pending:reserved.length>0||uncertain,uncertain,
      missing:missingStoryboards,setup,
      busy:loading || generating || historyBusy || !!editingGroup,
      saved:board&&!uncertain?{projectId:board.projectId,episodeNumber:board.episodeNumber,contentVersion:board.contentVersion}:undefined,
    });
  },[onBoardNext,setup,uncertain,storyboardIsCurrent,localDraft,selectedStoryboard,reserved.length,missingStoryboards,
     loading,generating,historyBusy,!!editingGroup]);
  const editDisabled = !!editingGroup || uncertain || generating || historyBusy || awaitingCandidate || !storyboardIsCurrent;
  useEffect(()=>{setViewLocal(false); setEditNotice("")},[selectedEpisode,localDraft]);
  useEffect(()=>{setCopied("")},[selectedEpisode,selectedStoryboard?.updatedAt]);
  useEffect(()=>{
    if(editingGroup && reviewing) editor.current?.scrollIntoView({block:"start"});
  },[editingGroup?.index,reviewing]);
  useEffect(()=>{
    if(error)editor.current?.querySelector('[role=alert]')?.scrollIntoView({block:"center"});
  },[error]);
  function finishEditing(){
    setEditingGroup(null);
    setError(null);
    if(reviewing)requestAnimationFrame(()=>{
      viewer.current?.scrollIntoView({block:"nearest"});
      viewer.current?.querySelector<HTMLButtonElement>(".bdv-takes")?.focus({preventScroll:true});
    });
  }
  function cancelEditing(){
    const original=selectedStoryboard?.groups.find(g=>g.index===editingGroup?.index);
    if(JSON.stringify(original)!==JSON.stringify(editingGroup)&&!confirm("放弃本组尚未保存的修改？"))return;
    finishEditing();
  }
  async function copyPrompt(text:string, label:string) {
    try { await navigator.clipboard.writeText(text);setCopied(label) }
    catch {setError("剪贴板不可用，请选中提示词手动复制。")}
  }

  useEffect(() => {
    setTargetModel((current) => current || defaultTargetModel);
  }, [defaultTargetModel]);

  function startEditing(group: StoryboardGroup) {
    setEditNotice("");
    setEditingGroup(structuredClone(group));
    setError(null);
  }

  function updateEditingGroup<K extends keyof StoryboardGroup>(
    field: K,
    value: StoryboardGroup[K],
  ) {
    setEditingGroup((current) => current ? { ...current, [field]: value } : current);
  }

  function updateEditingSegment(
    segmentIndex: number,
    field: StoryboardSegmentTextField,
    value: string,
  ) {
    setEditingGroup((current) => {
      if (!current) return current;
      return {
        ...current,
        segments: current.segments.map((segment, index) => (
          index === segmentIndex ? { ...segment, [field]: value } : segment
        )),
      };
    });
  }

  async function handleSaveGroup() {
    if (!project || !selectedStoryboard || !editingGroup || savingEdit) return;
    setSavingEdit(true);
    setError(null);
    try {
      const nextStoryboard = {
        ...selectedStoryboard,
        groups: selectedStoryboard.groups.map((group) => (
          group.index === editingGroup.index ? editingGroup : group
        )),
      };
      const saved = await saveStoryboard(project.id, selectedEpisode, nextStoryboard);
      setStoryboards((current) => current.map((storyboard) => (
        storyboard.episodeNumber === saved.episodeNumber ? saved : storyboard
      )));
      setEditNotice(saved.contentVersion===selectedStoryboard.contentVersion?"本组内容未变，已保留原版。":
        "第 "+editingGroup.index+" 组已保存。可在分镜历史中恢复编辑前的整集。");
      finishEditing();
    } catch (saveError) {
      setError(saveError instanceof Error ? saveError.message : "分镜保存失败");
    } finally {
      setSavingEdit(false);
    }
  }

  if (!project) {
    return (
      <main className="source-empty">
        <Clapperboard size={30} />
        <h1>还没有可制作分镜的项目</h1>
        <p>请先在「我的项目」中选择项目。</p>
        <button className="button secondary" type="button" onClick={onBack}>返回首页</button>
      </main>
    );
  }

  return (
    <main className="storyboard-page" data-edit-label={editingGroup && selectedEpisode ? "第 "+selectedEpisode+" 集第 "+editingGroup.index+" 组":undefined} data-director-edit={!!editingGroup} data-director-busy={savingEdit || generating || historyBusy} data-director-view={storyboards
      .filter(board=>board.screenplayUpdatedAt===screenplay?.updatedAt && screenplay.episodes.some(e=>e.episodeNumber===board.episodeNumber))
      .sort((a,b)=>a.episodeNumber-b.episodeNumber).map(board=>board.episodeNumber+":"+board.updatedAt).join(",")} data-director-pending={!!editingGroup || loading || savingEdit || historyBusy || generating}>
      <header className="storyboard-page-heading">
        <div>
          <button className="source-back" type="button" onClick={onBack}>
            <ArrowLeft size={16} /> 返回首页
          </button>
          <h1>分镜工作台</h1>
          <p>{project.name} · {projectCode(project)}{screenplay && " · 共 "+screenplay.episodes.length+" 集"}</p>
        </div>
        <div className="storyboard-heading-status">
          <ShieldCheck size={17} />
          {screenplay?.status === "approved" ? "剧本已确认" : "等待剧本确认"}
        </div>
      </header>

      {error && !editingGroup ? <div className="source-alert">{error}</div> : null}

      {loading ? (
        <section className="storyboard-loading"><LoaderCircle className="spinning" size={24} /> 正在读取分镜工程…</section>
      ) : screenplay?.status !== "approved" ? (
        <section className="storyboard-gate">
          <ShieldCheck size={28} />
          <div>
            <h2>分镜入口已锁定</h2>
            <p>整批采用剧本后即可制作分镜，无需逐集确认；AI复核和压缩是可选项。</p>
          </div>
          <button className="button primary" type="button" onClick={onOpenScreenplay}>返回确认剧本</button>
        </section>
      ) : (
        <>
          <DirectorBoards onSetup={setSetup} directorNote={directorNote} reopen={reopen} onUncertain={setUncertain} episodes={episodes} batchChanged={setBatch} selectEpisode={setSelectedEpisode}
            director={director} candidate={candidate} showEpisodes={()=>{
              browser.current?.querySelector("input")?.focus({preventScroll:true});
              browser.current?.scrollIntoView({block:"start"});
            }} openSkills={onOpenSkills} key={project.id} projectId={project.id} script={screenplay} boards={storyboards}
            model={targetModel} ratio={aspectRatio} episode={selectedEpisode} disabled={!!editingGroup||historyBusy}
            setModel={setTargetModel} setRatio={setAspectRatio}
            busy={setGenerating} changed={next=>{
              setStoryboards(next);
              setEditNotice("");
              const adopted=next.find(b=>b.updatedAt!==storyboards.find(old=>old.episodeNumber===b.episodeNumber)?.updatedAt);
              if(adopted)setSelectedEpisode(adopted.episodeNumber);
            }}/>
          <div className="bd-results">
            <strong>分集查看</strong>
            {onOpenFilm && <button type="button" className="button secondary compact"
              disabled={!!editingGroup||generating||historyBusy}
              onClick={onOpenFilm}>返回一键成片</button>}
            <StoryboardHistory selectedEpisode={selectedEpisode} boards={storyboards} reserved={reserved} projectId={project.id} screenplayUpdatedAt={screenplay.updatedAt}
              storyboardUpdatedAt={storyboards.map(b=>b.updatedAt).sort().at(-1)??""}
              disabled={uncertain||generating||!!editingGroup} busy={setHistoryBusy} changed={(next,n)=>{setStoryboards(next);setEditNotice("");if(n)setSelectedEpisode(n)}}/>
          </div>
          <section className="storyboard-controls" ref={browser}>
            <EpisodeNavigator key={project.id} episodes={episodes} selected={selectedEpisode}
              disabled={!!editingGroup||generating||historyBusy} select={setSelectedEpisode}
              showCandidate={n=>candidate.current?.(n)}
              showDirector={()=>{
                director.current?.querySelector("button")?.focus({preventScroll:true});
                director.current?.scrollIntoView({block:"start"});
              }}/>
          </section>
          {uncertain&&<p role="alert" className="bd-saved-note">进度待核实。下方仅供查看，请先在上方重新读取进度。</p>}
          {selectedStoryboard && localDraft && !viewLocal ? (
            <div className="bd-legacy">
              <span>第 {selectedEpisode} 集保留了旧版草稿，尚未采用 Skill 提示词。</span>
              <button className="button secondary compact" disabled={generating||historyBusy} onClick={()=>setViewLocal(true)}>查看旧草稿</button>
            </div>
          ) : selectedStoryboard ? (
            <>
              <div className="bd-row bd-tools">
                <strong>第 {selectedEpisode} 集 · {selectedStoryboard.groups.length} 组提示词</strong>
                {!localDraft && storyboardIsCurrent && <>
                  <button className="button secondary compact" aria-pressed={reviewing} disabled={!!editingGroup}
                    onClick={()=>setReview(!reviewing)}>{reviewing?"展开全部镜头":"逐组审片"}</button>
                  <button className="button secondary compact" disabled={!!editingGroup}
                    onClick={()=>exportEpisode(selectedStoryboard,boardLabel(selectedStoryboard))}>导出本集 TXT</button>
                </>}
                <button className="button secondary compact" disabled={!!editingGroup} onClick={()=>void copyPrompt(selectedStoryboard.groups.map(g=>"第 "+g.index+" 组 · "+g.durationSeconds+" 秒\n"+g.videoPrompt).join("\n\n"),"all")}>{copied==="all"?"已复制整集":"复制整集提示词"}</button>
                {!uncertain&&!setup&&!missingStoryboards&&!localDraft&&!reserved.length&&<button className="button secondary compact" disabled={!!editingGroup||generating||historyBusy} onClick={onOpenAssets}>继续制作资产</button>}
              </div>
              {!uncertain && !localDraft && storyboardIsCurrent && <section className="ep-path" aria-label="本集制作">
                <div><strong>第 {selectedEpisode} 集 · 单集制作</strong>
                  <p>{awaitingCandidate?"本集还有候选版。下方使用上次保存的分镜。":"使用已保存的分镜。可单独核对资产和试片，其他集可稍后续做。"}</p></div>
                <button className="button secondary compact" disabled={!!editingGroup||generating||historyBusy}
                  onClick={()=>openEpisode("assets",selectedStoryboard)}>核对本集资产</button>
                <button className="button primary compact" disabled={!!editingGroup||generating||historyBusy}
                  onClick={()=>openEpisode("video",selectedStoryboard)}>本集视频预检</button>
              </section>}
              <section className="storyboard-summary">
                <div><Clock3 size={17} /><span>总时长</span><strong>{selectedStoryboard.totalSeconds} 秒</strong></div>
                <div><Clapperboard size={17} /><span>镜头组</span><strong>{selectedStoryboard.groups.length} 组</strong></div>
                <div><CheckCircle2 size={17} /><span>分镜状态</span><strong>{!storyboardIsCurrent ? "剧本已更新" : boardLabel(selectedStoryboard)}</strong></div>
                <p>{selectedStoryboard.styleBible}</p>
              </section>

              {editNotice&&<p className="bd-saved-note" role="status">{editNotice}</p>}
              {awaitingCandidate&&<p className="bd-saved-note">本集有未处理的候选版。为保留续做进度，暂时只能查看和复制已保存分镜。</p>}
              {reviewing&&<section ref={viewer} aria-label="已保存分镜审片" className="bdv-panel bdv-saved" hidden={!!editingGroup}>
                <div className="bdv-tools"><h3>第 {selectedEpisode} 集 · 逐组审片</h3>
                  <span>{boardLabel(selectedStoryboard)} · {selectedStoryboard.groups.length} 组</span></div>
                <EpisodeViewer key={selectedEpisode} board={selectedStoryboard} episode={selectedScreenplayEpisode} edit={startEditing}
                  reopen={!reserved.length&&selectedStoryboard.directorSkill&&selectedStoryboard.segmentationVersion==="semantic-v2"
                    &&selectedStoryboard.fps===24?index=>reopen.current?.(selectedStoryboard,index):undefined}
                  skill={boardLabel(selectedStoryboard)} disabled={editDisabled}/>
              </section>}
              {(!reviewing||editingGroup)&&<section className="storyboard-group-list">
                {selectedStoryboard.groups.filter(g=>!reviewing||editingGroup?.index===g.index).map((group) => (
                  <article
                    ref={editingGroup?.index===group.index?editor:undefined}
                    inert={savingEdit}
                    className={editingGroup?.index === group.index ? "storyboard-group editing" : "storyboard-group"}
                    key={group.index}
                  >
                    <header>
                      <div className="storyboard-group-number">{String(group.index).padStart(2, "0")}</div>
                      <div>
                        <span>{timeLabel(group.startSeconds)}—{timeLabel(group.endSeconds)} · {group.durationSeconds} 秒 · 第 {group.sceneIndex} 场{group.takeSkill&&" · 本组导演 "+group.takeSkill.name}</span>
                        {editingGroup?.index === group.index ? (
                          <label className="storyboard-edit-field storyboard-edit-purpose">
                            <span>镜头组目标</span>
                            <textarea
                              value={editingGroup.purpose}
                              onChange={(event) => updateEditingGroup("purpose", event.target.value)}
                            />
                          </label>
                        ) : <h2>{group.purpose}</h2>}
                        <p>{group.metadata}</p>
                      </div>
                      <div className="storyboard-group-actions">
                        <em>{group.hookType}</em>
                        {editingGroup?.index === group.index ? (
                          <>
                            <button
                              className="storyboard-icon-action save"
                              type="button"
                              disabled={savingEdit}
                              onClick={handleSaveGroup}
                              aria-label={`保存第 ${group.index} 组`}
                            >
                              {savingEdit ? <LoaderCircle className="spinning" size={15} /> : <Save size={15} />}
                            </button>
                            <button
                              className="storyboard-icon-action"
                              type="button"
                              disabled={savingEdit}
                              onClick={cancelEditing}
                              aria-label={`取消编辑第 ${group.index} 组`}
                            >
                              <X size={15} />
                            </button>
                          </>
                        ) : (
                          <button
                            className="storyboard-icon-action"
                            type="button"
                            disabled={editDisabled}
                            onClick={() => startEditing(group)}
                            aria-label={`编辑第 ${group.index} 组`}
                          >
                            <Pencil size={15} />
                          </button>
                        )}
                      </div>
                    </header>

                    {editingGroup?.index===group.index&&<div className="bd-edit-banner">
                      <span>第 {selectedEpisode} 集 · 第 {group.index} 组　保存时自动备份本集，其他集不变。</span>
                      {error&&<p role="alert">{error}</p>}
                    </div>}
                    <div className="storyboard-lock-grid">
                      <section>
                        <b>空间锁定</b>
                        {editingGroup?.index === group.index ? (
                          <textarea
                            value={editingGroup.spatialRelations}
                            onChange={(event) => updateEditingGroup("spatialRelations", event.target.value)}
                            aria-label="空间锁定"
                          />
                        ) : <p>{group.spatialRelations}</p>}
                      </section>
                      <section>
                        <b>首帧顺接</b>
                        {editingGroup?.index === group.index ? (
                          <textarea
                            value={editingGroup.firstFrameLock}
                            onChange={(event) => updateEditingGroup("firstFrameLock", event.target.value)}
                            aria-label="首帧顺接"
                          />
                        ) : <p>{group.firstFrameLock}</p>}
                      </section>
                      <section>
                        <b>情绪转折</b>
                        {editingGroup?.index === group.index ? (
                          <textarea
                            value={editingGroup.emotionalTurn}
                            onChange={(event) => updateEditingGroup("emotionalTurn", event.target.value)}
                            aria-label="情绪转折"
                          />
                        ) : <p>{group.emotionalTurn}</p>}
                      </section>
                    </div>

                    <div className="storyboard-segments">
                      {group.segments.map((segment, index) => (
                        <div className="storyboard-segment" key={`${group.index}-${index}`}>
                          <time>{segment.startSeconds}s—{segment.endSeconds}s</time>
                          {editingGroup?.index === group.index ? (
                            <>
                              <div className="storyboard-segment-edit-main">
                                {([
                                  ["camera", "镜头"],
                                  ["action", "动作"],
                                  ["motionVisual", "运动视觉"],
                                ] as const).map(([field, label]) => (
                                  <label className="storyboard-edit-field" key={field}>
                                    <span>{label}</span>
                                    <textarea
                                      value={editingGroup.segments[index][field]}
                                      onChange={(event) => updateEditingSegment(index, field, event.target.value)}
                                    />
                                  </label>
                                ))}
                              </div>
                              <div className="storyboard-segment-edit-detail">
                                {([
                                  ["expression", "表演"],
                                  ["environment", "环境"],
                                  ["effects", "特效"],
                                  ["sound", "声音"],
                                ] as const).map(([field, label]) => (
                                  <label className="storyboard-edit-field" key={field}>
                                    <span>{label}</span>
                                    <textarea
                                      value={editingGroup.segments[index][field]}
                                      onChange={(event) => updateEditingSegment(index, field, event.target.value)}
                                    />
                                  </label>
                                ))}
                              </div>
                            </>
                          ) : (
                            <>
                              <div>
                                <strong>{segment.camera}</strong>
                                <p>{segment.action}</p>
                                <small>{segment.motionVisual}</small>
                              </div>
                              <dl>
                                <div><dt>表演</dt><dd>{segment.expression}</dd></div>
                                <div><dt>环境</dt><dd>{segment.environment}</dd></div>
                                <div><dt>声音</dt><dd>{segment.sound}</dd></div>
                              </dl>
                            </>
                          )}
                        </div>
                      ))}
                    </div>

                    <footer>
                      {editingGroup?.index === group.index ? (
                        <>
                          <label className="storyboard-edit-field">
                            <span>镜头语言</span>
                            <textarea
                              value={editingGroup.cameraLanguage}
                              onChange={(event) => updateEditingGroup("cameraLanguage", event.target.value)}
                            />
                          </label>
                          <label className="storyboard-edit-field">
                            <span>可复制视频提示词 · 使用分段视频 API 时按此正文制作，镜头语言等修改请同步写入</span>
                            <textarea
                              aria-label="本组视频提示词" className="storyboard-prompt-input"
                              value={editingGroup.videoPrompt}
                              onChange={(event) => updateEditingGroup("videoPrompt", event.target.value)}
                            />
                          </label>
                          <label className="storyboard-edit-field storyboard-negative">
                            <span>负面约束</span>
                            <textarea
                              value={editingGroup.negativePrompt}
                              onChange={(event) => updateEditingGroup("negativePrompt", event.target.value)}
                            />
                          </label>
                        </>
                      ) : (
                        <>
                          <div><b>镜头语言</b><p>{group.cameraLanguage}</p></div>
                          <div><button className="button secondary compact" onClick={()=>void copyPrompt(group.videoPrompt,String(group.index))}>{copied===String(group.index)?"已复制":"复制本组提示词"}</button><p style={{whiteSpace:"pre-wrap"}}>{group.videoPrompt}</p></div>
                          <div className="storyboard-negative"><b>负面约束</b><p>{group.negativePrompt}</p></div>
                        </>
                      )}
                    </footer>
                    {editingGroup?.index===group.index&&<div className="bd-save-bar">
                      <span>{savingEdit?"保存中…":"第 "+group.index+" 组 · 仅保存本组修改"}</span>
                      <button className="button secondary compact" disabled={savingEdit} onClick={cancelEditing}>取消修改</button>
                      <button className="button primary compact" disabled={savingEdit} onClick={handleSaveGroup}>保存本组</button>
                    </div>}
                  </article>
                ))}
              </section>}
            </>
          ) : (
            <section className="storyboard-empty-state">
              <Sparkles size={28} />
              <h2>{progress?"第 "+selectedEpisode+" 集尚未采用候选版":"第 "+selectedEpisode+" 集还没有分镜"}</h2>
              <p>{progress?(progress.saved===progress.total?"本集候选已齐，可先预览再单集采用。":
                "本集候选已保存 "+progress.saved+"/"+progress.total+" 组。请在上方按批次进度继续。"):
                reserved.length?"本集不在当前批次中，处理完候选版后可另选本集。":
                selectedScreenplayEpisode?.estimatedSeconds+" 秒剧本 · 在上方选用 Skill 即可生成提示词。"}</p>
            </section>
          )}
        </>
      )}
    </main>
  );
}
