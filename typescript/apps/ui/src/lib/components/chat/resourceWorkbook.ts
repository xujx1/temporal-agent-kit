import { openWorkbookArchive, parseWorkbookXML, workbookElements } from "./resourceArchive";
import type { ImportTable } from "./evaluationDataset";

export interface ResourceWorkbook {
  sheets: string[];
  windowed: boolean;
  table(sheet: string, range?: WorkbookRange, signal?: AbortSignal): Promise<ImportTable>;
}

export interface WorkbookRange {
  header: number;
  start: number;
  count: number;
}
const workbookByteLimit = 20 * 1024 * 1024;
const xmlByteLimit = 48 * 1024 * 1024;

function children(element: Element, name: string): Element[] {
  return Array.from(element.children).filter(child => child.localName === name);
}

function elements(element: Document | Element, name: string): Element[] {
  return Array.from(element.getElementsByTagNameNS("*", name));
}

function stringValue(element: Element): string {
  // Rich-text runs are concatenated in order. Phonetic annotations are separate from the cell value.
  return Array.from(element.children).map(child => {
    if (child.localName === "t") return child.textContent;
    if (child.localName === "r") return children(child, "t").map(text => text.textContent).join("");
    return "";
  }).join("").replace(/_x([0-9a-f]{4})_/gi, (_, hex) => String.fromCharCode(parseInt(hex, 16)));
}

function columnIndex(reference: string): number {
  const match = /^([A-Z]{1,3})[1-9]\d*$/i.exec(reference);
  if (!match) throw new Error("工作表包含无效的单元格地址。");
  let column = 0;
  for (const letter of match[1].toUpperCase()) column = column * 26 + letter.charCodeAt(0) - 64;
  if (column > 16384) throw new Error("工作表包含超出 Excel 范围的列。");
  return column - 1;
}

// Keep coordinates from the worksheet: empty columns can separate two mapped fields.
export function worksheetTable(rows: Iterable<Map<number, string>>): ImportTable {
  let header: Map<number, string> | undefined;
  const columns: string[] = [];
  const records: Record<string, unknown>[] = [];
  for (const cells of rows) {
    if (!cells.size) continue;
    if (!header) {
      header = new Map([...cells].sort(([a], [b]) => a - b).map(([index, text]) => [index, text.trim()]));
      columns.push(...header.values());
      if (columns.some(name => !name) || new Set(columns).size !== columns.length) {
        throw new Error("工作表表头需要非空且互不重复的列名。");
      }
      continue;
    }
    for (const index of cells.keys()) {
      if (!header.has(index)) throw new Error("有数据的列缺少表头，请补全列名。");
    }
    if ((records.length + 1) * columns.length > 1_000_000) throw new Error("工作表数据量过大，请拆分后导入。");
    records.push(Object.fromEntries([...header].map(([index, name]) => [name, cells.get(index) ?? ""])));
  }
  if (!records.length) throw new Error("工作表需要表头和至少一行数据。");
  return { columns, rows: records };
}

type CellValue = string | { shared: number };
function rowValues(row: Element) {
  const values = new Map<number, CellValue>();
  let index = -1;
  for (const cell of children(row, "c")) {
    const ref = cell.getAttribute("r");
    index = ref ? columnIndex(ref) : index + 1;
    const type = cell.getAttribute("t");
    const value = children(cell, "v")[0]?.textContent ?? "";
    let text: CellValue = value;
    if (type === "inlineStr") {
      const inline = children(cell, "is")[0];
      text = inline ? stringValue(inline) : "";
    } else if (type === "s") {
      if (!/^\d+$/.test(value)) throw new Error("工作表中的共享文本引用无效。");
      text = { shared: Number(value) };
    } else if (type === "b" && value) {
      text = value === "1" || value === "true" ? "true" : "false";
    }
    if (text !== "") values.set(index, text);
  }
  return values;
}

function resolvedRow(row: Map<number, CellValue>, strings: Map<number, string>) {
  const values = new Map<number, string>();
  for (const [index, cell] of row) {
    const text = typeof cell === "string" ? cell : strings.get(cell.shared);
    if (text === undefined) throw new Error("工作表中的共享文本引用无效。");
    if (text) values.set(index, text);
  }
  return values;
}

function rangeHeaders(rows: Map<number, string>[]) {
  const header = rows[0];
  const used = new Set([...header.values()].map(name => name.trim()));
  for (const row of rows.slice(1)) for (const index of row.keys()) {
    if (header.get(index)?.trim()) continue;
    let letters = "";
    for (let value = index + 1; value > 0; value = Math.floor((value - 1) / 26)) {
      letters = String.fromCharCode(65 + (value - 1) % 26) + letters;
    }
    let label = "Excel 列 " + letters;
    while (used.has(label)) label += "（无表头）";
    used.add(label);
    header.set(index, label);
  }
  for (const [index, name] of header) if (!name.trim()) header.delete(index);
}

function relationshipsPath(part: string): string {
  const split = part.lastIndexOf("/") + 1;
  return part.slice(0, split) + "_rels/" + part.slice(split) + ".rels";
}

