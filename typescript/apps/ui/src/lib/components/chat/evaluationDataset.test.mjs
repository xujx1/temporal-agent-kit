import assert from "node:assert/strict";
import { describe, it } from "vitest";
import { datasetItems, importTable } from "./evaluationDataset";
import { supportsEvaluations } from "./evaluationSupport";

describe("evaluation dataset import", () => {
  it("maps selected CSV columns while preserving quoted commas, newlines and whitespace", () => {
    const table = importTable('\uFEFFanswer,question\r\n"b, c","a\n""b"""\r\nyes, x \r\n');
    assert.deepEqual(datasetItems(table, "question", "answer"), [
      { input: 'a\n"b"', expected: "b, c" }, { input: " x ", expected: "yes" }
    ]);
  });

  it("maps structured JSON values without losing label arrays or numbers", () => {
    const table = importTable('{"items":[{"question":"x","labels":["a","b"]},{"question":0,"labels":false}]}');
    assert.deepEqual(datasetItems(table, "question", "labels"), [
      { input: "x", expected: '["a","b"]' }, { input: "0", expected: "false" }
    ]);
  });

  it("preserves an intentionally empty expected response", () => {
    assert.deepEqual(datasetItems(importTable("input,expected\nx,"), "input", "expected"), [{ input: "x", expected: "" }]);
  });

  it("rejects malformed input and identifies incomplete sample rows", () => {
    for (const text of ['a,a\nx,y', 'a,\nx,y', 'a,b\nx,y,z', 'a,b\n"unfinished', 'a,b\n"x"z,b', '[]', '[null]']) {
      assert.throws(() => importTable(text));
    }
    const table = importTable('[{"input":"one","expected":"yes"},{"input":"two"}]');
    assert.throws(() => datasetItems(table, "input", "input"), /不同/);
    assert.throws(() => datasetItems(table, "input", "expected"), /第 2 条/);
  });
});

it("exposes evaluation controls only on a server publishing the studio API and evidence pages", () => {
  const paths = Object.fromEntries([
    "/api/evaluations/catalog", "/api/evaluations/skills/{agent}", "/api/evaluations/bindings/{agent}",
    "/api/evaluations/datasets", "/api/evaluations/runs", "/evaluation-guide", "/evaluation-observability/{run_id}"
  ].map(path => [path, {}]));
  assert.equal(supportsEvaluations({ paths }), true);
  assert.equal(supportsEvaluations({ paths: { "/api/agents": {}, "/api/sessions": {} } }), false);
  delete paths["/evaluation-guide"];
  assert.equal(supportsEvaluations({ paths }), false);
  assert.equal(supportsEvaluations(null), false);
});
