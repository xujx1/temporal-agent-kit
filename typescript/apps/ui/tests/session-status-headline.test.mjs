// ABOUTME: Pins that a session's status word and its hue come from one ordered rule. The word and
// the kind used to be picked by two if-chains in different orders, so an approval pending while the
// stream reconnected drew "Connecting" in the approval hue, and an error mid-send said "Thinking".

import assert from "node:assert/strict";
import { render } from "svelte/server";
import { beforeEach, describe, it } from "vitest";

import SessionControls from "../src/lib/components/chat/SessionControls.svelte";
import { CONNECTING_HINT_AFTER_S, sessionHeadline } from "../src/lib/state/sessionHistory.ts";
import { installBrowserSurface, session, stripComments } from "./support/controllerHarness.mjs";

const open = session("wf-status");

/** The launcher's spoken (or screen-reader-only) word and the hue its kicker takes. */
function anchor(props) {
  const body = stripComments(
    render(SessionControls, {
      props: { display: "launcher", sessions: [open], sessionId: open.workflow_id, ...props }
    }).body
  );
  const word = body.match(/class="(?:kicker session-state|session-state-spoken)[^"]*">([^<]*)</)?.[1];
  const tone = body.match(/--head-accent: var\(--([a-z-]+)\)/)?.[1];
  return { word, tone };
}

