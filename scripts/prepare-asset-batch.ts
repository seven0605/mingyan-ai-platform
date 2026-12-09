import { assetStandardSignature } from "../src/lib/assetStandards.ts";
import type { AssetBatchPlan, AssetLibrary } from "../src/types.ts";

const [, , projectId, ...requestedNames] = process.argv;

if (!projectId || requestedNames.length === 0) {
  throw new Error("Usage: prepare-asset-batch <project-id> <asset-name> [...]");
}

const apiRoot = (process.env.MINGYAN_API_URL ?? "http://127.0.0.1:8000").replace(/\/$/, "");

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${apiRoot}${path}`, init);
  if (!response.ok) {
    throw new Error(`${response.status} ${await response.text()}`);
  }
  return response.json() as Promise<T>;
}

const library = await request<AssetLibrary | null>(`/api/projects/${projectId}/assets`);
if (!library) throw new Error("Asset library is missing");

const assetsByName = new Map(library.items.map((item) => [item.name, item]));
const signature = assetStandardSignature(library.standard);
const assetIds = [...new Set(requestedNames)].map((name) => {
  const asset = assetsByName.get(name);
  if (!asset) throw new Error(`Missing asset: ${name}`);
  if (asset.status !== "confirmed") throw new Error(`Confirm this asset in the workbench first: ${name}`);
  if (asset.promptStandardSignature !== signature) throw new Error(`Review and confirm the current prompt first: ${name}`);
  return asset.id;
});

const plan = await request<AssetBatchPlan>(`/api/projects/${projectId}/assets/batch-plan`, {
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify({ assetIds }),
});

console.log(JSON.stringify({
  standard: library.standard,
  totalAssets: library.items.length,
  selected: plan.items.map((item) => ({
    name: item.name,
    kind: item.assetKind,
    aspectRatio: item.aspectRatio,
  })),
}, null, 2));
