// The shell removes the iframe on navigation. Its pagehide event alone is
// too late for a durable async write. Only acknowledge the parent's own port.
window.addEventListener("message",async event=>{
  const port=event.ports[0];
  if(window.parent===window || event.source!==window.parent || !port ||
     !/^http:\/\/(127\.0\.0\.1|localhost):\d+$/.test(event.origin) ||
     event.data!=="mingyan:save-before-leave")return;
  try{
    if(document.activeElement instanceof HTMLElement)document.activeElement.blur();
    await new Promise(resolve=>setTimeout(resolve,0));
    const writes:Promise<void>[]=[];
    window.dispatchEvent(new CustomEvent("mingyan:save-viewport",{detail:writes}));
    await Promise.all(writes);
    await saveBeforeLeave();
    port.postMessage("saved");
  }catch{
    port.postMessage("unsaved");
  }finally{port.close()}
});
