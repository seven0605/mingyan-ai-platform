import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import ts from "typescript";
const compiled = ts.transpileModule(readFileSync(new URL("../src/lib/sourceText.ts", import.meta.url), "utf8"), {
  compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 },
}).outputText;
const { countChapters, decodeSourceText } = await import(`data:text/javascript;base64,${Buffer.from(compiled).toString("base64")}`);
const cases = JSON.parse(readFileSync(new URL("../server/tests/fixtures/chapters.json", import.meta.url), "utf8"));
for (const item of cases) assert.equal(countChapters(item.text), item.count, item.text);
const array = (buffer) => Uint8Array.from(buffer).buffer;
const text = "第一章 标题\r\n正文。";
assert.equal(decodeSourceText(array(Buffer.from(text))).text, text);
assert.equal(decodeSourceText(array(Buffer.concat([Buffer.from([0xff, 0xfe]), Buffer.from(text, "utf16le")]))).text, text);
const bigEndian = Buffer.from(text, "utf16le").swap16();
assert.equal(decodeSourceText(array(Buffer.concat([Buffer.from([0xfe, 0xff]), bigEndian]))).text, text);
// GBK/GB18030 byte sequence for 第一章 标题, generated from a synthetic string.
assert.equal(decodeSourceText(array([0xb5,0xda,0xd2,0xbb,0xd5,0xc2,0x20,0xb1,0xea,0xcc,0xe2])).text, "第一章 标题");
assert.throws(() => decodeSourceText(array([0xff, 0x81, 0xff])));
console.log(`PASS: ${cases.length} shared chapter fixtures; UTF-8, UTF-16 LE/BE, GB18030 and invalid encoding`);
