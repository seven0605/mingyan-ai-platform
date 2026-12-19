import type { Screenplay, Storyboard } from "../types";

export type BatchEpisode = {number:number; saved:number; total:number; preview:boolean};
export type EpisodeStatus = "已保存" | "待制作" | "旧草稿" | "剧本已更新";
export type BoardEpisode = {
  number:number;
  title:string;
  seconds:number;
  status:EpisodeStatus;
  edited:boolean;
  pending:boolean;
  board?:Storyboard;
  batch?:BatchEpisode;
};

export function titleOnly(n:number, title=""){
  return title.replace(new RegExp("^\\s*第\\s*0*"+n+"\\s*集\\s*[·：:、—-]?\\s*"),"").trim();
}

export function boardEpisodes(script:Screenplay, boards:Storyboard[], batch:BatchEpisode[]):BoardEpisode[]{
  const existing=new Map(boards.map(b=>[b.episodeNumber,b]));
  const progress=new Map(batch.map(b=>[b.number,b]));
  return script.episodes.map(({episodeNumber:number,estimatedSeconds:seconds,title})=>{
    const board=existing.get(number);
    const edited=!!board?.manuallyEdited;
    const status=!board?"待制作":board.screenplayUpdatedAt!==script.updatedAt?"剧本已更新":
      board.model.startsWith("local-screenplay-compiler")?"旧草稿":"已保存";
    return {number,title:titleOnly(number,title),seconds,status,board,edited,
      pending:!edited && status!=="已保存",batch:progress.get(number)};
  });
}

// Parse only complete number lists. Invalid ranges must not broaden a batch.
export function episodeMatch(query:string){
  const text=query.normalize("NFKC").toLowerCase().replace(/\s+/g,"");
  if(!text)return ()=>true;
  const parts=text.split(/[,、]/).map(token=>/^第?(\d+)集?(?:[-—–~至]第?(\d+)集?)?$/.exec(token));
  if(parts.every(Boolean)){
    const ranges=parts.map(part=>[Number(part![1]),Number(part![2]??part![1])]);
    return (e:Pick<BoardEpisode,"number"|"title">)=>ranges.some(([a,b])=>a>0 && a<=e.number && e.number<=b);
  }
  return (e:Pick<BoardEpisode,"number"|"title">)=>e.title.normalize("NFKC").toLowerCase().replace(/\s+/g,"").includes(text);
}

export function episodeRange(numbers:number[]){
  const parts:string[]=[];
  for(let i=0;i<numbers.length;i++){
    const start=numbers[i];
    while(numbers[i+1]===numbers[i]+1)i++;
    parts.push(start===numbers[i]?String(start):start+"–"+numbers[i]);
  }
  return parts.length?"第 "+parts.join("、")+" 集":"无";
}
