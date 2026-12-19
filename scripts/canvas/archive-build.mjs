import {readFileSync} from "node:fs";

function snippet(name) {
  return readFileSync(new URL("./"+name+".ts",import.meta.url),"utf8");
}

// Keep the two on-disk formats distinct. Stop packaging on upstream changes
// instead of silently reverting to the old non-transactional loader.
export function archiveTransform(code,id,studio,seen) {
  function patch(before,after) {
    if (!code.includes(before)) throw Error("Missing archive hook "+before+" in "+id);
    code=code.replace(before,()=>after);
  }
  function section(start,stop,replacement) {
    const i=code.indexOf(start), j=code.indexOf(stop,i+start.length);
    if(i<0||j<0) throw Error("Missing archive section "+start+" in "+id);
    code=code.slice(0,i)+replacement+"\n    "+code.slice(j);
  }
  if(studio){
    if(id.endsWith("/workbench/src/stores/canvas/use-canvas-store.ts")){
      patch("export const useCanvasStore = createCanvasStore(storage.projects, storage.preferences);",
        `export const useCanvasStore = createCanvasStore(storage.projects, storage.preferences);
        async function saveBeforeLeave(){
          await useCanvasStore.getState().flush();
          const state=useCanvasStore.getState();
          if(Object.keys(state.projectDeletions).length||Object.values(state.saveStatus).some(s=>s!=="saved"))throw Error("CANVAS_UNSAVED");
        }
        `+snippet("save-on-leave"));
      seen.add(id);return code;
    }
    if(id.endsWith("/workbench/src/pages/canvas/project.tsx")){
      patch("const session = new CanvasSession({ project: restored, store: useCanvasStore.getState() });",
        `const session = new CanvasSession({ project: restored, store: useCanvasStore.getState() });
        const flushSession=(event:Event)=>(event as CustomEvent).detail.push(session.flush());
        window.addEventListener("mingyan:save-viewport",flushSession,{signal:session.signal});`);
      seen.add(id);return code;
    }
    if(!id.endsWith("/shared/src/work-archive.ts"))return;
    section("const seen = new Set<string>();","if (!zip[name])",
      "const zip=readCheckedZip(bytes); const seen=new Set(Object.keys(zip));");
    code+="\n"+snippet("archive-crc");
  }else if(id.endsWith("/src/lib/zip.ts")){
    patch("unzipSync(new Uint8Array(await file.arrayBuffer()))","readCheckedZip(new Uint8Array(await file.arrayBuffer()))");
    code+="\n"+snippet("archive-crc");
  }else if(id.endsWith("/src/pages/canvas/index.tsx")){
    patch("useEffect, useRef","useEffect, useRef, useState");
    patch('import { setMediaBlob } from "@/services/file-storage";',"");
    patch('import { setImageBlob } from "@/services/image-storage";',"");
    patch("const importProject = useCanvasStore((state) => state.importProject);","const [importing,setImporting]=useState(false);");
    patch("if (!file) return;","if (!file || importing) return; setImporting(true);");
    patch('<main className="canvas-library-page','<main inert={importing} aria-busy={importing} className="canvas-library-page');
    section("await Promise.all(","message.success(t(\"canvas.imported", "await importClassicArchive(data,zip);");
    section('} catch {','if (inputRef.current)',`
        } catch (error) {
            const reason=error instanceof Error ? error.message : "";
            message.error(reason==="CANVAS_CHANGED" ? "其他窗口已更新画布，请刷新后重新导入。"
                : reason==="CANVAS_BUSY" ? "本地存储正忙，请检查其他窗口和画布保存状态后重试。"
                : reason==="CANVAS_WRITE_FAILED" || reason.includes("quota") || (error instanceof DOMException && error.name==="QuotaExceededError")
                  ? "导入未完成，请检查本地存储空间。原画布已保留。"
                  : "无法导入，请检查作品包版本、连线和素材是否完整。");
        } finally {
            setImporting(false);`);
    code+="\n"+snippet("classic-import");
  }else if(id.endsWith("/src/stores/canvas/use-canvas-store.ts")){
    section("let saveTimer:","export const useCanvasStore =",snippet("classic-persistence")+"\n"+snippet("save-on-leave"));
    patch("onRehydrateStorage: () => () => {",`onRehydrateStorage: () => (_state,error) => {
                if(error){warnCanvas("本机画布数据无法读取，已停止写入。请保留原数据并检查浏览器存储。");return;}`);
  }else if(id.endsWith("/src/lib/canvas/canvas-generation-helpers.ts")){
    patch("CanvasNodeType.Image || !metadata || !content) return node;",
      "CanvasNodeType.Image || !metadata || (!content && !metadata.storageKey && !metadata.images?.length)) return node;");
    patch("if (!image.content) return image;", "if (!image.content && !image.storageKey) return image;");
    patch('if (!content.startsWith("data:image/")) return node;',
      'if (!content?.startsWith("data:image/")) return images?.length ? {...node,metadata:{...metadata,images}} : node;');
  }else if(id.endsWith("/src/lib/canvas/canvas-export.ts")){
    patch("export async function exportCanvasProjects(",`import { message as archiveMessage } from "antd";
      export async function exportCanvasProjects(projects:CanvasProject[],fileName?:string) {
        try { await saveCompleteCanvas(projects,fileName); }
        catch { archiveMessage.error("未能完整导出画布，请检查素材和本地存储空间。"); }
      }
      async function saveCompleteCanvas(`);
    patch("if (!blob) return;",'if (!blob?.size) throw Error("MISSING_MEDIA");');
    patch("Object.values(value).forEach",`if ("references" in value && Array.isArray(value.references)) {
      for(const key of value.references)if(typeof key==="string" && /^(?:image|file|audio|video):/.test(key)) keys.add(key);
    }
    Object.values(value).forEach`);
    patch("collectStorageKeys(project).map(async (storageKey)", "collectStorageKeys(project).map(async (storageKey,index)");
    patch('/files/${safeFileName(storageKey)}','/files/${index}-${safeFileName(storageKey)}');
  }else return;
  seen.add(id);
  return code;
}
