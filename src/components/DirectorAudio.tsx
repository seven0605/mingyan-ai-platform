import { useEffect, useRef, useState } from "react";
import { Mic, Upload } from "lucide-react";
import { directory, type Change, type Review, type Track } from "./directorData";

type Props = { id:string; state:Review; busy:boolean; submit:(edit:Change)=>Promise<void> };

function Take({id,state,busy,submit,track}:{track:Track} & Props) {
  const [text,setText] = useState(track.text);
  const [rate,setRate] = useState(track.rate);
  const [voice,setVoice] = useState(track.voice);
  const [error,setError] = useState("");
  const [reading,setReading] = useState(false);
  const changed = text !== track.text || voice !== track.voice || rate !== track.rate;
  const disabled = busy || reading || !text.trim();
  const settings = {line:track.id, text, rate, voice};
  async function upload(file:File) {
    setError("");
    if(file.size > 8*1024*1024){setError("文件超过 8 MB，请缩短音频后再试。");return}
    setReading(true);
    try {
      const data = await new Promise<string>((resolve,reject)=>{
        const reader = new FileReader();
        reader.onload = ()=>resolve(String(reader.result).split(",")[1]);
        reader.onerror = reject;
        reader.readAsDataURL(file);
      });
      await submit({...settings,action:"upload",audio:data});
    } catch { setError("无法读取本地录音，请重试。") }
    finally { setReading(false) }
  }
  return <article className="dr-take" data-director-edit={changed} data-director-busy={reading} inert={reading} data-director-pending={changed || reading}>
    <header><strong>{track.speaker}</strong> 第 {track.episode} 集 · 第 {track.scene} 场
      <span>{{render:"本机配音", upload:"导入录音", skip:"视频原声", pending:"待处理"}[track.mode]}</span></header>
    <textarea maxLength={1200} disabled={busy} aria-label={track.speaker+"台词"} value={text}
      onChange={e=>setText(e.target.value)}/>
    {text!==track.original && <small>原稿 · {track.original}</small>}
    <div className="dr-actions">
      {state.localVoice && <>
        <select aria-label="音色" value={voice} disabled={busy} onChange={e=>setVoice(e.target.value)}>
          <option value="Tingting">普通话 · 婷婷</option><option value="Meijia">国语 · 美佳</option>
        </select>
        <label>语速 {rate} <input type="range" min="90" max="300" step="5" value={rate} disabled={busy} onChange={e=>setRate(+e.target.value)}/></label>
        <button className="button secondary" disabled={disabled} onClick={()=>submit({...settings,action:"render"})}>
          <Mic size={15}/>{track.key ? "重新配音" : "本机配音"}</button>
      </>}
      <label className="button secondary dr-file"><Upload size={15}/>导入录音
        <input type="file" accept=".wav,.mp3" disabled={disabled} onChange={e=>{
          const file=e.target.files?.[0];e.target.value="";if(file)void upload(file)
        }}/>
      </label>
      <button className="button secondary" disabled={disabled} onClick={()=>submit({...settings,action:"skip"})}>这句用原声</button>
      {changed && <button className="button secondary" disabled={disabled}
        onClick={()=>submit({...settings,action:"draft"})}>保存配音稿</button>}
      {track.canRestore && !changed && <button className="button secondary" disabled={busy}
        onClick={()=>submit({line:track.id,action:"restore"})}>恢复上一版录音</button>}
      {changed && <button className="button secondary" disabled={busy} onClick={()=>{setError("");setText(track.text);setRate(track.rate);setVoice(track.voice)}}>撤销修改</button>}
    </div>
    {changed && <small className="dr-audio-hint">保存配音稿后，这句会回到待处理。已有录音可恢复，确认前请选择配音或原声。</small>}
    {track.key && <audio controls preload="none" src={directory(id)+"/audio/"+track.key}/>}
    {error && <p role="alert">{error}</p>}
  </article>
}

const PAGE_SIZE=8;

