"""Local, non-persistent manuscript extraction. No remote resources or macros."""
from __future__ import annotations

import codecs
import csv
import io
import json
import posixpath
import re
import subprocess
import sys
import tempfile
import zipfile
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote
from xml.etree import ElementTree as ET

from fastapi import HTTPException, Request
from starlette.concurrency import run_in_threadpool

MAX_BYTES = 40 * 1024**2
MAX_TEXT = 20_000_000
MAX_EXPANDED = 96 * 1024**2


def decode(data, encoding="auto"):
    options = {"utf-8": "utf-8-sig", "gb18030": "gb18030", "big5": "big5hkscs",
               "utf-16le": "utf-16-le", "utf-16be": "utf-16-be", "shift_jis": "cp932",
               "windows-1252": "cp1252"}
    if encoding != "auto":
        if encoding not in options:
            raise ValueError("不支持所选编码")
        return data.decode(options[encoding]).removeprefix("\ufeff"), encoding
    for prefix, codec in ((codecs.BOM_UTF32_LE, "utf-32"), (codecs.BOM_UTF32_BE, "utf-32"),
                          (codecs.BOM_UTF16_LE, "utf-16"), (codecs.BOM_UTF16_BE, "utf-16"),
                          (codecs.BOM_UTF8, "utf-8-sig")):
        if data.startswith(prefix):
            return data.decode(codec), codec.upper()
    if b"\x00" in data:
        # BOM-less UTF-16 with ASCII punctuation or line breaks.
        sample = data[:16384]
        if len(data) % 2 == 0:
            a,b = sample[::2].count(0), sample[1::2].count(0)
            # Chinese characters such as 一 contain a zero byte themselves.
            # Give aligned line separators priority over raw zero density.
            pairs = set(zip(sample[::2],sample[1::2]))
            little = any((sep, 0) in pairs for sep in b"\r\n\t")
            big = any((0, sep) in pairs for sep in b"\r\n\t")
            if little != big:
                return decode(data, "utf-16le" if little else "utf-16be")
            if max(a,b) >= min(a,b)*3 and max(a,b) >= 2:
                return decode(data, "utf-16be" if a > b else "utf-16le")
        raise ValueError("文件不像纯文本。请检查文件格式，或改选 UTF-16 编码。")
    for codec in ("utf-8", "gb18030", "big5hkscs"):
        try:
            return data.decode(codec), codec.upper()
        except UnicodeError:
            pass
    raise ValueError("无法确定文字编码。请切换编码后重新选择文件。")


class VisibleText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []
        self.skip = set()

    def handle_starttag(self, tag, attrs):
        if tag in ("head","script","style","noscript","template"):
            self.skip.add(tag)
        if not self.skip and tag in ("p","br","div","li","tr","h1","h2","h3","h4","h5","h6","section","article","hr"):
            self.parts.append("\n")

    def handle_endtag(self, tag):
        self.skip.discard(tag)
        if not self.skip and tag in ("p","div","li","tr","h1","h2","h3","h4","h5","h6","section","article"):
            self.parts.append("\n")
        if not self.skip and tag in ("td","th"):
            self.parts.append("\t")

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data)


def html_text(raw):
    parser = VisibleText()
    parser.feed(raw)
    parser.close()
    return "".join(parser.parts).strip()


def xml(raw):
    if b"<!DOCTYPE" in raw.replace(b"\0",b"").upper():
        raise ValueError("文档含不支持的 XML 声明，请另存为普通文档。")
    return ET.fromstring(raw)


def local(node):
    return node.tag.split("}")[-1]


