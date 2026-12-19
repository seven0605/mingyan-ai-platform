// Uses the same app_state value and two media stores as the original editor.
// Atomically publish imported projects and bytes. Reject stale tabs instead of
// replacing changes committed by a more recent editor.
let savedCanvas:string|null=null;
let observed:PersistedCanvasState|null=null;
let timer:ReturnType<typeof setTimeout>|undefined;
let pending:StorageValue<CanvasStore>|undefined;
let queue:Promise<void>=Promise.resolve();
let installing=false;
let ready=false;
let saving=0;

function warnCanvas(text:string){
  let alert=document.getElementById("mingyan-save-error");
  if(!alert){
    alert=document.createElement("div");
    alert.id="mingyan-save-error";
    alert.setAttribute("role","alert");
    alert.style.cssText="position:fixed;bottom:14px;left:50%;transform:translateX(-50%);width:max-content;max-width:90vw;background:#401f29;color:#ffd9de;z-index:2147483647;padding:12px 18px;border:1px solid #ab5067;border-radius:10px;box-sizing:border-box";
    document.body.appendChild(alert);
  }
  alert.textContent=text;
}

type MediaWrite={key:string;blob:Blob};
async function openCanvasDatabase(){
  return new Promise<IDBDatabase>((resolve,reject)=>{
    const request=indexedDB.open("infinite-canvas");
    let expired=false;
    const timeout=window.setTimeout(()=>{expired=true;reject(Error("CANVAS_BUSY"))},6000);
    request.onsuccess=()=>{clearTimeout(timeout);if(expired)request.result.close();else resolve(request.result)};
    request.addEventListener("success",()=>request.result.onversionchange=()=>request.result.close());
    request.onerror=()=>{clearTimeout(timeout);reject(request.error)};
    request.onupgradeneeded=()=>request.transaction?.abort();
  });
}

async function commitCanvas(value:string,media:MediaWrite[]=[]){
  const db=await openCanvasDatabase();
  try{
    await new Promise<void>((resolve,reject)=>{
      const stores=media.length ? ["app_state","image_files","media_files"] : ["app_state"];
      const tx=db.transaction(stores,"readwrite");
      const state=tx.objectStore("app_state");
      let conflict=false;
      const read=state.get(CANVAS_STORE_KEY);
      read.onsuccess=()=>{
        if((read.result??null)!==savedCanvas){conflict=true;tx.abort();return}
        try{
          for(const item of media)tx.objectStore(item.key.startsWith("image:")?"image_files":"media_files").add(item.blob,item.key);
          state.put(value,CANVAS_STORE_KEY);
        }catch{try{tx.abort()}catch{/* transaction already aborted */}}
      };
      tx.oncomplete=()=>{savedCanvas=value;resolve()};
      tx.onabort=()=>reject(conflict?new Error("CANVAS_CHANGED"):tx.error||Error("CANVAS_WRITE_FAILED"));
    });
  }finally{db.close()}
}

function flushCanvas(){
  clearTimeout(timer);
  const value=pending;
  if(!value)return queue;
  pending=undefined;
  saving++;
  queue=queue.then(async()=>{
    try {
      await commitCanvas(JSON.stringify(value));
      document.getElementById("mingyan-save-error")?.remove();
    } catch(error){
      if(!pending && observed===value.state)pending=value;
      warnCanvas(error instanceof Error && error.message==="CANVAS_CHANGED"
        ? "另一个窗口已更新画布。为避免覆盖，请先导出当前修改，再刷新。"
        : "画布保存失败，请保留当前窗口并导出备份，检查浏览器本地空间。");
    } finally {saving--}
  });
  return queue;
}

const canvasStorage:PersistStorage<CanvasStore>={
  getItem:async(name)=>{
    const raw=await localForageStorage.getItem(name);
    const parsed=raw?JSON.parse(raw) as StorageValue<CanvasStore>:null;
    if(parsed && !Array.isArray(parsed.state?.projects))throw Error("CANVAS_INVALID");
    savedCanvas=raw??null;
    observed=parsed?.state??null;
    ready=true;
    return parsed;
  },
  setItem:(_name,value)=>{
    if(!ready)return;
    const state=value.state;
    if(!observed && !state.projects.length && !state.deletedProjects.length){observed=state;return}
    if(observed && observed.projects===state.projects && observed.deletedProjects===state.deletedProjects)return;
    observed=state;
    pending=value;
    clearTimeout(timer);
    timer=setTimeout(flushCanvas,260);
  },
  removeItem:name=>localForageStorage.removeItem(name),
};
window.addEventListener("pagehide",flushCanvas);
document.addEventListener("visibilitychange",()=>{if(document.hidden)void flushCanvas()});
window.addEventListener("beforeunload",event=>{
  if(pending||saving||installing){
    void flushCanvas();
    event.preventDefault();
    event.returnValue=true;
  }
});

async function prepareMediaStores(initialize:()=>Promise<void>){
  // A second tab can still hold the old localForage connection after another
  // tab has created the media stores. Check the real database first.
  const db=await openCanvasDatabase();
  try{
    const raw=await new Promise<unknown>((resolve,reject)=>{
      const read=db.transaction("app_state").objectStore("app_state").get(CANVAS_STORE_KEY);
      read.onsuccess=()=>resolve(read.result);
      read.onerror=()=>reject(read.error);
    });
    if((raw??null)!==savedCanvas)throw Error("CANVAS_CHANGED");
    if(["image_files","media_files"].every(name=>db.objectStoreNames.contains(name)))return;
  }finally{db.close()}
  let timeout:ReturnType<typeof setTimeout>|undefined;
  try{
    await Promise.race([initialize(),new Promise<never>((_,reject)=>{
      timeout=setTimeout(()=>reject(Error("CANVAS_BUSY")),6000);
    })]);
  }finally{clearTimeout(timeout)}
}

export async function installCanvasArchive(projects:CanvasProject[],media:MediaWrite[],initialize:()=>Promise<void>){
  if(installing||!ready)throw Error("CANVAS_BUSY");
  installing=true;
  try{
    await flushCanvas();
    if(pending||saving)throw Error("CANVAS_BUSY");
    if(media.length)await prepareMediaStores(initialize);
    const current=useCanvasStore.getState();
    const state={projects:[...projects,...current.projects],deletedProjects:current.deletedProjects};
    await commitCanvas(JSON.stringify({state,version:0}),media);
    observed=state;
    useCanvasStore.setState(state);
  }finally{installing=false}
}

async function saveBeforeLeave(){
  if(installing || document.querySelector(".canvas-library-page[aria-busy=true]"))throw Error("CANVAS_BUSY");
  await flushCanvas();
  if(pending||saving||installing)throw Error("CANVAS_UNSAVED");
}
