/**
 * What a turn is doing right now, read from its events alone.
 *
 * Only the rows decide it — never the wall clock or a component's mount — so a reload, a
 * second tab and a replay cursor parked mid-turn all read the same phase and the same start.
 */

import { formatTokens } from "$lib/cost/pricing";
import { codeModeHostsByRow, codeModeScript } from "$lib/state/codeModeNesting";
import type { ReplayLogRow } from "$lib/state/replayLog";

export type ReplyPhase =
  | { kind: "thinking" }
  | { kind: "tool"; tool: string }
  | { kind: "approval" }
  /* Blocked only on callbacks: the agent is asking the reader something, not for a decision. */
  | { kind: "response" }
  | { kind: "replying" }
  | { kind: "done" };

export interface TurnProgress {
  phase: ReplyPhase;
  /** The turn's own `turn_started`, else its earliest timed row; epoch seconds. Null when unknown. */
  startedAt: number | null;
  /** Distinct tool calls the turn has started, its subagents' included. */
  tools: number;
}

const timed = (value: number | undefined): value is number =>
  typeof value === "number" && Number.isFinite(value) && value > 0;

/**
 * One turn's rows, in frame order, as far as they go. A subagent's rows are folded under the
 * parent's turn, so its `turn_end` is not the turn's: only the turn's own rows can end it.
 */
export function turnProgress(rows: readonly ReplayLogRow[]): TurnProgress {
  let ended = false;
  let startedAt: number | null = null;
  let earliest: number | null = null;
  let lastModel = -1;
  let lastReply = -1;
  const openTools = new Map<string, string>();
  const gates = new Set<string>();
  const asks = new Set<string>();
  const tools = new Set<string>();

  rows.forEach((row, index) => {
    const own = row.parentTurnNumber == null;
    const key = `${row.workflowId ?? ""}:${row.toolId ?? ""}`;
    if (timed(row.timestamp)) earliest = Math.min(earliest ?? row.timestamp, row.timestamp);
    switch (row.event) {
      case "turn_started":
        if (own && timed(row.timestamp)) startedAt ??= row.timestamp;
        break;
      case "turn_end":
        if (own) ended = true;
        break;
      case "model_interaction_started":
        lastModel = index;
        break;
      case "reply_delta":
      case "message_handler_end":
        if (own) lastReply = index;
        break;
      case "tool_start":
        tools.add(key);
        openTools.set(key, row.toolName || "某个工具");
        break;
      case "tool_end":
      case "tool_error":
        openTools.delete(key);
        break;
      case "tool_approval_requested":
        gates.add(key);
        break;
      case "callback_requested":
        asks.add(key);
        break;
      case "tool_approval_resolved":
        gates.delete(key);
        break;
      case "callback_resolved":
        asks.delete(key);
        break;
    }
  });

  const phase: ReplyPhase = ended
    ? { kind: "done" }
    : gates.size > 0
      ? { kind: "approval" }
      : asks.size > 0
        ? { kind: "response" }
        : openTools.size > 0
          ? { kind: "tool", tool: [...openTools.values()].at(-1)! }
          : lastReply > lastModel
            ? { kind: "replying" }
            : { kind: "thinking" };
  return { phase, startedAt: startedAt ?? earliest, tools: tools.size };
}

/** The status line's words. */
export function replyLabel(phase: ReplyPhase): string {
  switch (phase.kind) {
    case "thinking":
      return "思考中";
    case "tool":
      return `正在运行 ${phase.tool}`;
    case "approval":
      return "等待审批";
    case "response":
      return "等待你的回应";
    case "replying":
      return "回复中";
    case "done":
      return "回复已结束";
    default: {
      const unhandled: never = phase;
      return unhandled;
    }
  }
}

/** What a screen reader hears, once per change. A request waiting on the reader is the
    attention queue's to say. */
export function replyAnnouncement(phase: ReplyPhase): string {
  if (phase.kind === "approval" || phase.kind === "response") return "";
  if (phase.kind === "thinking") return "智能体正在思考";
  if (phase.kind === "replying") return "智能体正在回复";
  return replyLabel(phase);
}

/** A settled turn in a few words: what it did, not how it ended. */
export function settledSummary(tools: number, thoughtSeconds: number): string {
  if (tools > 0) return `已运行 ${tools} 个工具`;
  if (thoughtSeconds >= 1) return `思考用时 ${Math.round(thoughtSeconds)} 秒`;
  return "已回复";
}

