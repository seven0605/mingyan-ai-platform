import { useEffect, useRef, useState } from "react";
import { getQueueReceipt } from "../lib/api";

const key = (id:string) => "mingyan.video.pending." + id;

// Only a random local request identifier survives a reload in this tab.
export function rememberedQueue(projectId?:string) {
  try {
    const value = projectId && sessionStorage.getItem(key(projectId));
    return value && /^[0-9a-f-]{36}$/.test(value) ? value : "";
  } catch { return ""; }
}

export function rememberQueue(projectId:string, id:string) {
  try { sessionStorage.setItem(key(projectId), id); } catch { /* in-memory recovery still works */ }
}

export function clearQueue(projectId:string, id:string) {
  try {
    if (rememberedQueue(projectId) === id) sessionStorage.removeItem(key(projectId));
  } catch { /* no persistent storage */ }
}

type Props = {
  projectId:string;
  requestId:string;
  onReview:(accepted:boolean)=>void;
  onTasks:()=>void;
};

export function QueueReceipt({projectId,requestId,onReview,onTasks}:Props) {
  const [state,setState] = useState<"checking"|"unconfirmed"|"accepted"|"offline"|"waiting">("checking");
  const [count,setCount] = useState(0);
  const [retry,setRetry] = useState(0);
  const title = useRef<HTMLHeadingElement>(null);

  useEffect(() => {
    title.current?.focus();
    let valid = true;
    let timer = 0;
    async function check(attempt:number) {
      try {
        const receipt = await getQueueReceipt(projectId, requestId);
        if (!valid) return;
        if (receipt.state === "checking") {
          if (attempt < 6) timer = window.setTimeout(() => void check(attempt+1), 1400);
          else setState("waiting");
        } else if (receipt.state === "accepted" && receipt.count > 0) {
          setCount(receipt.count);
          setState("accepted");
        } else {
          setState(receipt.state === "unconfirmed" ? "unconfirmed" : "offline");
        }
      } catch {
        if (valid) setState("offline");
      }
    }
    void check(0);
    return () => { valid=false; window.clearTimeout(timer); };
  }, [projectId,requestId,retry]);

  const found = state === "accepted";
  const heading = {
    checking:"正在核对上次视频提交",
    waiting:"队列仍在处理提交",
    unconfirmed:"暂未查到本次提交记录",
    offline:"暂时无法核对提交记录",
    accepted:"本机已接收 " + count + " 条视频任务",
  }[state];
  return <main className="video-page">
    <section className="video-one-click" aria-label="视频提交回执">
      <div role="status">
        <h2 tabIndex={-1} ref={title}>{heading}</h2>
        <p>{found ? "已找到原队列，无需再次生成。可前往任务中心查看每条任务的进度。" :
          "上次提交没有收到完整回执。平台只查询本机记录，不会自动重发。请先核对任务中心，避免重复扣费。"}</p>
      </div>
      {!found && <button className="button primary" disabled={state==="checking"}
        onClick={()=>{setState("checking");setRetry(n=>n+1)}}>重新核对回执</button>}
      <button className={found ? "button primary" : "button secondary"} onClick={()=>{
        if(found) clearQueue(projectId,requestId);
        onTasks();
      }}>前往任务中心</button>
      {(state==="unconfirmed" || found) && <button className="button secondary" onClick={()=>{
        clearQueue(projectId,requestId);
        onReview(found);
      }}>返回制作清单</button>}
    </section>
  </main>;
}
