// File extraction and chapter detection live in the local service. Do not
// maintain a second chapter grammar in the browser.
export function manuscriptName(name: string) {
  return Array.from(name.replace(/\.[^.]+$/, "").trim() || name.trim() || "未命名原文").slice(0, 80).join("");
}

export function countCharacters(text: string) {
  let count = 0;
  for (const _ of text) count++;
  return count;
}

export const manuscriptEncodings = [
  ["auto", "自动识别"], ["utf-8", "UTF-8"], ["gb18030", "GB18030 / GBK"],
  ["big5", "繁体 Big5"], ["utf-16le", "UTF-16 LE"], ["utf-16be", "UTF-16 BE"],
  ["shift_jis", "日文 Shift JIS"], ["windows-1252", "西欧 Windows-1252"],
] as const;