def paragraphs(root):
    rows = []
    for p in root.iter():
        if local(p) not in ("p", "h", "Paragraph"):
            continue
        if local(p) == "Paragraph":
            value = "".join(n.text or "" for n in p.iter() if local(n)=="Text")
            if p.get("Type")=="Character" and value:
                value = "【" + value + "】"
            rows.append(value)
        elif "opendocument" in p.tag:
            rows.append("".join(p.itertext()))
        else:
            parts = []
            for el in p.iter():
                tag = local(el)
                if tag == "t":
                    parts.append(el.text or "")
                elif tag in ("br","cr","tab"):
                    parts.append("\t" if tag=="tab" else "\n")
            rows.append("".join(parts))
    return "\n".join(rows)


def table_text(rows):
    """Respect dialogue column labels. Preserve other columns and unlabelled rows."""
    lines = []
    speaker = dialogue = None
    total = 0
    for row in rows:
        if not row or not any(row):
            continue
        if not lines:
            headers = [x.strip().casefold() for x in row]
            speaker = next((i for i,h in enumerate(headers) if h in
                            ("角色","人物","说话人","角色名","speaker","character")), None)
            dialogue = next((i for i,h in enumerate(headers) if h in
                             ("对白","台词","对话","臺詞","dialogue","line")), None)
        elif (speaker is not None and dialogue is not None and max(speaker,dialogue)<len(row)
              and row[speaker].strip() and row[dialogue].strip()):
            row = [v for i,v in enumerate(row) if i not in (speaker, dialogue)] + [
                "\n" + row[speaker] + "：" + row[dialogue]]
        line = "\t".join(row)
        total += len(line)+1
        if total>MAX_TEXT:
            raise ValueError("表格文字过长，请按卷拆分。")
        lines.append(line)
    return "\n".join(lines)


def spreadsheet(read, sizes):
    # Only stored cell text and cached formula results; never evaluate formulas
    # or follow links to other workbooks. Sheet order comes from workbook.xml.
    def runs(elem):
        return "".join(e.text or "" for e in elem.iter() if local(e)=="t")
    shared = []
    if "xl/sharedStrings.xml" in sizes:
        shared = [runs(e) for e in xml(read("xl/sharedStrings.xml")) if local(e)=="si"]
    relations = {e.get("Id"):e.get("Target") for e in xml(read("xl/_rels/workbook.xml.rels"))
                 if e.get("TargetMode")!="External"}
    def cells(root):
        for row in root.iter():
            if local(row)!="row":
                continue
            values = []
            for cell in row:
                if local(cell)!="c":
                    continue
                column = 0
                for c in cell.get("r",""):
                    if not "A"<=c<="Z":
                        break
                    column = 26*column+ord(c)-64
                    if column>16384:
                        raise ValueError("工作表列数过多。")
                if column>len(values)+1:
                    values.extend([""]*(column-1-len(values)))
                value = next((v.text or "" for v in cell if local(v)=="v"),"")
                if cell.get("t")=="s":
                    if not value.isdigit() or len(value)>8 or int(value)>=len(shared):
                        raise ValueError("表格单元格缺失，请重新导出。")
                    value = shared[int(value)]
                elif cell.get("t")=="inlineStr":
                    value = runs(cell)
                values.append(value)
            yield values
    pages=[]
    total=0
    for sheet in xml(read("xl/workbook.xml")).iter():
        if local(sheet)!="sheet":
            continue
        rid=next((v for k,v in sheet.attrib.items() if k.endswith("}id")),None)
        target = relations.get(rid)
        if not target:
            raise ValueError("工作表缺失，请重新导出。")
        path = posixpath.normpath(posixpath.join("xl",target)).lstrip("/")
        page = table_text(cells(xml(read(path))))
        total += len(page)+2
        if total>MAX_TEXT:
            raise ValueError("表格内容过长，请按工作表拆分。")
        pages.append(page)
    return "\n\n".join(pages)


