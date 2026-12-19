import { useLayoutEffect, useState, type RefObject } from "react";
import type { LeaveGuard } from "../hooks/useNavigation";
import { Modal } from "./Modal";
import "./director.css";

type Options = {
  host: RefObject<HTMLElement|null>;
  guard: RefObject<LeaveGuard|null>;
  section: string;
  noteDirty?: boolean;
  heldVideo?: boolean;
  lock?: RefObject<boolean>;
};
type Decision = { busy:true } | { busy:false; resume:()=>void; edits:string };

// Read the mounted editor at the time of the action. Nested panels can change
// independently of the surrounding page. A saved, paused batch is safe to leave.
export function useEditorGuard({host,guard,section,noteDirty,heldVideo,lock}:Options) {
  const [decision,ask]=useState<Decision|null>(null);
  const writing=()=>lock?.current || !!host.current?.querySelector('[data-director-busy="true"]');
  function edits(withinDirector=false){
    const marks=host.current?.querySelectorAll<HTMLElement>('[data-director-edit="true"]');
    const names=new Set<string>();
    if (noteDirty) names.add("导演备注");
    if (heldVideo&&!withinDirector) names.add("暂存的视频镜头与参考图选择");
    marks?.forEach(node=>names.add(node.dataset.editLabel || node.getAttribute("aria-label") || section));
    return [...names].join("、");
  }
  function block(resume:()=>void,withinDirector=false) {
    if (decision) return true;
    if (writing()) {
      ask({busy:true});
      return true;
    }
    const changes=edits(withinDirector);
    if (!changes) return false;
    ask({busy:false,resume,edits:changes});
    return true;
  }
  useLayoutEffect(()=>{
    guard.current=block;
    function unload(event:BeforeUnloadEvent) {
      if (writing() || edits()) {
        event.preventDefault();
        event.returnValue=true;
      }
    }
    window.addEventListener("beforeunload",unload);
    return ()=>{
      if (guard.current===block) guard.current=null;
      window.removeEventListener("beforeunload",unload);
    };
  });
  function leave(resume:()=>void,withinDirector=false) {
    if (!block(resume,withinDirector)) resume();
  }
  const dialog=decision && <Modal className="dr-leave" aria-labelledby="dr-leave-title"
    initialFocus=".secondary" onDismiss={()=>ask(null)}>
    <h2 id="dr-leave-title">{decision.busy?"当前操作还未完成":"离开前要放弃修改吗？"}</h2>
    {decision.busy?<p>请等当前操作完成后再离开。若正在批量生成分镜，可先选择本组完成后暂停。</p>
      :<p>「{decision.edits}」有未保存的修改。离开会丢失这些修改，已保存的版本和进度会保留。</p>}
    <div className="dr-actions">
      <button className="button secondary" onClick={()=>ask(null)}>{decision.busy?"留在此页":"继续编辑"}</button>
      {!decision.busy&&<button className="button dr-discard" onClick={()=>{
        if (writing()) {ask({busy:true});return}
        ask(null);
        decision.resume();
      }}>放弃修改并离开</button>}
    </div>
  </Modal>;
  return {leave,dialog};
}

export function EditorGuard(props: Options) {
  return useEditorGuard(props).dialog;
}
