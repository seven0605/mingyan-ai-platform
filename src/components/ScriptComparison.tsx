import {useState} from "react";
import {timecode} from "../lib/episodeAudit";
import {sourceLabel,type GroupSource} from "../lib/scriptComparison";
import type {StoryboardGroup} from "../types";
import "./scriptComparison.css";

type Props={
  source:GroupSource; group:StoryboardGroup; edited:boolean; beat?:number; keyword:string;
  jump:(group:number,beat:number)=>void;
};
function span(start:number,end:number){
  return timecode(start)+"–"+timecode(end);
}
function highlight(text:string,keyword:string){
  if(!keyword)return text;
  const pos=text.toLowerCase().indexOf(keyword);
  return pos<0?text:<>{text.slice(0,pos)}<mark>{text.slice(pos,pos+keyword.length)}</mark>{text.slice(pos+keyword.length)}</>;
}

export function ScriptComparison({source,group,edited,beat,keyword,jump}:Props){
  const {scene,matches}=source;
  const selected=matches.find(m=>m.source.number===beat)??matches[0];
  const {source:line,shots}=selected;
  const [prompt,showPrompt]=useState(edited);
  const split=line.groups.length>1||line.pending;
  const characters=scene.characters.join("、")||"未列出";
  const props=scene.props.join("、")||"未列出";
  return <section className="sc-compare" aria-label="剧本与画面对照">
    <div className="sc-heading">
      <strong>第 {scene.index} 场 · {highlight(scene.heading,keyword)}</strong>
      <span>{matches.length} 段剧本 · {group.segments.length} 镜</span>
    </div>
    {matches.length>1&&<div className="sc-steps" role="group" aria-label="选择剧本段落">
      {matches.map(({source:s,start})=><button key={s.number} type="button" aria-pressed={line===s}
        onClick={()=>jump(group.index,s.number)}>
        {timecode(start)} · {highlight(sourceLabel(s),keyword)}
        {keyword&&s.beat.text.toLowerCase().includes(keyword)&&<span className="sc-found" aria-hidden="true"/>}
      </button>)}
    </div>}
    <div className="sc-pair">
      <div className="sc-original">
        <div className="sc-cap"><strong>已确认剧本</strong><span>本场第 {line.number} 段</span></div>
        <div className="sc-meta">{highlight(sourceLabel(line),keyword)} · {span(line.start,line.end)}</div>
        <div className="sc-text">{highlight(line.beat.text,keyword)}</div>
        {split&&<div className="sc-span">
          <div>上方为跨组原文 · 本组覆盖 {span(selected.start,selected.end)}</div>
          <div className="sc-steps" role="group" aria-label="同段剧本对应组">
            {line.groups.map(n=><button type="button" key={n} aria-pressed={n===group.index}
              disabled={n===group.index} onClick={()=>jump(n,line.number)}>第 {n} 组</button>)}
            {line.pending&&<span>后续部分尚未生成</span>}
          </div>
        </div>}
        <div className="sc-foot">
          <div>本场人物　{highlight(characters,keyword)}</div>
          <div>本场道具　{highlight(props,keyword)}</div>
        </div>
      </div>
      <div className="sc-render">
        <div className="sc-cap"><strong>{prompt?"本组提示词":"同一时段的镜头"}</strong>
          <button type="button" onClick={()=>showPrompt(!prompt)}>{prompt?"查看对应镜头":"查看本组提示词"}</button>
        </div>
        {edited&&<div className="sc-note">提示词有手改，逐镜记录可能与提示词不同。</div>}
        {prompt?<div className="sc-text">{group.videoPrompt}</div>:shots.map(({number,start,end,segment})=>
          <div key={number} className="sc-shot">
            <div className="sc-meta">镜头 {number} · {span(start,end)}</div>
            <div className="sc-text">{segment.action}</div>
            <div className="sc-detail">表演　{segment.expression}</div>
            <div className="sc-detail">运镜　{segment.camera} · {segment.motionVisual}</div>
          </div>)}
        <div className="sc-foot">本组出镜主体　{group.subjects.join("、")||"未列出"}</div>
      </div>
    </div>
    <div className="sc-detail">按本集时间码对照。场内人物和道具供参考，是否需要入镜请结合剧情判断。</div>
  </section>;
}
