// Both editions are local canvas editors. Keep the existing origin and document
// formats, but do not mount channel settings, remote agents or other workspaces.
export function closedPlugin(edition) {
  const studio = edition === "studio";
  const seen = new Set();
  return {
    name:"mingyan-canvas-only", enforce:"pre",
    transform(code,id) {
      function change(from,to){
        if(!code.includes(from))throw Error("Canvas hook missing: "+edition+" "+from);
        code=code.replace(from,to);
      }
      if(id.endsWith("/components/canvas/infinite-canvas.tsx")){
        seen.add("gestures");
        if(!studio){
          change("if (isCanvasZoomWheel(event))", "if (event.ctrlKey || event.metaKey || isCanvasZoomWheel(event))");
          change("if (event.target instanceof HTMLInputElement", "if (target?.closest('button,[role=button],[role=dialog],[role=menu]') || event.target instanceof HTMLInputElement");
          return code;
        }
        // Preserve the active tool when Space is released. Holding Space always pans.
        for(const modifier of ["event.ctrlKey","isControlPressed"]){
          change("const temporaryTool = "+modifier+" || isSpacePressed;", "const temporaryTool = "+modifier+";");
          change('const activeTool = temporaryTool ?', 'const activeTool = isSpacePressed ? "pan" : temporaryTool ?');
        }
        change('const shouldPan = event.button === 1 ||', 'const shouldPan = event.button === 1 || (event.button === 0 && isSpacePressed) ||');
        change('if (shouldPan) {', 'if (shouldPan) { event.stopPropagation();');
        change('onPointerDown={handlePointerDown}', `onPointerDownCapture={event=>{
          if(event.button===1 || (isSpacePressed && event.button===0)) handlePointerDown(event);
        }} onPointerDown={handlePointerDown}`);
        // Coalesce trackpad bursts without dropping deltas between React renders.
        change("scaleRef.current = viewport.k;\n    }, [viewport.k]);", `scaleRef.current = viewport.k;
          if (!frameRef.current) nextViewportRef.current=null;
        }, [viewport]);`);
        change("const delta = -event.deltaY;",`const current=nextViewportRef.current || viewport;
          const delta = -event.deltaY;`);
        change("viewport.k * factor", "current.k * factor");
        for(const axis of ["x","y"])change("viewport."+axis+") / viewport.k", "current."+axis+") / current.k");
        change("onViewportChange({\n            x: mouseX", "nextViewportRef.current = {\n            x: mouseX");
        change("k: newScale,\n        });", `k: newScale,
          };
          scaleRef.current=newScale;
          if(frameRef.current)return;
          frameRef.current=requestAnimationFrame(()=>{
            frameRef.current=null;
            if(nextViewportRef.current)onViewportChange(nextViewportRef.current);
          });`);
        return code;
      }
      if(studio && id.endsWith("/components/canvas/canvas-chrome.tsx")){
        change('{ keys: ["Ctrl / Space", "拖动"], value: "临时切换选择 / 移动" },',
          '{ keys: ["Space", "拖动"], value: "移动画布" }, { keys: ["Ctrl", "拖动"], value: "临时切换选择 / 移动" },');
        return code;
      }
      if(!studio && id.endsWith("/stores/use-canvas-side-panel-store.ts")){
        change('return localStorage.getItem(OPEN_KEY) !== "0";','return window.innerWidth >= 900 && localStorage.getItem(OPEN_KEY) === "1";');
        return code;
      }
      if(studio && id.endsWith("/components/canvas/builtin-side-tabs.tsx")){
        seen.add("tabs");
        return code.replace(/^.*id: "builtin:prompts".*$/gm,"");
      }
      if(!studio && id.endsWith("/components/canvas/canvas-side-panel.tsx")){
        seen.add("tabs");
        change('style={active ? { background: theme.toolbar.activeBg } : undefined}', 'style={{contentVisibility:"auto",containIntrinsicSize:"auto 56px",background:active ? theme.toolbar.activeBg : undefined}}');
        return code.replace(/^.*<TabButton label=\{t\("canvas.sidePanel.prompts"\).*$/gm,"");
      }
      if(id.endsWith("/components/canvas/canvas-node.tsx")){
        seen.add("responsive");
        const from=code.indexOf('<div className="absolute left-1/2 top-full z-[70] w-[600px]');
        const end=code.indexOf('</div>',from);
        if(from<0||end<0||!code.slice(from,end).includes("renderPanel(data)"))throw Error("Missing canvas panel");
        return 'import {CanvasPanel} from "virtual:mingyan-shared";\n'+code.slice(0,from)+
          '<CanvasPanel id={data.id} scale={scale}>{renderPanel(data)}</CanvasPanel>'+code.slice(end+6);
      }
      if (id.endsWith("/src/router.tsx") && code.includes("CanvasProjectPage")) {
        seen.add("router");
        const root=studio?"@infinite-canvas/workbench":"@";
        return 'import {createBrowserRouter,Outlet,Navigate} from "react-router-dom";\n'+
          'import UserLayout from "'+root+'/layouts/user-layout";\n'+
          'import CanvasPage from "'+root+'/pages/canvas";\n'+
          'import CanvasProjectPage from "'+root+'/pages/canvas/project";\n'+
          'export const router = createBrowserRouter([{element:<UserLayout><Outlet/></UserLayout>,children:['+
          '{path:"/canvas",element:<CanvasPage/>},{path:"/canvas/:id",element:<CanvasProjectPage/>},'+
          '{path:"*",element:<Navigate to="/canvas" replace/>}]}]);';
      }
      if(id.endsWith("/layouts/user-layout.tsx")){
        seen.add("layout");
        return 'export default function UserLayout({children}){return <div className="h-dvh overflow-hidden bg-background text-foreground">{children}</div>}';
      }
      if(id.endsWith("/components/layout/client-root-init.tsx")){
        seen.add("init");
        if (!studio) return "export function ClientRootInit({children}) {return children}";
        return code.replace("usePromptSourceScheduler();","");
      }
      if(id.endsWith("/components/canvas/canvas-top-bar.tsx")){
        seen.add("toolbar");
        if(studio){
          change('<UserStatusActions variant="canvas" canvasScope={canvasScope} />','<LocalCanvasMcp />');
          return 'import {LocalCanvasMcp} from "@workbench/components/agent/canvas-mcp-bridge";\n'+code;
        }
        return code.replace(/^.*key: "(docs|home)".*$/gm,"")
          .replace(/<CompactAgentStatus .*?\/>/,"")
          .replace(/<UserStatusActions variant="canvas"[\s\S]*?<\/Button>/,"");
      }
      if(studio && id.endsWith("/layout/builtin-application-actions.tsx")){
        return 'export const applicationActionClassName="";export function registerBuiltinApplicationActions(){}';
      }
    },
    buildEnd(err){
      if(!err) for(const file of ["layout","router","toolbar","init","gestures","tabs","responsive"])
        if(!seen.has(file))throw Error("Missing closed canvas hook: "+edition+"/"+file);
    }
  }
}