export type StepState = "requested" | "awaiting" | "running" | "done" | "failed" | "rejected";

/** One line of a turn's trace: a model call, a tool call, or one other event. */
export interface TraceStep {
  /** The step's first row: it keeps its id as later rows of the same call arrive. */
  id: string;
  kind: "thought" | "model" | "tool" | "subagent" | "event";
  name: string;
  state: StepState;
  /** The outcome in words, coloured by the state: "rejected by jev", "awaiting approval". */
  status: string;
  /** Plain context: who approved, the token count, the state it changed, an error's first line. */
  note: string;
  /** A call a Code Mode script made, or a state change it caused while it ran. */
  nested: boolean;
  /** First row's time, epoch seconds. */
  startedAt: number;
  durationMs: number | null;
  rows: ReplayLogRow[];
}

/** "jev_evaluator" → "jev"; a qualified callable name → its last part. */
function evaluatorName(evaluator: string | undefined): string {
  return (evaluator ?? "").split(/[.:]/).at(-1)!.replace(/_evaluator$/, "");
}

/** A summary line never carries a raw payload: JSON reads as noise cut off mid-token. */
function plainLine(value: string | undefined): string {
  const line = (value ?? "").split(/\r?\n/)[0]!.trim();
  return /^[[{"]/.test(line) ? "" : line;
}

interface ToolFold {
  evaluating: string | null;
  decidedBy: string | null;
  callback: boolean;
  approval: string;
}

/**
 * A turn's rows folded into steps: one per model call, one per tool call (its request, approval
 * gate, run and result, by `tool_id`), one per subagent, and one for each other event. A pure
 * function of the rows, so a replay cursor folds the frames up to it exactly as live did.
 */
export function traceSteps(rows: readonly ReplayLogRow[]): TraceStep[] {
  const hosts = codeModeHostsByRow(rows);
  const steps: TraceStep[] = [];
  const byKey = new Map<string, TraceStep>();
  const tools = new Map<TraceStep, ToolFold>();
  const openModels = new Map<string, TraceStep[]>();
  const runningScripts = new Map<string, Set<string>>();

  const open = (key: string | null, row: ReplayLogRow, kind: TraceStep["kind"], name: string): TraceStep => {
    const existing = key == null ? undefined : byKey.get(key);
    if (existing) {
      existing.rows.push(row);
      return existing;
    }
    const step: TraceStep = {
      id: row.id,
      kind,
      name,
      state: "done",
      status: "",
      note: "",
      nested: false,
      startedAt: row.timestamp,
      durationMs: null,
      rows: [row]
    };
    steps.push(step);
    if (key != null) byKey.set(key, step);
    return step;
  };

  for (const row of rows) {
    const scope = row.workflowId ?? "";
    if (row.actor === "reasoning") {
      open("thought", row, "thought", "思考");
      continue;
    }
    if (row.event === "model_interaction_started") {
      const step = open(null, row, "model", row.model ?? "模型");
      step.state = "running";
      openModels.set(scope, [...(openModels.get(scope) ?? []), step]);
      continue;
    }
    if (row.event === "model_interaction_ended") {
      const running = openModels.get(scope) ?? [];
      const step = running.findLast((item) => item.name === (row.model ?? "模型")) ?? running.at(-1);
      if (step) {
        running.splice(running.indexOf(step), 1);
        step.rows.push(row);
      }
      const ended = step ?? open(null, row, "model", row.model ?? "模型");
      ended.state = "done";
      if (row.usage?.total) ended.note = `${formatTokens(row.usage.total)} 个词元`;
      continue;
    }
    if (row.toolId) {
      const step = open(`${scope}:tool:${row.toolId}`, row, "tool", row.toolName || "工具");
      const fold = tools.get(step) ?? { evaluating: null, decidedBy: null, callback: false, approval: "" };
      tools.set(step, fold);
      if (hosts.has(row.id)) step.nested = true;
      const script = codeModeScript(row.input) != null;
      switch (row.event) {
        case "tool_requested":
          step.state = "requested";
          break;
        case "tool_approval_requested":
          step.state = "awaiting";
          break;
        case "callback_requested":
          step.state = "awaiting";
          fold.callback = true;
          break;
        case "auto_approval_evaluation_started":
          fold.evaluating = evaluatorName(row.evaluator);
          break;
        case "auto_approval_evaluation_ended":
          fold.evaluating = null;
          if (row.status !== "awaiting") fold.decidedBy = evaluatorName(row.evaluator);
          break;
        case "auto_approval_evaluation_error":
        case "auto_approval_evaluation_superseded":
          fold.evaluating = null;
          break;
        case "tool_approval_resolved": {
          const approved = row.status === "approved";
          const verb = approved ? "已批准" : "已拒绝";
          fold.approval =
            fold.decidedBy == null ? verb : fold.decidedBy ? `${fold.decidedBy} ${verb}` : `自动审批：${verb}`;
          step.state = approved ? "running" : "rejected";
          break;
        }
        case "tool_start":
        case "tool_progress_delta":
          step.state = "running";
          if (script) runningScripts.set(scope, (runningScripts.get(scope) ?? new Set()).add(step.id));
          break;
        case "tool_end":
          step.state = "done";
          break;
        case "tool_error":
          step.state = "failed";
          step.note = plainLine(row.body);
          break;
        case "callback_resolved":
          step.state = row.status === "ok" ? "done" : "failed";
          if (step.state === "failed") step.note = plainLine(row.body);
          break;
      }
      if (row.event === "tool_end" || row.event === "tool_error") runningScripts.get(scope)?.delete(step.id);
      step.status =
        step.state === "awaiting"
          ? fold.evaluating
            ? `${fold.evaluating || "自动审批"}正在检查`
            : fold.callback
              ? "等待客户端"
              : "等待审批"
          : step.state === "rejected"
            ? fold.approval
            : step.state === "failed"
              ? "failed"
              : "";
      if (step.state === "running" || step.state === "done") step.note = fold.approval;
      if (step.state === "requested") step.note = "已请求";
      continue;
    }
    if (row.actor === "subagent") {
      /* Started and stopped name the subagent in their body; the message rows in their detail. */
      const who = (row.event === "subagent_started" || row.event === "subagent_stopped" ? row.body : row.detail) ?? "";
      const step = open(`${scope}:subagent:${who}`, row, "subagent", "子智能体");
      step.note = who.split(" · ")[0]!;
      if (row.tone === "error") step.state = "failed";
      else if (step.state !== "failed") step.state = row.event === "subagent_stopped" ? "done" : "running";
      step.status = step.state === "failed" ? "失败" : "";
      continue;
    }
    const step = open(null, row, "event", row.label);
    step.state = row.tone === "error" ? "failed" : "done";
    step.note = row.event.startsWith("state_") ? (row.body ?? "").split(" — ")[0]! : plainLine(row.body);
    step.nested = row.event.startsWith("state_") && (runningScripts.get(scope)?.size ?? 0) > 0;
  }

  for (const step of steps) {
    const times = step.rows.map((row) => row.timestamp).filter(timed);
    const span = times.length >= 2 ? Math.round((Math.max(...times) - Math.min(...times)) * 1000) : 0;
    step.durationMs = span > 0 ? span : null;
  }
  return steps;
}

/**
 * Whether opening a row would show more than its line already says (`line`): the call's
 * arguments, its result, or a payload. A model call's body is only its token count, and a tool's
 * bare body is its name, so neither counts.
 */
export function rowHasDetails(row: ReplayLogRow, line?: string): boolean {
  return (
    row.input !== undefined ||
    Boolean(row.output || row.detail) ||
    Boolean(row.body && row.actor !== "model" && row.body !== row.toolName && row.body !== line)
  );
}

export function stepHasDetails(step: TraceStep): boolean {
  return step.rows.some((row) => rowHasDetails(row, step.note));
}

/**
 * Seconds between two epoch-second readings as a ticking timer reads them: "12.3s",
 * "1m 4.0s", "2h 05m". Empty when either end is missing or not a time, so a bad frame
 * hides the timer rather than printing "NaNs". A clock behind the start reads 0.0s.
 */
export function formatReplyElapsed(startedAt: number | null, now: number | null): string {
  if (!timed(startedAt ?? undefined) || !timed(now ?? undefined)) return "";
  const seconds = Math.max(0, now! - startedAt!);
  if (seconds < 60) return `${(Math.floor(seconds * 10) / 10).toFixed(1)} 秒`;
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes} 分 ${(Math.floor((seconds % 60) * 10) / 10).toFixed(1)} 秒`;
  return `${Math.floor(minutes / 60)} 小时 ${String(minutes % 60).padStart(2, "0")} 分`;
}
