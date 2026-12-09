// Keep this expression aligned with server/chapters.py; both are checked by shared fixtures.
const chapterHeading = /^[\uFEFF \t\u3000]*(?:#{1,6}[ \t]+)?((?:第[ \t\u3000]*[0-9０-９零〇一二三四五六七八九十百千万两]{1,16}[ \t\u3000]*[章节回卷部]|楔子|序章|序言|前言|引子|番外|尾声|后记|[Cc][Hh][Aa][Pp][Tt][Ee][Rr][ \t]+[0-9０-９]{1,8})(?:[ \t\u3000:：、.．\-—]+[^\r\n]{0,100})?)[ \t\u3000]*\r?$/gm;

export function countChapters(text: string) {
  return Array.from(text.matchAll(chapterHeading)).length;
}

export function decodeSourceText(buffer: ArrayBuffer): { text: string; encoding: string } {
  const bytes = new Uint8Array(buffer);
  if (bytes[0] === 0xff && bytes[1] === 0xfe) {
    return { text: new TextDecoder("utf-16le", { fatal: true }).decode(bytes), encoding: "UTF-16 LE" };
  }
  if (bytes[0] === 0xfe && bytes[1] === 0xff) {
    return { text: new TextDecoder("utf-16be", { fatal: true }).decode(bytes), encoding: "UTF-16 BE" };
  }
  try {
    return { text: new TextDecoder("utf-8", { fatal: true }).decode(bytes), encoding: "UTF-8" };
  } catch {
    return { text: new TextDecoder("gb18030", { fatal: true }).decode(bytes), encoding: "GB18030 / GBK" };
  }
}