export async function readResourceWorkbook(file: Blob): Promise<ResourceWorkbook> {
  const archive = await openWorkbookArchive(file);
  const windowed = file.size > workbookByteLimit || archive.expandedXML > xmlByteLimit;
  const metaLimit = 2 * 1024 * 1024;
  const scanLimit = 512 * 1024 * 1024;
  async function relationships(part: string) {
    const rels = new Map<string, { type: string; path: string }>();
    for (const node of elements(await archive.xml(relationshipsPath(part), metaLimit), "Relationship")) {
      const id = node.getAttribute("Id");
      const type = node.getAttribute("Type")?.split("/").pop();
      const target = node.getAttribute("Target");
      if (!id || !type || !target || node.getAttribute("TargetMode") === "External") continue;
      // Resolve paths only against this package. No relationship is fetched.
      const url = new URL(target, "https://workbook.invalid/" + part);
      if (url.origin === "https://workbook.invalid") {
        rels.set(id, { type, path: decodeURIComponent(url.pathname.slice(1)) });
      }
    }
    return rels;
  }
  const root = [...(await relationships("")).values()].find(rel => rel.type === "officeDocument");
  if (!root) throw new Error("所选文件没有 Excel 工作簿。");
  const workbook = await archive.xml(root.path, metaLimit);
  const rels = await relationships(root.path);
  const sheets = new Map<string, string>();
  for (const node of elements(workbook, "sheet")) {
    const id = Array.from(node.attributes).find(attr => attr.localName === "id")?.value;
    const name = node.getAttribute("name");
    const rel = id && rels.get(id);
    if (name && rel && rel.type === "worksheet") sheets.set(name, rel.path);
  }
  if (!sheets.size) throw new Error("Excel 文件中没有可读取的工作表。");
  const shared = [...rels.values()].find(rel => rel.type === "sharedStrings");
  let allStrings: Promise<Map<number, string>> | undefined;
  async function readAllStrings() {
    if (!shared) return new Map<number, string>();
    const items = elements(await archive.xml(shared.path, xmlByteLimit), "si");
    return new Map(items.map((element, index) => [index, stringValue(element)]));
  }

  async function selectedTable(path: string, range: WorkbookRange, signal?: AbortSignal) {
    const { header, start, count } = range;
    if (![header, start, count].every(Number.isInteger) || header < 1 || start <= header || count < 1 ||
        count > 500 || start + count - 1 > 1_048_576) {
      throw new Error("请选择有效行号：首条数据应在表头之后，每次可导入 1 至 500 行。");
    }
    const rows: Map<number, CellValue>[] = [];
    let headerValues = new Map<number, CellValue>();
    let previousRow = 0;
    let retained = 0;
    const needed = new Set<number>();
    for await (const { markup, root, rootName } of workbookElements(archive.text(path, scanLimit, signal), "row")) {
      const rowTag = markup.slice(0, markup.indexOf(">") + 1);
      const ref = /\sr\s*=\s*["'](\d+)["']/.exec(rowTag);
      const number = ref ? Number(ref[1]) : previousRow + 1;
      previousRow = number;
      if (number >= start + count) break;
      if (number !== header && number < start) continue;
      retained += markup.length;
      if (retained > 16 * 1024 * 1024) throw new Error("所选行内容过大，请减少本次行数。");
      const doc = parseWorkbookXML(root + markup + "</" + rootName + ">");
      const values = rowValues(elements(doc, "row")[0]);
      for (const cell of values.values()) if (typeof cell !== "string") needed.add(cell.shared);
      if (number === header) headerValues = values;
      else if (values.size) rows.push(values);
      if (number === start + count - 1) break;
    }
    const strings = new Map<number, string>();
    if (shared && needed.size) {
      let i = 0;
      for await (const { markup, root, rootName } of workbookElements(archive.text(shared.path, scanLimit, signal), "si")) {
        if (needed.delete(i)) {
          retained += markup.length;
          if (retained > 16 * 1024 * 1024) throw new Error("所选行内容过大，请减少本次行数。");
          strings.set(i, stringValue(elements(parseWorkbookXML(root + markup + "</" + rootName + ">"), "si")[0]));
        }
        if (!needed.size) break;
        i++;
      }
    }
    if (!rows.length) throw new Error("所选范围内没有数据，请调整工作表或行号。");
    const resolved = [headerValues, ...rows].map(row => resolvedRow(row, strings));
    let textLength = 0;
    for (const row of resolved) for (const value of row.values()) {
      textLength += value.length;
      if (textLength > 16 * 1024 * 1024) throw new Error("所选行内容过大，请减少本次行数。");
    }
    rangeHeaders(resolved);
    return worksheetTable(resolved);
  }

  return {
    sheets: [...sheets.keys()],
    windowed,
    async table(name, range, signal) {
      const path = sheets.get(name);
      if (!path) throw new Error("请选择工作表。");
      if (range) return selectedTable(path, range, signal);
      if (windowed) throw new Error("请选择大工作簿的导入范围。");
      const strings = await (allStrings ??= readAllStrings());
      signal?.throwIfAborted();
      const worksheet = await archive.xml(path, xmlByteLimit);
      const data = elements(worksheet, "sheetData")[0];
      return worksheetTable((data ? children(data, "row") : []).map(row => resolvedRow(rowValues(row), strings)));
    }
  };
}
