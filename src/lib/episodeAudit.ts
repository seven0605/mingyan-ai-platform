import type { ScreenplayEpisode, StoryboardGroup } from "../types";

export type ReviewTab = "视频提示词" | "镜头与声音" | "前后衔接" | "剧本原声";
type Category = "时码" | "原声" | "接戏" | "提示词" | "版本";
type Level = "异常" | "提醒" | "标记";
export type Finding = {group:number; category:Category; level:Level; text:string; tab:ReviewTab};
export type Line = {start:number; end:number; speaker:string; text:string; kind:"dialogue"|"voiceover"};
export type Voice = Line & {
  status:"一致"|"跨组待核"|"待核对"|"说话人或原声类型不同"|"文字不同";
  actual?:Line;
};
type Clip = {
  group:StoryboardGroup; scene?:string; voices:Voice[]; extras:Line[]; outOfOrder?:boolean; findings:Finding[];
};
export type Audit = {
  clips:Clip[]; findings:Finding[]; shots:number; expected:number;
  end:number; duration?:number; partial:boolean;
};
type Input = {
  groups:StoryboardGroup[]; episode?:ScreenplayEpisode; expected?:number;
  edited?:number[]; versions?:Record<number,number>; failures?:number[];
};
const differs=(a:number,b:number)=>Math.abs(a-b)>.0100001;
const short=(v:number)=>Number(v.toFixed(3));
const tabs:Record<Category,ReviewTab>={
  "时码":"镜头与声音","原声":"剧本原声","接戏":"前后衔接","提示词":"视频提示词","版本":"视频提示词",
};

export function timecode(seconds:number):string{
  if(!Number.isFinite(seconds))return "—";
  if(seconds<0)return "−"+timecode(-seconds);
  const ms=Math.round(seconds*1000);
  const fraction=String(ms%1000).padStart(3,"0").replace(/0+$/,"");
  return String(Math.floor(ms/60000)).padStart(2,"0")+":"+String(Math.floor(ms/1000)%60).padStart(2,"0")
    +(fraction?"."+fraction:"");
}

function add(clip:Clip,category:Category,level:Level,text:string){
  clip.findings.push({group:clip.group.index,category,level,text,tab:tabs[category]});
}

function checkTimes(clip:Clip,lastEnd:number){
  const g=clip.group;
  const flag=(text:string)=>add(clip,"时码","异常",text);
  function checkJoin(start:number,end:number,label:string){
    if(differs(start,end))flag(label+(start>end?"空缺 ":"重叠 ")+short(Math.abs(start-end))+" 秒");
  }
  checkJoin(g.startSeconds,lastEnd,"组首");
  if(g.durationSeconds<=0||g.durationSeconds>15||differs(g.endSeconds-g.startSeconds,g.durationSeconds))
    flag("组时长不在 0 至 15 秒内，或与起止时间不符");
  let cursor=0;
  for(const [i,shot] of g.segments.entries()){
    checkJoin(shot.startSeconds,cursor,"第 "+(i+1)+" 镜前");
    if(shot.endSeconds<=shot.startSeconds)flag("第 "+(i+1)+" 镜结束时间未晚于起点");
    cursor=shot.endSeconds;
  }
  if(differs(cursor,g.durationSeconds))flag("镜头止于组内 "+short(cursor)+" 秒，组时长 "+g.durationSeconds+" 秒");
}

// Only inspect existing prompt text. A source beat may cross several groups.
// Match the complete, ordered set of timed lines, including repeated utterances.
function recorded(g:StoryboardGroup):(Line & {used:boolean})[]{
  const header="【原声时间轴】";
  const from=g.videoPrompt.indexOf(header);
  const body=from<0?"":g.videoPrompt.slice(from+header.length);
  const lines=Array.from(body.matchAll(/^(\d+(?:\.\d+)?)\s*[–—-]\s*(\d+(?:\.\d+)?)秒\s*·\s*(对白|画外音，不驱动口型)\s*·\s*([^：\n]+)：/gm));
  return lines.map((m,i)=>({
    start:g.startSeconds+Number(m[1]), end:g.startSeconds+Number(m[2]),
    speaker:m[4],kind:m[3]==="对白"?"dialogue":"voiceover",
    text:body.slice(m.index!+m[0].length,lines[i+1]?.index).trim(),used:false,
  }));
}