def unpack(data):
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        sizes = {info.filename: info.file_size for info in archive.infolist()}
        if len(sizes) > 10000 or len(sizes)!=len(archive.infolist()):
            raise ValueError("文档目录异常，请重新导出。")
        budget = MAX_EXPANDED
        def read(path):
            nonlocal budget
            if path not in sizes:
                raise ValueError("文档缺少正文文件，请重新导出。")
            budget -= sizes[path]
            if budget < 0:
                raise ValueError("文档解压后过大，请按卷拆分。")
            if archive.getinfo(path).flag_bits & 1:
                raise ValueError("文档已加密，请先解密。")
            return archive.read(path)
        if "word/document.xml" in sizes:
            return paragraphs(xml(read("word/document.xml"))), "Word / DOCX"
        if "xl/workbook.xml" in sizes:
            return spreadsheet(read, sizes), "Excel / XLSX"
        if "content.xml" in sizes:
            return paragraphs(xml(read("content.xml"))), "ODT"
        if "META-INF/container.xml" in sizes:
            container = xml(read("META-INF/container.xml"))
            path = next((e.get("full-path") for e in container.iter() if local(e)=="rootfile"), "")
            book = xml(read(path))
            items = {e.get("id"): e.get("href") for e in book.iter() if local(e)=="item"}
            chapters = []
            for ref in book.iter():
                if local(ref) != "itemref":
                    continue
                href = items.get(ref.get("idref"))
                if not href:
                    raise ValueError("电子书缺少阅读顺序或章节文件。")
                entry = posixpath.normpath(posixpath.join(posixpath.dirname(path), unquote(href.split("#")[0])))
                chapters.append(html_text(decode(read(entry))[0]))
            return "\n\n".join(chapters), "EPUB"
    raise ValueError("压缩包中未找到可读取的 Word、Excel、ODT 或 EPUB 正文。")


