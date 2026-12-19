import { useEffect, useRef, useState } from "react";
import { request } from "../lib/api";
import { checkPublished, readRun, type Run } from "../lib/directorCheckpoint";
import type { Storyboard } from "../types";

type Params={
  base:string; projectId:string; working:boolean; editing:boolean;
  boards:Storyboard[]; changed:(boards:Storyboard[])=>void;
};

export function useDirectorCheckpoint({base,projectId,working,editing,boards,changed}:Params){
  const [run,setRun]=useState<Run|null>();
  const [uncertain,freeze]=useState("");
  const [syncing,mark]=useState(false);
  const latest=useRef<Run|null|undefined>(undefined);
  const epoch=useRef(0);

  function accept(state:Run|null){
    latest.current=state;
    setRun(state);
    freeze("");
  }

  // Only GETs are allowed here. A dropped response can mean the original
  // mutation committed. Keep the last receipt until a full read succeeds.
  async function synchronize(reason:string,explicit=false,ignore=()=>false){
    const id=++epoch.current;
    const obsolete=()=>id!==epoch.current||ignore();
    const previous=latest.current;
    if(explicit)mark(true);
    try{
      const state=await readRun(base,previous);
      if(obsolete())return;
      const changedScope=previous?.id!==state?.id || previous?.adopted?.length!==state?.adopted?.length;
      if(explicit || (previous && changedScope)){
        const published=await request<Storyboard[]>("/api/projects/"+projectId+"/storyboards",{
          cache:"no-store",signal:AbortSignal.timeout(20000),
        });
        if(obsolete())return;
        checkPublished(published,projectId,state?.adopted);
        const old=new Map(boards.map(b=>[b.episodeNumber,b.contentVersion]));
        if(published.length!==old.size||published.some(b=>old.get(b.episodeNumber)!==b.contentVersion))changed(published);
      }
      accept(state);
      return state;
    }catch{
      if(!obsolete())freeze(reason);
    }finally{
      if(explicit && id===epoch.current)mark(false);
    }
  }

  useEffect(()=>{
    void synchronize("暂时无法核实本项目的分镜进度。");
    return ()=>{epoch.current++};
  },[base]);

  useEffect(()=>{
    if(!run?.running||working||editing||uncertain)return;
    // Only observe an in-flight job. Never call /advance from a poll.
    let obsolete=false;
    const timer=window.setTimeout(()=>{
      void synchronize("正在处理的请求尚未收到最终结果。",false,()=>obsolete);
    },1800);
    return ()=>{obsolete=true;window.clearTimeout(timer)};
  },[run,working,editing,uncertain]);

  function begin(){
    // Invalidate any older GET, even if it completes during a later POST.
    epoch.current++;
    mark(false);
  }
  return {run,uncertain,syncing,freeze,accept,begin,synchronize};
}
