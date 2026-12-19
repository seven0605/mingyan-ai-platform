// Runs inside the classic library page. Validate every selected project before
// opening a write transaction. Keep user-authored prompts and text intact.
import { installCanvasArchive } from "@/stores/canvas/use-canvas-store";
import { getImageBlob } from "@/services/image-storage";
import { getMediaBlob } from "@/services/file-storage";

function prepareClassicImport(data:CanvasExportFile, zip:Map<string,Blob>) {
  function requireValue(valid:unknown) { if(!valid)throw Error("ARCHIVE_INVALID"); }
  requireValue(data.app==="infinite-canvas" && data.version===3 && Array.isArray(data.projects) && data.projects.length);
  const media:{key:string;blob:Blob}[]=[];
  const files=new Set<string>(["projects.json"]);
  const projects=data.projects.map(({project,files:refs})=>{
    requireValue(typeof project.title==="string" && Array.isArray(project.nodes) && Array.isArray(project.connections)
      && Array.isArray(refs) && Array.isArray(project.chatSessions??[]) && Array.isArray(project.directorScenes??[]));
    const nodes=new Set<string>(), links=new Set<string>();
    for(const node of project.nodes){
      requireValue(typeof node.id==="string" && node.id && !nodes.has(node.id) &&
        typeof node.type==="string" && node.type && typeof node.title==="string" &&
        Number.isFinite(node.position.x) && Number.isFinite(node.position.y) &&
        Number.isFinite(node.width) && Number.isFinite(node.height) &&
        Array.isArray(node.metadata?.images??[]));
      nodes.add(node.id);
    }
    for(const line of project.connections){
      requireValue(typeof line.id==="string" && line.id && !links.has(line.id) &&
        nodes.has(line.fromNodeId) && nodes.has(line.toNodeId));
      links.add(line.id);
    }
    const targets=new Map<string,string>(), used=new Set<string>();
    for(const ref of refs){
      const blob=zip.get(ref.path);
      requireValue(blob && ref.path!=="projects.json" && blob.size===ref.bytes && blob.size>0 &&
        typeof ref.mimeType==="string" && typeof ref.storageKey==="string" &&
        ref.storageKey.includes(":") && !targets.has(ref.storageKey));
      const key=ref.storageKey.split(":")[0]+":"+crypto.randomUUID();
      targets.set(ref.storageKey,key);
      files.add(ref.path);
      media.push({key,blob:blob!.slice(0,blob!.size,ref.mimeType)});
    }
    function remap(value:any) {
      if (!value || typeof value!=="object")return;
      if (value.storageKey) {
        const source=value.storageKey;
        requireValue(targets.has(source));
        used.add(source);
        value.storageKey=targets.get(source);
        for(const name of ["content","url","dataUrl"]) {
          if(typeof value[name]==="string" && /^(blob:|data:|https?:)/i.test(value[name]))value[name]="";
        }
      }
      // The classic prompt composer also keeps an array of bare reference keys.
      if(Array.isArray(value.references))value.references=value.references.map((ref:any)=>{
        if(typeof ref!=="string")return ref;
        if(!targets.has(ref)){
          requireValue(!/^(?:image|file|audio|video):/.test(ref));
          return ref;
        }
        used.add(ref);return targets.get(ref);
      });
      for(const item of Object.values(value))remap(item);
    }
    remap(project);
    requireValue(used.size===targets.size);
    const now=new Date().toISOString();
    return {id:crypto.randomUUID(), title:project.title || "导入的画布",
      createdAt:project.createdAt || now, updatedAt:now, nodes:project.nodes, connections:project.connections,
      chatSessions:project.chatSessions??[], activeChatId:project.activeChatId??null,
      viewport:project.viewport??{x:0,y:0,k:1}, backgroundMode:project.backgroundMode??"lines",
      showImageInfo:!!project.showImageInfo, directorScenes:project.directorScenes??[]};
  });
  requireValue(files.size===zip.size);
  return {media,projects};
}

async function importClassicArchive(data:CanvasExportFile,zip:Map<string,Blob>) {
  const ready=prepareClassicImport(data,zip);
  await installCanvasArchive(ready.projects,ready.media,async()=>{
    // Let localForage manage its own version upgrades for new profiles.
    await getImageBlob("image:__mingyan_check__");
    await getMediaBlob("file:__mingyan_check__");
  });
}
