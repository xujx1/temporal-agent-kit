import type { AgentDescriptor, Session } from "$lib/api/types";
import type { StatusKind } from "$lib/components/primitives/StatusChip.svelte";
import { markdownToText } from "$lib/components/chat/MarkdownMessage.svelte";
import { SvelteMap } from "svelte/reactivity";

/**
 * What a session was waiting on when the reader last left it, e.g. "1 approval needed", and
 * when, epoch ms. Only the open session's stream says what it waits on, and the session list
 * carries no pending state, so this is the last thing seen, not a live reading; it may have
 * been answered elsewhere since. Kept in memory only, so a reload forgets it.
 */
export const lastSeenPending = new SvelteMap<string, { label: string; at: number }>();

/**
 * Run as an effect of the open session's id and pending label: the returned teardown runs as the
 * reader leaves, and keeps what it was waiting on. A stream waiting on a person can still be
 * connecting, so that is kept too; only a settled view with nothing pending forgets it, not one
 * still empty while it connects.
 */
export function rememberPending(sessionId: string, label: string | null, connecting: boolean): (() => void) | undefined {
  if (!sessionId) return undefined;
  if (label) return () => lastSeenPending.set(sessionId, { label, at: Date.now() });
  if (!connecting) lastSeenPending.delete(sessionId);
  return undefined;
}

export type RowStatus = { kind: StatusKind; label: string };

/**
 * The open session's status as its own stream reads it, keyed by its id. The Sessions list owns
 * that reading and publishes it here, so every list that draws the session draws it the same.
 */
export const openSessionStatus = new SvelteMap<string, RowStatus>();

/* FAILED, TERMINATED, and TIMED_OUT are the statuses Temporal reports for a workflow that
   stopped on its own, not because a person closed it — and `execution_status` carries that
   for every row, not only the one open in chat. It must not collapse into the same quiet,
   hollow pip as an ordinary closed session: that hid a session a reader never opened from
   reading as anything but idle. Reuses "error", the kind an open session's own stream
   failure already renders, instead of adding a second status system. */
const FAILED_EXECUTION_STATUSES = new Set(["FAILED", "TERMINATED", "TIMED_OUT"]);

export function sessionFailed(session: Session): boolean {
  return Boolean(session.execution_status && FAILED_EXECUTION_STATUSES.has(session.execution_status));
}

/** Temporal no longer has it: the dev server restarted, retention expired, or it was deleted. */
export function sessionGone(session: Session): boolean {
  return session.execution_status === "NOT_FOUND";
}

/**
 * A session row's status: what the list says has ended wins, then the open session's own stream
 * (`open`), then a missing worker, then what it was waiting on when last seen. Runs per rendered
 * row, so `closedIds` must already be a set.
 */
export function sessionRowStatus(session: Session, workerless: ReadonlySet<string>, closedIds: ReadonlySet<string>, open?: RowStatus): RowStatus {
  if (sessionGone(session)) return { kind: "closed", label: "不可用" };
  if (sessionFailed(session)) return { kind: "error", label: "需要处理" };
  if (open?.kind === "closed" || closedIds.has(session.workflow_id) || session.closed) return { kind: "closed", label: "已关闭" };
  if (open) return open;
  /* A state, not a warning: see sessionHeadline. */
  if (workerless.has(session.agent_workflow_type)) return { kind: "idle", label: "无工作进程" };
  const seen = lastSeenPending.get(session.workflow_id);
  if (seen) return { kind: "approval", label: `上次查看时：${seen.label}` };
  return { kind: "idle", label: "进行中" };
}

/** A session's title when it has neither an opening message nor a label. */
export const UNTITLED_SESSION = "未命名会话";

export function sessionTitle(session: Session): string {
  return markdownToText(session.title).trim().replace(/\s+/g, " ") || session.label?.trim() || UNTITLED_SESSION;
}