export function TrackList({id,tracks,editor}:{id:string; tracks:Track[]; editor?:Props}) {
  const root=useRef<HTMLDivElement>(null);
  const [episode,setEpisode]=useState("");
  const [speaker,setSpeaker]=useState("");
  const [status,setStatus]=useState("");
  const [search,setSearch]=useState("");
  const [page,setPage]=useState(0);
  const [warning,setWarning]=useState("");
  useEffect(()=>{ setWarning("") },[editor?.state.revision]);
  const episodes=Array.from(new Set(tracks.map(t=>t.episode)));
  const speakers=Array.from(new Set(tracks.map(t=>t.speaker)));
  const query=search.trim().toLowerCase();
  const visible=tracks.filter(t=>
    (!episode || t.episode===Number(episode)) && (!speaker || speaker===t.speaker)
    && (!status || (status==="recorded" ? !!t.key : t.mode===status))
    && (!query || [t.speaker,t.text,t.original].some(s=>s.toLowerCase().includes(query))));
  const pages=Math.max(1,Math.ceil(visible.length/PAGE_SIZE));
  const current=Math.min(page,pages-1);
  const shown=visible.slice(current*PAGE_SIZE,(current+1)*PAGE_SIZE);
  function change(apply:()=>void, next=0) {
    if(root.current?.querySelector('.dr-take[data-director-pending="true"]')){
      setWarning("请先保存配音稿、完成配音或撤销当前页修改，再切换筛选。");
      return;
    }
    setWarning("");setPage(next);apply();
  }
  function reset() {
    change(()=>{setEpisode("");setSpeaker("");setStatus("");setSearch("")});
  }
  const expandable=tracks.length>PAGE_SIZE || episodes.length>1 || speakers.length>1;
  return <div className="dr-track-list" ref={root} onClick={event=>{if((event.target as HTMLElement).closest(".dr-take"))setWarning("")}}>
    {expandable && <div className="dr-filter" role="group" aria-label="筛选配音">
      <label>集数<select value={episode} aria-label="配音集数" onChange={e=>change(()=>setEpisode(e.target.value))}>
        <option value="">全部集数</option>
        {episodes.map(n=><option key={n} value={n}>第 {n} 集</option>)}
      </select></label>
      <label>发声人<select value={speaker} aria-label="发声人" onChange={e=>change(()=>setSpeaker(e.target.value))}>
        <option value="">全部发声人</option>
        {speakers.map(n=><option key={n} value={n}>{n}</option>)}
      </select></label>
      {editor && <label>状态<select aria-label="配音状态" value={status} onChange={e=>change(()=>setStatus(e.target.value))}>
        <option value="">全部状态</option><option value="pending">待处理</option>
        <option value="recorded">已有录音</option><option value="skip">视频原声</option>
      </select></label>}
      <label className="dr-search">查找台词<input type="search" value={search} placeholder="发声人、原稿或配音稿"
        onChange={e=>change(()=>setSearch(e.target.value))}/></label>
      <button type="button" className="button secondary" disabled={!episode&&!speaker&&!status&&!search} onClick={reset}>清除筛选</button>
    </div>}
    {expandable && <div className="dr-actions dr-pages">
      <span role="status">筛选结果 {visible.length} 句{editor ? " · 确认时会核对本批全部台词" : ""}</span>
      {pages>1 && <>
        <button className="button secondary" disabled={!current} onClick={()=>change(()=>{},current-1)}>上一页</button>
        <span>{current+1} / {pages}</span>
        <button className="button secondary" disabled={current+1>=pages} onClick={()=>change(()=>{},current+1)}>下一页</button>
      </>}
    </div>}
    {warning && <p role="alert">{warning}</p>}
    {!shown.length && <p>没有符合条件的台词，可以清除筛选后继续。</p>}
    {shown.map(track=>editor
      ? <Take key={[track.id,track.mode,track.key,track.text,track.rate,track.voice].join("/")} {...editor} track={track}/>
      : <div className="dr-listen" key={track.id}>
        <div><strong>第 {track.episode} 集 · 第 {track.scene} 场 · {track.speaker}</strong><p>{track.text}</p></div>
        <audio controls aria-label={track.speaker+"录音"} preload="none" src={directory(id)+"/audio/"+track.key}/>
      </div>)}
  </div>
}

export function DirectorAudio(props:Props) {
  const {state,busy,submit}=props;
  const total=state.tracks.length;
  const pending=state.original?0:state.tracks.filter(t=>t.mode==="pending").length;
  return <main className="dr-audio">
    <div className="dr-actions">
      <h2>对白与旁白</h2><span>{total ? "共 "+total+" 句 · "+pending+" 句待处理" : "本批没有对白或旁白，可直接确认。"}</span>
      {total>0 && <button className="button secondary" disabled={busy} onClick={()=>submit({action:state.original?"custom":"original"})}>
        {state.original?"恢复逐句配音":"全部使用视频原声"}</button>}
    </div>
    {state.original ? <p>已选择视频原声。之前的本地配音会保留。</p> : total>0 && <>
      <p>修改仅用于本地配音稿，不覆盖剧本。录音支持 MP3、WAV，单句最多 8 MB、90 秒。</p>
      <TrackList id={props.id} tracks={state.tracks} editor={props}/>
    </>}
  </main>
}
