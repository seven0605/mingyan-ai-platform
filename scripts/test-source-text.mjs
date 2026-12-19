import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import ts from "typescript";
const compiled = ts.transpileModule(readFileSync(new URL("../src/lib/sourceText.ts", import.meta.url), "utf8"), {
  compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 },
}).outputText;
const { manuscriptName, countCharacters } = await import('data:text/javascript;base64,' + Buffer.from(compiled).toString("base64"));
assert.equal(countCharacters('📚第壹回🌿\r\nＡ！'), 9);
assert.equal(manuscriptName("张三.第二卷.FDX"), "张三.第二卷");
assert.equal(manuscriptName("无扩展名"), "无扩展名");
assert.equal(manuscriptName("🌴".repeat(100)+".txt").length, 160);
console.log("PASS manuscript file names and Unicode counting. See server/tests/test_manuscripts.py for extraction and chapters.");