function checkVoices(clips:Clip[],episode:ScreenplayEpisode,end:number,partial:boolean){
  const entries=new Map(clips.map(c=>[c,recorded(c.group)]));
  let cursor=0;
  for(const scene of episode.scenes){
    for(const beat of scene.beats){
      const start=cursor;
      cursor+=beat.estimatedSeconds;
      if(beat.kind==="action"||start>=end)continue;
      const speaker=beat.speaker||"旁白";
      const active=clips.filter(({group:g})=>g.startSeconds<cursor&&g.endSeconds>start);
      const parts=active.map(clip=>{
        const g=clip.group;
        const rows=entries.get(clip)!;
        const row=rows.find(r=>!r.used&&!differs(r.start,Math.max(start,g.startSeconds))
          &&!differs(r.end,Math.min(cursor,g.endSeconds)));
        if(row)row.used=true;
        return row;
      });
      const line=parts.map(r=>r?.text??"").join("");
      let status:Voice["status"]="一致";
      if(cursor>end&&partial)status="跨组待核";
      else if(parts.some(p=>!p))status="待核对";
      else if(parts.some(p=>p?.speaker!==speaker||p.kind!==beat.kind))status="说话人或原声类型不同";
      else if(line!==beat.text.trim())status="文字不同";
      for(const [i,clip] of active.entries()){
        clip.voices.push({start,end:cursor,speaker,text:beat.text,kind:beat.kind,status,actual:parts[i]});
        if(status!=="一致"&&status!=="跨组待核"){
          const reason=status==="待核对"?"没有匹配的原声时间码":status;
          add(clip,"原声","提醒",timecode(start)+" "+speaker+" · "+reason);
        }
      }
    }
  }
  entries.forEach((rows,clip)=>{
    clip.extras=rows.filter(row=>!row.used);
    if(clip.extras.length)add(clip,"原声","提醒","提示词中有 "+clip.extras.length+" 条额外或错位的原声");
    clip.outOfOrder=rows.some((r,i)=>i>0&&r.start<rows[i-1].start);
    if(clip.outOfOrder)add(clip,"原声","提醒","提示词中的原声顺序与时间码不符");
  });
}

export function auditEpisode({groups,episode,expected=groups.length,edited,versions,failures}:Input):Audit{
  const clips:Clip[]=groups.map(group=>({group,findings:[],voices:[],extras:[],
    scene:episode?.scenes.find(s=>s.index===group.sceneIndex)?.heading}));
  const partial=groups.length<expected;
  const seen=new Map<string,number>();
  let end=0,shots=0;
  let priorCast:string[]=[];
  for(const [i,clip] of clips.entries()){
    const g=clip.group;
    const prior=clips[i-1]?.group;
    checkTimes(clip,end);
    end=g.endSeconds;
    shots+=g.segments.length;
    if(g.index!==i+1)add(clip,"时码","异常","组号与剧集顺序不符");
    const text=g.videoPrompt.trim().replace(/\s+/g," ");
    const duplicate=seen.get(text);
    if(!text)add(clip,"提示词","异常","视频提示词为空");
    else if(duplicate)add(clip,"提示词","提醒","提示词与第 "+duplicate+" 组相同，请核对是否有意复用");
    else seen.set(text,g.index);
    if(/@(?:图片|视频|音频)\s*\d/.test(text))add(clip,"提示词","提醒","含素材编号，请核对视频参考图绑定");
    const scene=episode?.scenes.find(s=>s.index===g.sceneIndex);
    if(episode&&!scene)add(clip,"接戏","异常","场次在当前剧本中不存在");
    const cast=scene?.characters.filter(name=>name.trim()&&g.subjects.some(subject=>subject.includes(name)))??[];
    if(prior?.sceneIndex===g.sceneIndex&&priorCast.length&&cast.length&&!priorCast.some(n=>cast.includes(n))){
      add(clip,"接戏","提醒","同场出镜人物变化 · "+priorCast.join("、")+" → "+cast.join("、")+"，核对视线与站位");
    }
    priorCast=cast;
    if(edited?.includes(g.index))add(clip,"版本","标记","提示词有手动修改");
    if(versions?.[g.index])add(clip,"版本","标记","有 "+versions[g.index]+" 个拍法版本可对比");
    if(failures?.includes(g.index))add(clip,"版本","提醒","上一版拍法未通过，当前候选仍保留");
  }
  if(episode&&clips.length){
    let sceneStart=0;
    for(const scene of episode.scenes){
      const sceneEnd=sceneStart+scene.estimatedSeconds;
      for(const clip of clips){
        const g=clip.group;
        if(g.sceneIndex===scene.index&&(g.startSeconds<sceneStart-.01||g.endSeconds>sceneEnd+.01))
          add(clip,"时码","异常","分镜超出第 "+scene.index+" 场的剧本时段 "+timecode(sceneStart)+"–"+timecode(sceneEnd));
      }
      sceneStart=sceneEnd;
    }
    if(end>episode.estimatedSeconds+.01||(!partial&&differs(end,episode.estimatedSeconds)))
      add(clips.at(-1)!,"时码","异常","分镜止于 "+timecode(end)+"，剧本总长 "+timecode(episode.estimatedSeconds));
    checkVoices(clips,episode,end,partial);
  }
  return {clips,findings:clips.flatMap(c=>c.findings),shots,end,expected,partial,duration:episode?.estimatedSeconds};
}

export function auditText(report:Audit,n:number,candidate:boolean){
  const {clips,partial,expected,findings}=report;
  return ["第 "+n+" 集 · "+(candidate?"候选版":"已保存版")+" · 审片清单",
    (partial?"仅核对已有部分":"核对范围")+" · "+clips.length+"/"+expected+" 组 · "+report.shots+" 镜 · 止于 "+timecode(report.end),
    report.duration===undefined?"剧本版本不匹配或缺失，未核对原声。":"提醒需结合剧本与画面判断，标记仅供定位。",
    "",...(findings.length?findings.map(f=>{
      const g=clips.find(c=>c.group.index===f.group)!.group;
      return timecode(g.startSeconds)+"–"+timecode(g.endSeconds)+" · 第 "+f.group+" 组 · "+f.level+" · "+f.category+" · "+f.text;
    }):["当前范围内未发现规则可识别的异常或提醒。"])].join("\n");
}