/** "PydanticAIHelloAgent" → "Pydantic AI Hello Agent": words a kicker's capitals can still be read in. */
export function humanizeWorkflowType(type: string | null | undefined): string {
  return (type ?? "")
    .replace(/[_-]+/g, " ")
    .replace(/([a-z\d])([A-Z])/g, "$1 $2")
    .replace(/([A-Z]+)([A-Z][a-z])/g, "$1 $2")
    .replace(/([A-Za-z])(\d)/g, "$1 $2")
    .replace(/\s+/g, " ")
    .trim();
}

/** The registry's label for an agent, else its workflow type in words; never the raw type. */
export function agentName(agents: readonly AgentDescriptor[], workflowType: string | null | undefined): string {
  return (
    agents.find((agent) => agent.workflow_type === workflowType)?.label?.trim() ||
    humanizeWorkflowType(workflowType) ||
    "智能体"
  );
}

/** How long a connection runs before the headline asks whether the agent's worker is up. */
export const CONNECTING_HINT_AFTER_S = 10;

/**
 * The open session's status word and the kind its hue comes from, picked by one ordered rule so
 * the two can't disagree. A person waiting on an approval outranks "Connecting": the stream stays
 * open while they answer, and that wait is not a connection.
 *
 * `connectingFor` (seconds) puts the wait in the word; past CONNECTING_HINT_AFTER_S it becomes
 * "stuck" with a `hint`, worded as a question: until `/api/status` answers a missing worker with
 * its own error, nothing tells one from a slow connection.
 */
/** Why a session whose workflow Temporal no longer has can be read but not acted on. */
export const SESSION_GONE_TIP = "Temporal 中已找不到该工作流";

export function sessionHeadline(state: {
  closed: boolean;
  /** Temporal no longer has the workflow; implies closed. */
  gone?: boolean;
  /** The workflow stopped on its own: FAILED, TERMINATED or TIMED_OUT. Implies closed. */
  failed?: boolean;
  /** The registry reports no worker polling the agent's task queue. */
  noWorker?: boolean;
  error: boolean;
  pendingLabel: string | null;
  creating: boolean;
  connecting: boolean;
  sending: boolean;
  connectingFor?: number | null;
  taskQueue?: string | null;
}): { kind: StatusKind; label: string; hint?: string } {
  if (state.gone) {
    return { kind: "closed", label: "不可用", hint: `${SESSION_GONE_TIP}。当前显示此浏览器缓存的只读内容。` };
  }
  if (state.failed) return { kind: "error", label: "需要处理" };
  if (state.closed) return { kind: "closed", label: "已关闭" };
  if (state.error) return { kind: "error", label: "需要处理" };
  if (state.pendingLabel) return { kind: "approval", label: state.pendingLabel };
  if (state.creating) return { kind: "starting", label: "正在启动" };
  /* No worker is a state, not a fault, and never outranks what the session is doing. A
     serverless worker that scales to zero is started by the very task the session is waiting
     on, so this says what is true and asks nothing of the reader. */
  const queue = state.taskQueue?.trim();
  const workerHint = `当前没有工作进程监听此智能体的任务队列${queue ? `（${queue}）` : ""}。工作进程启动后，会话会继续。`;
  if (state.connecting && state.noWorker) return { kind: "connecting", label: "等待工作进程", hint: workerHint };
  if (state.connecting) {
    const seconds = Math.floor(state.connectingFor ?? 0);
    if (!(seconds >= 1)) return { kind: "connecting", label: "正在连接" };
    const label = `正在连接 · ${seconds < 60 ? `${seconds}s` : `${Math.floor(seconds / 60)}m ${seconds % 60}s`}`;
    if (seconds < CONNECTING_HINT_AFTER_S) return { kind: "connecting", label };
    const hint = `仍在连接，请确认智能体的工作进程正在运行。${queue ? `任务队列：${queue}。` : ""}`;
    return { kind: "stuck", label, hint };
  }
  if (state.sending) return { kind: "thinking", label: "正在思考" };
  if (state.noWorker) return { kind: "idle", label: "无工作进程", hint: workerHint };
  return { kind: "available", label: "可用" };
}

