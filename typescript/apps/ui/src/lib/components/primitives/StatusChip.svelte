<script lang="ts" module>
  import type { ChipTone } from "$lib/components/primitives/Chip.svelte";

  export type StatusKind =
    | "idle"
    | "available"
    | "starting"
    | "connecting"
    | "thinking"
    | "planning"
    | "reasoning"
    | "model"
    | "tool"
    | "approval"
    | "retrying"
    | "stuck"
    | "delegating"
    | "queued"
    | "blocked"
    | "closed"
    | "complete"
    | "error";

  const statusLabels: Record<string, string> = {
    idle: "空闲",
    available: "可用",
    starting: "启动中",
    connecting: "连接中",
    thinking: "思考中",
    planning: "规划中",
    reasoning: "推理中",
    model: "模型",
    tool: "工具",
    approval: "等待审批",
    retrying: "重试中",
    stuck: "停滞",
    delegating: "委派中",
    queued: "已排队",
    blocked: "受阻",
    closed: "已关闭",
    complete: "已完成",
    error: "错误",
    annotated: "已标注",
    approved: "已批准",
    awaiting: "等待中",
    cancelled: "已取消",
    captured: "已记录",
    claimed: "已接收",
    delivered: "已送达",
    denied: "已拒绝",
    done: "已完成",
    dropped: "已丢弃",
    evaluating: "评估中",
    failed: "失败",
    finished: "已结束",
    flowing: "传输中",
    joined: "已加入",
    replied: "已回复",
    requested: "已请求",
    running: "运行中",
    started: "已开始",
    stopped: "已停止",
    streaming: "生成中",
    unavailable: "不可用",
    unknown: "未知",
    unreached: "未到达",
    waiting: "等待中",
    approve: "批准",
    deny: "拒绝",
    escalate: "转人工",
    ok: "成功",
    dispatched: "已分发",
    pending: "待处理",
    rejected: "已拒绝",
    superseded: "已取代",
    degraded: "详情缺失"
  };

  export function statusLabel(value: string): string {
    const [state, count] = value.split(" ×");
    const label = state && Object.hasOwn(statusLabels, state) ? statusLabels[state] : null;
    return label ? (count ? `${label} ×${count}` : label) : value;
  }

  /**
   * One status, one hue, wherever it is drawn. Exported because a status is not
   * always a chip: the session anchor spends it on a single pip, and a second
   * hand-written mapping would be one drift away from a green pip beside a red
   * chip describing the same run.
   */
  export const STATUS_TONES: Record<StatusKind, ChipTone> = {
    idle: "neutral",
    available: "success",
    starting: "accent",
    connecting: "accent",
    thinking: "accent",
    planning: "accent",
    reasoning: "model",
    model: "model",
    tool: "tool",
    /* Waiting on a person, not on a slot. --live is reserved for "this needs
       you" and an approval is the purest case of it — the run is stopped until
       someone answers — so it cannot sit in --queue beside a queued turn, which
       is waiting on capacity and needs nobody. The rest of the app already
       reads it this way: the pane accent, the pane headline pip, and the chat
       pane's "needs you" indicator all put approvals in --live. */
    approval: "live",
    retrying: "retry",
    /* Joins approvals in the "a person should look at this" register. */
    stuck: "live",
    delegating: "reasoning",
    queued: "queue",
    blocked: "error",
    closed: "neutral",
    complete: "success",
    error: "error"
  };
</script>

<script lang="ts">
  import {
    AlertTriangle,
    RotateCcw,
    BrainCircuit,
    CheckCircle2,
    CircleDot,
    GitBranch,
    Hourglass,
    Network,
    Radio,
    ShieldAlert,
    Sparkles,
    Wrench,
    XCircle
  } from "@lucide/svelte";
  import Chip, { type ChipFill, type ChipSize } from "$lib/components/primitives/Chip.svelte";

  interface Props {
    label: string;
    kind?: StatusKind;
    detail?: string | null;
    active?: boolean;
    /** Tightens padding and the icon without leaving the control row. */
    compact?: boolean;
    /**
     * Defaults to the content row. Chip height says where you are: 22px inside a
     * pane, 28px in the app chrome. Only the topbar passes "sm".
     */
    size?: ChipSize;
    /** "quiet" drops the box and keeps the hue, for a status inside something pressable. */
    fill?: ChipFill;
    /**
     * Only the coloured word: no box and no glyph, for a header whose band is
     * already tinted by the state and whose title carries the glyph (StateGlyph).
     */
    plain?: boolean;
  }

  let {
    label,
    kind = "idle",
    detail = null,
    active = false,
    compact = false,
    size = "xs",
    fill = "filled",
    plain = false
  }: Props = $props();

  const ICONS: Record<StatusKind, typeof CircleDot> = {
    idle: CircleDot,
    available: CheckCircle2,
    starting: Hourglass,
    connecting: Radio,
    thinking: Sparkles,
    planning: Sparkles,
    reasoning: BrainCircuit,
    model: BrainCircuit,
    tool: Wrench,
    approval: ShieldAlert,
    retrying: RotateCcw,
    stuck: AlertTriangle,
    delegating: Network,
    queued: GitBranch,
    blocked: AlertTriangle,
    closed: XCircle,
    complete: CheckCircle2,
    error: XCircle
  };

  const ANIMATED_KINDS: StatusKind[] = [
    "connecting",
    "thinking",
    "reasoning",
    "tool",
    "delegating",
    /* A retry is in motion by definition; a stuck one has stopped being news. */
    "retrying"
  ];

  const Icon = $derived(ICONS[kind]);
  const animated = $derived(active || ANIMATED_KINDS.includes(kind));
  const iconSize = $derived(compact || size === "xs" ? 12 : 13);
</script>

{#if plain}
  <Chip tone={STATUS_TONES[kind]} {size} fill="quiet" toned dense>
    <span class="status-text word">{statusLabel(label)}</span>
  </Chip>
{:else}
  <Chip tone={STATUS_TONES[kind]} {size} {fill} toned={fill !== "filled"} {active} ring={active} dense={compact}>
    {#snippet lead()}
      <span class={`status-icon ${animated ? "animated" : ""}`}>
        <Icon size={iconSize} />
      </span>
    {/snippet}
    <span class="status-text">{statusLabel(label)}</span>
    {#if detail && !compact}
      <span class="status-detail">{detail}</span>
    {/if}
  </Chip>
{/if}

<style>
  .status-text {
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
  }

  /* The filled chip's mix toward --text-1: a bare hue sits on a band tinted by that same
     hue, and --accent there measured 4.06:1. */
  .status-text.word {
    color: color-mix(in srgb, currentColor 82%, var(--text-1));
  }

  .status-detail {
    max-width: 120px;
    overflow: hidden;
    color: var(--text-3);
    font-size: inherit;
    font-weight: 700;
    text-overflow: ellipsis;
  }

  .status-icon {
    display: inline-flex;
    align-items: center;
    justify-content: center;
  }

  .status-icon.animated {
    animation: status-breathe 900ms var(--ease-in-out, ease-in-out) infinite;
  }

  @keyframes status-breathe {
    0%, 100% {
      opacity: 0.55;
    }
    50% {
      opacity: 1;
    }
  }

  @media (prefers-reduced-motion: reduce) {
    .status-icon.animated {
      animation: none;
      opacity: 0.85;
    }
  }
</style>