def extract(data, extension="", encoding="auto"):
    if not 0 < len(data) <= MAX_BYTES:
        raise ValueError("请选择非空、40 MB 以内的文件。")
    if data.startswith(b"PK\x03\x04"):
        text, label = unpack(data)
    elif data.startswith((b"%PDF-", b"\x89PNG\r\n", b"\xff\xd8\xff", b"II*\0", b"MM\0*")) or data[4:12] in (b"ftypheic",b"ftypmif1"):
        text, label = read_pages(data)
    elif data.startswith((b"{\\rtf", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1")):
        if sys.platform != 'darwin':
            raise ValueError("请另存为 DOCX 后再导入。")
        kind = "rtf" if data.startswith(b"{") else "doc"
        result = subprocess.run(["/usr/bin/textutil","-convert","txt","-format",kind,"-encoding","UTF-8",
                                 "-noload","-nostore","-stdin","-stdout"], input=data,
                                capture_output=True, timeout=45, check=True)
        text, label = result.stdout.decode("utf-8-sig"), kind.upper()
    else:
        text, label = decode(data, encoding)
        if extension in ("htm","html","xhtml") or re.match(r"\s*<(?:!doctype\s+html|html\b)", text,re.I):
            text, label = html_text(text), "HTML / " + label
        elif extension in ("tsv","csv"):
            try:
                rows = csv.reader(io.StringIO(text), delimiter="\t" if extension=="tsv" else ",", strict=True)
                text, label = table_text(rows), extension.upper() + " / " + label
            except csv.Error:
                label += " · 表格结构不规则，按原文读取"
        elif "<FinalDraft" in text[:400]:
            text, label = paragraphs(xml(text.encode())), "Final Draft / FDX"
    if not text.strip():
        raise ValueError("没有提取到可读文字。请检查文件是否为空或只有插图。")
    if "\0" in text or text.startswith(("%!PS-Adobe", "MZ\x90")):
        raise ValueError("未检测到安全可读的正文，请另存为文本或文档后导入。")
    if re.search(r"[\x01-\x08\x0e-\x1a\x1c-\x1f]",text):
        raise ValueError("内容含二进制数据，请检查文件格式或切换编码。")
    if len(text)>MAX_TEXT:
        raise ValueError("原文超过 2000 万字符，请按卷拆分。")
    return dict(text=text, encoding=label)


def register(app):
    @app.post("/api/source/import")
    async def import_document(request: Request, extension: str = "", encoding: str = "auto"):
        if request.headers.get("content-type") != "application/octet-stream":
            raise HTTPException(415,"请发送原始文件。")
        buf = bytearray()
        async for chunk in request.stream():
            if len(buf) + len(chunk) > MAX_BYTES:
                raise HTTPException(413,"文件超过 40 MB，请按卷拆分。")
            buf.extend(chunk)
        try:
            return await run_in_threadpool(extract, bytes(buf), extension.lower(), encoding)
        except UnicodeError:
            raise HTTPException(422, "无法按此编码读取，请切换编码后重试。")
        except (ET.ParseError, OSError, zipfile.BadZipFile, RuntimeError, subprocess.SubprocessError, LookupError):
            raise HTTPException(422,"文档无法完整读取，请检查是否损坏、加密或格式不受支持。")
        except ValueError as error:
            raise HTTPException(422,str(error))


# Fixed native bridges. Only an app-created private path crosses the argument
# boundary. No file names, file contents or user-provided programs are evaluated.
_NATIVE_READER = r"""
ObjC.import('PDFKit')
ObjC.import('Vision')
ObjC.import('AppKit')
function recognize(image) {
    const request = $.VNRecognizeTextRequest.alloc.init
    request.recognitionLevel = 0
    request.recognitionLanguages = $(['zh-Hans','zh-Hant','en-US'])
    const handler = $.VNImageRequestHandler.alloc.initWithDataOptions(image, $.NSDictionary.dictionary)
    const err = Ref()
    if (!handler.performRequestsError($.NSArray.arrayWithObject(request),err)) throw Error(ObjC.unwrap(err[0].localizedDescription))
    const lines = []
    for (let j=0; j<request.results.count; ++j) {
        const candidates = request.results.objectAtIndex(j).topCandidates(1)
        if (candidates.count) lines.push(ObjC.unwrap(candidates.firstObject.string))
    }
    return lines.join('\n')
}
function run(args) {
    const data = $.NSData.dataWithContentsOfFile(args[0])
    if (args[1]==="image") return JSON.stringify([recognize(data),1,0])
    const doc = $.PDFDocument.alloc.initWithData(data)
    if (!doc || doc.isLocked) return 'locked'
    const pages = []
    let scanned = 0, empty = 0, size = 0
    for(let i=0; i<doc.pageCount; ++i) {
        const page = doc.pageAtIndex(i)
        let text = ObjC.unwrap(page.string) || ''
        if (!text.trim()) {
            const image = page.thumbnailOfSizeForBox($.NSMakeSize(2100,2800),0)
            text = recognize(image.TIFFRepresentation)
            scanned++
            if (!text.trim()) empty++
        }
        size += text.length
        if (size>40000000) return 'large'
        pages.push(text)
    }
    return JSON.stringify([pages.join('\n\n'), scanned, empty])
}
"""


def read_pages(data):
    if sys.platform != "darwin":
        raise ValueError("当前系统没有本机 PDF 和图片识别组件，请另存为 DOCX 或粘贴文字。")
    pdf = data.startswith(b"%PDF-")
    with tempfile.TemporaryDirectory(prefix="my-import-") as directory:
        path = Path(directory)/"manuscript"
        path.write_bytes(data)
        result = subprocess.run(["/usr/bin/osascript", "-l","JavaScript","-e",_NATIVE_READER,
                                 str(path),"pdf" if pdf else "image"], check=True,
                                timeout=180, capture_output=True)
    value = result.stdout.decode().strip()
    if value == "locked":
        raise ValueError("PDF 已加密或无法打开，请检查后重试。")
    if value == "large":
        raise ValueError("PDF 内容过长，请按卷拆分。")
    text, count, empty = json.loads(value)
    label = "PDF" if pdf else "图片"
    if count:
        label += f" · 本机 OCR {count} 页，请校对"
    if empty:
        label += f" · 其中 {empty} 页未读出文字"
    return text, label
