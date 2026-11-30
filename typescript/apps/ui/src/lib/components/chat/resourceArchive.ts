// XLSX is a ZIP package. Its central directory lets the browser open a single sheet
// without loading the whole workbook or inflating unrelated sheets, images or styles.
interface Entry {
  method: number;
  offset: number;
  compressed: number;
  expanded: number;
}

export async function openWorkbookArchive(file: Blob) {
  const end = await file.slice(Math.max(file.size - 65_557, 0)).arrayBuffer();
  const footer = new DataView(end);
  let eocd = footer.byteLength - 22;
  while (eocd >= 0 && !(footer.getUint32(eocd, true) === 0x06054b50 &&
      eocd + 22 + footer.getUint16(eocd + 20, true) === footer.byteLength)) eocd--;
  if (eocd < 0 || footer.getUint32(eocd + 4, true) !== 0) throw new Error("无法读取 Excel 文件的 ZIP 目录。");
  const count = footer.getUint16(eocd + 10, true);
  const size = footer.getUint32(eocd + 12, true);
  const offset = footer.getUint32(eocd + 16, true);
  if (count > 8192 || size > 4 * 1024 * 1024 || offset + size > file.size) throw new Error("Excel 文件目录过大或无效。");
  const directory = new DataView(await file.slice(offset, offset + size).arrayBuffer());
  const names = new TextDecoder();
  const entries = new Map<string, Entry>();
  let expandedXML = 0;
  let pos = 0;
  for (let index = 0; index < count; index++) {
    if (pos + 46 > size || directory.getUint32(pos, true) !== 0x02014b50) throw new Error("Excel 文件目录损坏。");
    const nameLength = directory.getUint16(pos + 28, true);
    const next = pos + 46 + nameLength + directory.getUint16(pos + 30, true) + directory.getUint16(pos + 32, true);
    if (next > size) throw new Error("Excel 文件目录损坏。");
    const name = names.decode(new Uint8Array(directory.buffer, pos + 46, nameLength));
    if (/\.(xml|rels)$/i.test(name)) {
      const expanded = directory.getUint32(pos + 24, true);
      entries.set(name, { expanded, compressed: directory.getUint32(pos + 20, true),
        method: directory.getUint16(pos + 10, true), offset: directory.getUint32(pos + 42, true) });
      expandedXML += expanded;
    }
    pos = next;
  }

  async function stream(path: string) {
    const entry = entries.get(path);
    if (!entry) throw new Error("Excel 文件缺少工作簿或工作表内容。");
    const local = new DataView(await file.slice(entry.offset, entry.offset + 30).arrayBuffer());
    if (local.byteLength !== 30 || local.getUint32(0, true) !== 0x04034b50) throw new Error("Excel 文件条目损坏。");
    if (local.getUint16(6, true) & 1) throw new Error("请先解除 Excel 文件的密码保护。");
    const start = entry.offset + 30 + local.getUint16(26, true) + local.getUint16(28, true);
    if (start + entry.compressed > offset) throw new Error("Excel 文件条目长度无效。");
    let cursor = start;
    const end = start + entry.compressed;
    // Limit each inflater input even if the browser would otherwise deliver a large blob at once.
    const source = new ReadableStream<Uint8Array<ArrayBuffer>>({
      async pull(controller) {
        if (cursor === end) return controller.close();
        const next = Math.min(cursor + 8192, end);
        const chunk = await file.slice(cursor, next).arrayBuffer();
        cursor = next;
        controller.enqueue(new Uint8Array(chunk));
      }
    });
    if (entry.method === 0) return source;
    if (entry.method !== 8) throw new Error("Excel 文件使用了不支持的压缩格式。");
    return source.pipeThrough(new DecompressionStream("deflate-raw"));
  }

  async function* text(path: string, byteLimit: number, signal?: AbortSignal) {
    const reader = (await stream(path)).getReader();
    const decoder = new TextDecoder();
    let size = 0;
    try {
      while (true) {
        signal?.throwIfAborted();
        const { value, done } = await reader.read();
        if (done) break;
        size += value.byteLength;
        if (size > byteLimit) throw new Error("工作表数据量超过本次读取上限，请缩小行范围。");
        yield decoder.decode(value, { stream: true });
      }
      yield decoder.decode();
    } finally {
      await reader.cancel().catch(() => {});
      reader.releaseLock();
    }
  }

  async function xml(path: string, limit: number) {
    const parts = [];
    for await (const chunk of text(path, limit)) parts.push(chunk);
    return parseWorkbookXML(parts.join(""));
  }
  return { expandedXML, text, xml };
}

export function parseWorkbookXML(content: string): Document {
  if (/<!DOCTYPE/i.test(content)) throw new Error("Excel 文件包含不支持的 XML 声明。");
  const doc = new DOMParser().parseFromString(content, "application/xml");
  if (doc.getElementsByTagNameNS("*", "parsererror").length) throw new Error("Excel 文件中的 XML 格式有误。");
  return doc;
}

// Extract complete row or shared-string elements across arbitrary stream boundaries.
// XML text outside a selected element is discarded. DOMParser handles the selected fragments.
export async function* workbookElements(chunks: AsyncIterable<string>, name: "row" | "si") {
  let pending = "";
  let root = "";
  let rootName = "";
  let active = false;
  let parts: string[] = [];
  let length = 0;
  function append(text: string) {
    if (!active) return;
    length += text.length;
    if (length > 4 * 1024 * 1024) throw new Error("工作表的单行或文本过大，无法预览。");
    parts.push(text);
  }
  for await (const chunk of chunks) {
    pending += chunk;
    let pos = 0;
    while (pos < pending.length) {
      const start = pending.indexOf("<", pos);
      if (start < 0) {
        append(pending.slice(pos));
        pos = pending.length;
        break;
      }
      append(pending.slice(pos, start));
      pos = start;
      // Comments, CDATA and declarations can contain angle brackets.
      const until = pending.startsWith("<!--", start) ? "-->" : pending.startsWith("<![CDATA[", start) ? "]]>" :
        pending.startsWith("<?", start) ? "?>" : ">";
      if (pending.startsWith("<!DOCTYPE", start)) throw new Error("Excel 文件包含不支持的 XML 声明。");
      let end = pending.indexOf(until, start + 1);
      if (until === ">" && end >= 0) {
        // A literal '>' is legal inside quoted attribute values.
        let quote = "";
        for (let i = start + 1; i < end; i++) {
          const char = pending[i];
          if (quote === char) quote = "";
          else if (!quote && (char === '"' || char === "'")) quote = char;
          if (i === end - 1 && quote) {
            end = pending.indexOf(">", end + 1);
            if (end < 0) break;
          }
        }
      }
      if (end < 0) break;
      pos = end + until.length;
      const tag = pending.slice(start, pos);
      const match = /^<(\/?)([\w.:-]+)(?=[\s/>])/.exec(tag);
      const local = match?.[2].split(":").pop();
      if (!root && match && !match[1]) {
        root = tag;
        rootName = match[2];
      }
      if (local === name && !match![1]) {
        active = true;
        length = 0;
        parts = [];
      }
      append(tag);
      if (local === name && active && (match![1] || tag.endsWith("/>"))) {
        active = false;
        const markup = parts.join("");
        parts = [];
        yield { markup, root, rootName };
      }
    }
    pending = pending.slice(pos);
    if (pending.length > 4 * 1024 * 1024) throw new Error("Excel 文件包含过长的 XML 标记。");
  }
  if (active || pending.trim()) throw new Error("工作表中的 XML 数据不完整。");
}
