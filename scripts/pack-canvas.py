"""Build the user's Infinite Canvas web applications without copying browser data."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from zipfile import ZipFile, ZIP_DEFLATED

BUILD = """
import {pathToFileURL} from 'node:url';
import {resolve} from 'node:path';
const {build} = await import(pathToFileURL(resolve('node_modules/vite/dist/node/index.js')));
const [outDir, edition, bridge] = process.argv.slice(1);
let patched = false;
await build({
  envDir: false, configLoader: 'runner', base: '/', logLevel: 'warn',
  build: {outDir, sourcemap:false},
  plugins: [(await import(pathToFileURL(resolve(bridge,"../closed-build.mjs")))).closedPlugin(edition),\n    (await import(pathToFileURL(resolve(bridge,"../shared-build.mjs")))).sharedPlugin(edition), {
    name: 'bundled-director', enforce: 'pre',
    async transform(code, id) {
      if (edition === 'studio' && (id.endsWith('/app-sidebar.tsx') || id.endsWith('/builtin-application-actions.tsx'))) {
        return code.replaceAll('http://localhost:3000', '/__classic');
      }
      if (edition === 'studio' && id.endsWith('/agent/canvas-mcp-bridge.tsx')) {
        const {readFileSync}=await import("node:fs");
        return readFileSync(bridge,"utf8") + String.fromCharCode(10) + readFileSync(resolve(bridge,"../media.ts"),"utf8");
      }
      if (edition === 'studio' && id.endsWith('/layout/config-external-agent.tsx')) {
        return 'export {ConfigExternalAgent} from "@workbench/components/agent/canvas-mcp-bridge"';
      }
      if (edition === 'studio' && id.endsWith('/services/api/agent-chat.ts')) {
        return 'import {agentInstructions} from "@workbench/components/agent/canvas-mcp-bridge";' +
          code.replace('${instructions}', '${agentInstructions(projectId,instructions)}');
      }
      if (edition === 'studio' && id.endsWith('/lib/agent/canvas-tools.ts')) {
        const hook = '    const plugins = await discoverAgentTools';
        if (!code.includes(hook)) throw new Error("Missing tool hook");
        return 'import {mingyanTools} from "@workbench/components/agent/canvas-mcp-bridge";' +
          code.replace(hook, `    const projectTools = mingyanTools(projectId);
    if(projectTools) {
      // A connected project chat reads only the selected project and current canvas.
      return { ...projectTools, canvas_get_state: builtins.canvas_get_state,
        canvas_get_nodes: builtins.canvas_get_nodes, canvas_create_text_nodes: builtins.canvas_create_text_nodes };
    }
` + hook);
      }
      if (edition !== 'studio'  || !id.endsWith('/lib/plugins/manager.ts')) return;
      // Discover the packaged registry even in production. Keep dev tools disabled.
      const check = 'if (import.meta.env?.DEV) {';
      if (!code.includes(check)) throw new Error('Unknown canvas registry');
      patched = true;
      return code.replace(check, '{');
    }
  }]
});
if (edition === 'studio' && !patched) throw new Error('Missing plugin registry');
"""


def main(studio, classic):
    target = Path(__file__).resolve().parents[1] / "server/canvas/editor.zip"
    target.parent.mkdir(exist_ok=True)
    node = shutil.which("node")
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        root = Path(tmp)
        with ZipFile(root / "editor.zip", "w", ZIP_DEFLATED) as archive:
            for edition, web in (("studio", studio), ("classic", classic)):
                dest = root / edition
                subprocess.run([node, "--input-type=module", "-e", BUILD, str(dest), edition,
                                str(Path(__file__).resolve().parent / "canvas/bridge.tsx")],
                               cwd=web, check=True, env={k: os.environ[k] for k in ("HOME","PATH","TMPDIR") if k in os.environ})
                license_path = next(d / "LICENSE" for d in web.parents if (d / "LICENSE").is_file())
                archive.write(license_path, edition + "/LICENSE.txt")
                if edition == "studio":
                    plugins = dest / "plugins"
                    record = json.loads((plugins / "director-desk/development.json").read_text())
                    generation = record["clientFiles"]["generation"]
                    assert (plugins / "director-desk" / generation / "dist/client.js").is_file()
                    archive.writestr("studio/plugins/index.json", json.dumps([record]))
                assert (dest / "index.html").is_file()
                assert len(list((dest / "lut-previews/ai-v2").glob("*"))) >= 52
                for path in sorted(dest.rglob("*")):
                    if not path.is_file() or path.name.startswith(".") or path.suffix == ".map":
                        continue
                    rel = path.relative_to(dest)
                    if edition == "studio" and rel.parts[0] == "plugins" and generation not in rel.parts and rel.name != "development.json":
                        continue
                    archive.write(path, edition + "/" + rel.as_posix())
        (root / "editor.zip").replace(target)


if __name__ == "__main__":
    main(*(Path(arg).resolve() for arg in sys.argv[1:]))
