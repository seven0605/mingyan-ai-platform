import type {ScreenplayBeat,ScreenplayEpisode,ScreenplayScene,StoryboardGroup,StoryboardSegment} from "../types";

export type BeatSource={
  number:number; beat:ScreenplayBeat; start:number; end:number;
  groups:number[]; pending:boolean;
};
type Shot={number:number;segment:StoryboardSegment;start:number;end:number};
type Match={source:BeatSource;start:number;end:number;shots:Shot[]};
export type GroupSource={scene:ScreenplayScene; matches:Match[]};
type Comparison={reason?:string;groups:Map<number,GroupSource>};
const ms=(n:number)=>Math.round(n*1000);
const validDuration=(n:number)=>Number.isSafeInteger(n)&&n>0;

// Compare only recorded ranges. Keep the entire approved beat when it spans
// multiple groups, without guessing which words belong to each shot.
export function compareScript(number:number,episode:ScreenplayEpisode|undefined,groups:StoryboardGroup[],expected=groups.length):Comparison{
  function unavailable(reason:string):Comparison{return {reason,groups:new Map()}}
  if(!episode||episode.episodeNumber!==number)
    return unavailable("未关联同版的已确认剧本，无法对照。");
  const invalidScript=()=>unavailable("剧本场次或原文时长不一致，暂时无法按时间对照。");
  const invalidBoard=()=>unavailable("分镜时码与剧本不一致，请先核对整集时间轴。");
  if(!validDuration(episode.estimatedSeconds)||!Array.isArray(episode.scenes))return invalidScript();
  if(!groups.length||groups.length>expected)return invalidBoard();
  const scenes=new Map<number,{scene:ScreenplayScene;start:number;end:number;beats:BeatSource[]}>();
  let cursor=0;
  for(const scene of episode.scenes){
    if(scenes.has(scene.index)||!validDuration(scene.estimatedSeconds)||!Array.isArray(scene.beats))return invalidScript();
    const start=cursor,beats:BeatSource[]=[];
    for(const beat of scene.beats){
      if(!validDuration(beat.estimatedSeconds))return invalidScript();
      const end=cursor+beat.estimatedSeconds;
      beats.push({number:beats.length+1,beat,start:cursor,end,groups:[],pending:end>groups.at(-1)!.endSeconds});
      cursor=end;
    }
    if(cursor-start!==scene.estimatedSeconds)return invalidScript();
    scenes.set(scene.index,{scene,start,end:cursor,beats});
  }
  if(cursor!==episode.estimatedSeconds)return invalidScript();
  const result=new Map<number,GroupSource>();
  cursor=0;
  for(const g of groups){
    const scene=scenes.get(g.sceneIndex);
    if(!scene||g.index!==result.size+1||g.startSeconds!==cursor||g.startSeconds<scene.start||
      !validDuration(g.durationSeconds)||g.durationSeconds>15||g.endSeconds!==cursor+g.durationSeconds||
      g.endSeconds>scene.end||!g.segments.length)return invalidBoard();
    const shots:Shot[]=[];
    // Match the server's 10 ms tolerance for rounded segment boundaries.
    // Do not stretch or displace any shot to fit a beat.
    let at=0;
    for(const seg of g.segments){
      const start=ms(seg.startSeconds),end=ms(seg.endSeconds);
      if(!Number.isFinite(seg.startSeconds)||!Number.isFinite(seg.endSeconds)||Math.abs(start-at)>10||end<=start)return invalidBoard();
      shots.push({number:shots.length+1,start:cursor+start/1000,end:cursor+end/1000,segment:seg});
      at=end;
    }
    if(Math.abs(at-ms(g.durationSeconds))>10)return invalidBoard();
    const matches:Match[]=[];
    for(const source of scene.beats){
      const start=Math.max(cursor,source.start),end=Math.min(g.endSeconds,source.end);
      if(start>=end)continue;
      source.groups.push(g.index);
      matches.push({source,start,end,shots:shots.filter(s=>s.start<end&&s.end>start)});
    }
    if(!matches.length||matches.some(m=>!m.shots.length))return invalidBoard();
    result.set(g.index,{scene:scene.scene,matches});
    cursor=g.endSeconds;
  }
  if((groups.length===expected)!==(cursor===episode.estimatedSeconds))return invalidBoard();
  return {groups:result};
}

export function sourceLabel(source:BeatSource){
  const beat=source.beat;
  return beat.kind==="action"?"动作":(beat.kind==="dialogue"?"对白":"画外音")+" · "+(beat.speaker||"旁白");
}

export function findSource(group:GroupSource,keyword:string){
  const {scene,matches}=group;
  const has=(s:string)=>s.toLowerCase().includes(keyword);
  const hit=matches.find(({source})=>has(source.beat.text)||has(sourceLabel(source)));
  if(hit)return hit.source;
  if([scene.heading,...scene.characters,...scene.props].some(has))return matches[0].source;
}