/** Where `just temporal` (`temporal server start-dev`) serves the `default` namespace. */
export const DEFAULT_TEMPORAL_UI = "http://localhost:8233/namespaces/default/workflows";

/**
 * The Temporal Web UI page for a session's workflow, under a namespace's workflows page: the
 * `?temporal-ui=` query parameter, as the agent_dag studio takes it, else the one the API
 * reports for the session (`temporal_workflows_url`), else the local dev server's. Only http(s)
 * is honored: the value lands in an `href`.
 */
export function temporalWorkflowUrl(workflowId: string, search = "", reported?: string | null): string {
  const base = [new URLSearchParams(search).get("temporal-ui"), reported].map(httpUrl).find(Boolean) ?? DEFAULT_TEMPORAL_UI;
  return `${base.replace(/\/+$/, "")}/${encodeURIComponent(workflowId)}`;
}

function httpUrl(value: string | null | undefined): string | null {
  try {
    const url = new URL(value ?? "");
    return url.protocol === "http:" || url.protocol === "https:" ? url.href : null;
  } catch {
    return null;
  }
}

/**
 * A start time, epoch seconds, worth showing. Before September 2001 (1e9 s) it is a zero or a
 * near-zero placeholder, not a real start: "56y" and a "Jan 1, 1970" group said nothing true.
 */
export function knownStart(timestamp: number): boolean {
  return timestamp >= 1e9 && Number.isFinite(timestamp);
}

const dayFormat = new Intl.DateTimeFormat("zh-CN", { month: "short", day: "numeric", year: "numeric" });

export function sessionDay(timestamp: number, now = new Date()): string {
  if (!knownStart(timestamp)) return "日期未知";
  const date = new Date(timestamp * 1000);
  if (Number.isNaN(date.getTime())) return "日期未知";
  if (date.toDateString() === now.toDateString()) return "今天";
  const yesterday = new Date(now);
  yesterday.setDate(now.getDate() - 1);
  if (date.toDateString() === yesterday.toDateString()) return "昨天";
  return dayFormat.format(date);
}

const relativeFormat = new Intl.RelativeTimeFormat("zh-CN", { numeric: "auto" });
const AGE_UNITS = [
  { seconds: 365 * 86_400, short: "年", unit: "year" },
  { seconds: 7 * 86_400, short: "周", unit: "week" },
  { seconds: 86_400, short: "天", unit: "day" },
  { seconds: 3_600, short: "小时", unit: "hour" },
  { seconds: 60, short: "分钟", unit: "minute" }
] as const;

/**
 * How long ago a session started: "now", "2m", "3h", "4d", "5w", "1y", and the words a screen
 * reader says for it. Blank for a missing, unreadable or placeholder time (`knownStart`), or one
 * more than a minute ahead of the clock: the row's tip still gives the absolute start.
 */
export function sessionAge(createdAt: number, nowMs: number): { short: string; long: string } {
  const seconds = nowMs / 1000 - createdAt;
  if (!knownStart(createdAt) || !Number.isFinite(seconds) || seconds < -60) return { short: "", long: "" };
  const step = AGE_UNITS.find((entry) => seconds >= entry.seconds);
  if (!step) return { short: "刚刚", long: relativeFormat.format(0, "second") };
  const count = Math.floor(seconds / step.seconds);
  return { short: `${count}${step.short}`, long: relativeFormat.format(-count, step.unit) };
}

/** Calls `tick` with the time at each minute boundary until the returned stop is called. */
export function everyMinute(tick: (nowMs: number) => void): () => void {
  let interval: ReturnType<typeof setInterval> | undefined;
  const timeout = setTimeout(() => {
    tick(Date.now());
    interval = setInterval(() => tick(Date.now()), 60_000);
  }, 60_000 - (Date.now() % 60_000));
  return () => {
    clearTimeout(timeout);
    clearInterval(interval);
  };
}

/** The Session Manager's fixed row heights, px: the windowed list's estimates, and its CSS. */
export const SESSION_ROW_HEIGHT = { fine: 28, coarse: 36 } as const;
export const SESSION_HEADING_HEIGHT = 22;