describe("the session's status word and hue", () => {
  beforeEach(() => {
    installBrowserSurface();
  });

  it("names a pending approval while the stream reconnects, in the approval hue", () => {
    assert.deepEqual(anchor({ connecting: true, pendingLabel: "1 approval needed" }), {
      word: "1 approval needed",
      tone: "live"
    });
  });

  it("says an error mid-send needs attention, in the error hue", () => {
    assert.deepEqual(anchor({ sending: true, error: "boom" }), {
      word: "需要处理",
      tone: "error"
    });
  });

  it("ranks closed, error, a waiting person, starting, connecting, then thinking", () => {
    const all = {
      closed: true,
      error: true,
      pendingLabel: "1 response needed",
      creating: true,
      connecting: true,
      sending: true
    };
    const order = ["closed", "error", "pendingLabel", "creating", "connecting", "sending"];
    const seen = order.map((_, i) => {
      const state = { ...all };
      for (const key of order.slice(0, i)) state[key] = key === "pendingLabel" ? null : false;
      return sessionHeadline(state);
    });
    assert.deepEqual(seen, [
      { kind: "closed", label: "已关闭" },
      { kind: "error", label: "需要处理" },
      { kind: "approval", label: "1 response needed" },
      { kind: "starting", label: "正在启动" },
      { kind: "connecting", label: "正在连接" },
      { kind: "thinking", label: "正在思考" }
    ]);
    const quiet = Object.fromEntries(order.map((key) => [key, key === "pendingLabel" ? null : false]));
    assert.deepEqual(sessionHeadline(quiet), { kind: "available", label: "可用" });
  });

  /* The row and card said "Needs attention · failed" with the error glyph; the nav said a gray "CLOSED". */
  it("says a failed session needs attention in the nav, as its row and card do", () => {
    const quiet = { closed: true, error: false, pendingLabel: null, creating: false, connecting: false, sending: false };
    assert.deepEqual(sessionHeadline({ ...quiet, failed: true }), { kind: "error", label: "需要处理" });
    assert.equal(sessionHeadline({ ...quiet, failed: true, gone: true }).label, "不可用", "gone still wins");
    const failed = { ...open, execution_status: "TERMINATED", closed: true };
    const body = stripComments(render(SessionControls, { props: { display: "launcher", sessions: [failed], sessionId: failed.workflow_id, closed: true } }).body);
    assert.match(body, /class="kicker session-state[^"]*">需要处理</);
    assert.match(body, /--head-accent: var\(--error\)/);
    assert.match(body, /class="session-glyph[^"]*"[^>]*--status-color: var\(--error\)[^>]*>[\s\S]*?lucide-circle-x/, "the row's own glyph and tone");
  });

  /* The registry already said "no_worker", yet the nav asked whether the worker was running and
     every other row read a plain "Open". Then it said so as a fault and told the reader to start
     a worker, over anything else: but a serverless worker that scales to zero is started by the
     task the session is waiting on, so "no worker" is a state to name, not a job to hand out. */
  it("says No worker wherever the registry reports none, as a state and never over what is happening", () => {
    const quiet = { closed: false, error: false, pendingLabel: null, creating: false, connecting: false, sending: false };
    const hint = "当前没有工作进程监听此智能体的任务队列（billing-agent）。工作进程启动后，会话会继续。";
    assert.deepEqual(sessionHeadline({ ...quiet, noWorker: true, taskQueue: "billing-agent" }), { kind: "idle", label: "无工作进程", hint });
    assert.deepEqual(sessionHeadline({ ...quiet, connecting: true, noWorker: true, taskQueue: "billing-agent" }), {
      kind: "connecting",
      label: "等待工作进程",
      hint
    });
    assert.equal(sessionHeadline({ ...quiet, pendingLabel: "1 approval needed", noWorker: true }).label, "1 approval needed");
    assert.equal(sessionHeadline({ ...quiet, sending: true, noWorker: true }).label, "正在思考");
    assert.equal(sessionHeadline({ ...quiet, closed: true, noWorker: true }).label, "已关闭", "a closed session needs no worker");
    for (const state of [{}, { connecting: true }]) {
      assert.doesNotMatch(sessionHeadline({ ...quiet, ...state, noWorker: true }).hint ?? "", /请启动工作进程/);
    }

    const agents = [{ workflow_type: open.agent_workflow_type, label: "Billing", task_queue: "billing-agent", worker: { status: "no_worker" } }];
    const other = { ...open, workflow_id: "wf-other" };
    const nav = anchor({ agents });
    assert.equal(nav.word, "无工作进程");
    assert.notEqual(nav.tone, "live", "not the attention hue");
    const pane = stripComments(render(SessionControls, { props: { display: "pane", agents, sessions: [open, other], sessionId: open.workflow_id } }).body);
    for (const id of [open.workflow_id, "wf-other"]) {
      const row = pane.split('<div class="session-item').find((chunk) => chunk.includes(`id="session-option-${id}"`));
      assert.match(row, /<span class="visually-hidden[^"]*">, 无工作进程,<\/span>/, id);
      assert.doesNotMatch(row, /lucide-triangle-alert|lucide-alert-triangle/, `${id}: no warning glyph`);
    }
  });

  it("counts a connection up, and past the threshold asks after the agent's worker", () => {
    const connecting = (connectingFor, taskQueue) =>
      sessionHeadline({
        closed: false,
        error: false,
        pendingLabel: null,
        creating: false,
        connecting: true,
        sending: false,
        connectingFor,
        taskQueue
      });
    assert.deepEqual(connecting(0.4), { kind: "connecting", label: "正在连接" });
    assert.deepEqual(connecting(Number.NaN), { kind: "connecting", label: "正在连接" });
    assert.deepEqual(connecting(CONNECTING_HINT_AFTER_S - 0.1), { kind: "connecting", label: "正在连接 · 9s" });
    assert.deepEqual(connecting(CONNECTING_HINT_AFTER_S, "openai-hello"), {
      kind: "stuck",
      label: "正在连接 · 10s",
      hint: "仍在连接，请确认智能体的工作进程正在运行。任务队列：openai-hello。"
    });
    assert.equal(connecting(75).label, "正在连接 · 1m 15s");
    assert.equal(connecting(12, null).hint, "仍在连接，请确认智能体的工作进程正在运行。");
  });

  it("keeps the connecting hint off the nav line and announces it once", () => {
    const markup = (props) =>
      stripComments(
        render(SessionControls, {
          props: { display: "launcher", connecting: true, connectingSince: Date.now() - 12_000, ...props }
        }).body
      );
    const textOf = (html) => [...html.matchAll(/>([^<]*)</g)].map((match) => match[1]).join("\n");
    const tips = (html) =>
      [...html.matchAll(/data-tip="([\s\S]*?)"/g)].map((match) => match[1]);
    const hintCopies = (html) => html.match(/仍在连接/g) ?? [];

    const unmatched = markup({ sessions: [], sessionId: "wf-missing" });
    const unmatchedText = textOf(unmatched);
    assert.match(unmatchedText, /正在连接 · 12s/);
    assert.doesNotMatch(unmatchedText, /暂无会话/, "a missing session is the connecting status, not a second label");
    assert.doesNotMatch(unmatched, /session-hint|aria-live/);
    assert.equal(hintCopies(unmatchedText).length, 1, "the hint is one text node, not a visible copy plus another");
    assert.match(unmatched, /id="session-status-hint"/);
    assert.match(unmatched, /role="tooltip"/);
    assert.match(unmatched, /aria-describedby="session-status-hint"/);
    assert.equal(tips(unmatched).filter((tip) => tip.includes("仍在连接")).length, 0);

    const matched = markup({ sessions: [open], sessionId: open.workflow_id });
    const matchedText = textOf(matched);
    assert.match(matchedText, /Incident Triage Workflow/);
    assert.match(matchedText, /正在连接 · 12s/);
    assert.doesNotMatch(matchedText, /暂无会话/);
    assert.equal(hintCopies(matchedText).length, 1);
    assert.doesNotMatch(matched, /session-hint/);
  });
});
