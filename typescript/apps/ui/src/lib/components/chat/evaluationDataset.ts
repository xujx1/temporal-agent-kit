export interface DatasetItem {
  input: string;
  expected: string;
}

export interface ImportTable {
  columns: string[];
  rows: Record<string, unknown>[];
}

function csvRows(text: string): string[][] {
  const records: string[][] = [];
  let row: string[] = [];
  let cell = "";
  let quoted = false;
  let closed = false;
  for (let index = 0; index < text.length; index++) {
    const char = text[index];
    if (quoted) {
      if (char !== '"') cell += char;
      else if (text[index + 1] === '"') {
        cell += '"';
        index++;
      } else {
        quoted = false;
        closed = true;
      }
    } else if (char === ",") {
      row.push(cell);
      cell = "";
      closed = false;
    } else if (char === "\r" || char === "\n") {
      if (row.length || cell || closed) records.push([...row, cell]);
      row = [];
      cell = "";
      closed = false;
      if (char === "\r" && text[index + 1] === "\n") index++;
    } else if (char === '"' && !cell && !closed) {
      quoted = true;
    } else {
      if (closed || char === '"') throw new Error("CSV 引号格式有误，请检查带引号的字段。");
      cell += char;
    }
  }
  if (quoted) throw new Error("CSV 中有未闭合的引号。");
  if (row.length || cell || closed) records.push([...row, cell]);
  return records;
}

export function importTable(source: string): ImportTable {
  const text = source.replace(/^\uFEFF/, "");
  if (!text.trim()) throw new Error("请上传或粘贴样本数据。");
  if (/^\s*[\[{]/.test(text)) {
    let parsed;
    try {
      parsed = JSON.parse(text);
    } catch {
      throw new Error("JSON 格式有误，请提供对象数组。");
    }
    const rows = Array.isArray(parsed) ? parsed : parsed?.items;
    if (!Array.isArray(rows) || !rows.length || rows.some(row => !row || typeof row !== "object" || Array.isArray(row))) {
      throw new Error("JSON 需要包含至少一个样本对象的数组。");
    }
    return { columns: [...new Set(rows.flatMap(row => Object.keys(row)))], rows };
  }
  const [header, ...records] = csvRows(text);
  if (!header || !records.length) throw new Error("CSV 需要表头和至少一行样本。");
  const columns = header.map(label => label.trim());
  if (columns.some(label => !label) || new Set(columns).size !== columns.length) throw new Error("CSV 表头需要非空且互不重复的列名。");
  const rows = records.map((row, index) => {
    if (row.length !== columns.length) throw new Error(`第 ${index + 1} 条样本的列数与表头不符。`);
    return Object.fromEntries(columns.map((name, i) => [name, row[i]]));
  });
  return { columns, rows };
}

export function datasetItems(table: ImportTable, input: string, expected: string): DatasetItem[] {
  if (!input || !expected || input === expected) throw new Error("请选择不同的输入列和期望输出列。");
  function read(row: Record<string, unknown>, key: string, index: number) {
    const value = Object.hasOwn(row, key) ? row[key] : null;
    const text = typeof value === "string" ? value : JSON.stringify(value);
    if (value == null || (key === input && !text?.trim())) throw new Error(`第 ${index + 1} 条样本的「${key}」为空。`);
    return text;
  }
  return table.rows.map((row, i) => ({ input: read(row, input, i), expected: read(row, expected, i) }));
}

export async function evaluationRequest<T>(path: string, body?: unknown, signal?: AbortSignal): Promise<T> {
  const response = await fetch(`/api/evaluations/${path}`, {
    method: body === undefined ? "GET" : "POST",
    signal,
    ...(body === undefined ? {} : { headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) })
  });
  if (!response.ok) {
    const data = await response.json().catch(() => null);
    throw new Error(typeof data?.detail === "string" ? data.detail : `评估服务请求失败（HTTP ${response.status}）。`);
  }
  return response.status === 204 ? undefined as T : await response.json();
}

export function evaluationError(reason: unknown) {
  return reason instanceof Error ? reason.message : String(reason);
}
