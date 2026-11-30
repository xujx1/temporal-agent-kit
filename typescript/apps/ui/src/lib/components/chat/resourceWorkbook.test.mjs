import assert from "node:assert/strict";
import { describe, it } from "vitest";
import { datasetItems } from "./evaluationDataset";
import { strToU8, zipSync } from "fflate";
import { worksheetTable } from "./resourceWorkbook";
import { openWorkbookArchive, workbookElements } from "./resourceArchive";

describe("worksheet table import", () => {
  it("maps sparse rows by header coordinates and preserves blank output and multiline Chinese", () => {
    const table = worksheetTable([
      new Map(),
      new Map([[4, " 输入 "], [1, "回答"], [8, "备注"]]),
      new Map([[1, "等待\n核实"], [4, " 你好，\n我需要帮助。 "]]),
      new Map(),
      new Map([[4, "第二条"]]),
      new Map()
    ]);
    assert.deepEqual(table.columns, ["回答", "输入", "备注"]);
    assert.deepEqual(datasetItems(table, "输入", "回答"), [
      { input: " 你好，\n我需要帮助。 ", expected: "等待\n核实" },
      { input: "第二条", expected: "" }
    ]);
  });

  it("rejects sheets with ambiguous or absent headers or no data", () => {
    assert.throws(() => worksheetTable([new Map([[0, "名称"], [1, "名称 "]])]), /互不重复/);
    assert.throws(() => worksheetTable([new Map([[0, "名称"]]), new Map([[2, "无表头"]])]), /缺少表头/);
    assert.throws(() => worksheetTable([new Map([[0, "名称"]]), new Map()]), /至少一行/);
  });

  it("reads only the selected ZIP member and stops the fragment stream early", async () => {
    const markup = '<sheet><row r="4"><c>中<![CDATA[<row>]]></c></row><row r="5"/></sheet>';
    const zip = new Blob([zipSync({
      "tab.xml": strToU8(markup), "another.xml": strToU8("x".repeat(80_000))
    })]);
    const archive = await openWorkbookArchive(zip);
    assert.ok(archive.expandedXML > 80_000);
    const chunks = archive.text("tab.xml", 1024);
    const rows = [];
    for await (const entry of workbookElements(chunks, "row")) rows.push(entry.markup);
    assert.deepEqual(rows, ['<row r="4"><c>中<![CDATA[<row>]]></c></row>', '<row r="5"/>']);
    await assert.rejects(async () => {
      for await (const _ of archive.text("another.xml", 1000)) { /* exhaust the selected part */ }
    }, /上限/);
  });

  it("handles stream boundaries inside tags, attributes and markup without consuming the tail", async () => {
    const source = '<s:sst xmlns:s="test"><!-- <si>ignored</si> --><s:si label="a>b"><s:t>第一条</s:t></s:si>';
    let done = false;
    async function* chunks() {
      try {
        for (const char of source) yield char;
        throw new Error("the remainder of the sheet was read");
      } finally { done = true; }
    }
    for await (const part of workbookElements(chunks(), "si")) {
      assert.equal(part.rootName, "s:sst");
      assert.equal(part.markup, '<s:si label="a>b"><s:t>第一条</s:t></s:si>');
      break;
    }
    assert.equal(done, true);
  });
});
