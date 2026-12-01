<script lang="ts" module>
  import { BookOpen, LayoutGrid, LayoutList, MessageCircle, Rows3, Rows4, Scale } from "@lucide/svelte";
  import { createAtom } from "@tanstack/svelte-store";
  import type { ColumnSizingState } from "@tanstack/svelte-table";
  export const REPO = "https://github.com/temporal-community/temporal-agent-kit";
  export const RELEASES = `${REPO}/releases`;

  const REGISTRY = { python: "PyPI", typescript: "npm" };
  const DOCS = `${REPO}/blob/main`;

  const GUIDES = `${DOCS}/docs/guides`;
  const CAPABILITIES = `${GUIDES}/capabilities.md`;
  const EXAMPLES = `${GUIDES}/examples.md`;

  /* The console's links to the project, on the home desk's status line and in the Sessions
     sidebar's footer menu. `name` is the full name for the tip and a screen reader where the
     label is short. */
  export const RESOURCES = [
    { label: "使用指南", name: "使用指南", href: CAPABILITIES, icon: BookOpen },
    { label: "示例", name: "示例", href: EXAMPLES, icon: LayoutGrid },
    { label: "社区", name: "Slack 社区", href: "https://temporal.io/slack", icon: MessageCircle },
    { label: "MIT", name: "MIT 许可证", href: `${DOCS}/LICENSE`, icon: Scale }
  ];

  /* What the harness does, one card each, linked to the guide section that explains it. Two of
     those headings open with an emoji, whose invisible joiners GitHub keeps in the anchor. The
     docs-drift test checks every section is still there. */
  export const FEATURES = [
    { title: "持久执行", href: `${GUIDES}/capabilities.md#%EF%B8%8F-durable-execution--the-foundation`, body: "每个智能体都是一个 Temporal 工作流。即使工作进程在对话中途崩溃或重新部署，智能体也会从中断处继续执行，避免重复调用工具。" },
    { title: "人工审批", href: `${GUIDES}/capabilities.md#-human-in-the-loop-solved`, body: "可以为任何工具调用设置人工审批。无论等待几秒还是几天，当前轮次的进度都会保存，收到答复后即可继续。" },
    { title: "自动审批", href: `${GUIDES}/approvals.md#auto-mode--letting-code-or-a-model-decide`, body: "由代码或模型按规则审批工具调用。你可以在会话中修改规则，无法确定的调用会交由人工审批。" },
    { title: "代码模式", href: `${GUIDES}/capabilities.md#%E2%80%8D-code-mode--give-the-model-code-not-just-a-call-menu`, body: "模型可以通过一个工具运行 Python 脚本，调用你的工具集。每次宿主调用都作为可审批的持久活动执行。" },
    { title: "类型化组合", href: `${GUIDES}/capabilities.md#-composable-by-construction`, body: "使用 @agent.accepts 声明的处理程序会说明它支持的操作，方便其他智能体通过类型明确的接口调用它。" },
    { title: "统一事件流", href: `${GUIDES}/capabilities.md#-standardized-agents-fully-observable`, body: "每个对话轮次、模型调用、工具调用和审批都会记录在同一条事件流中。你可以在控制台实时查看，也可以稍后回放。" }
  ];

  /* Each SDK's quickstart, as its README has it: "Start the three services" is that README's step
     3, word for word, and the docs-drift test holds the two together. */
  export const SDKS = [
    {
      key: "python",
      label: "Python",
      quickstart: `${DOCS}/python/README.md#quickstart`,
      registry: REGISTRY.python,
      packageName: "temporal-agent-kit",
      packageUrl: "https://pypi.org/project/temporal-agent-kit/",
      prompt:
        "请在当前项目中配置 Temporal Agent Kit 的 Python SDK。先运行 `uvx temporal-agent-kit@latest init my-agent`，再运行 `uv run temporal-agent-kit skills install`。项目尚处于 1.0 之前的阶段，请锁定安装的版本。接着使用 /temporal-agent-kit-python 技能，通过 @agent.defn 将每个智能体声明为 Temporal 工作流，用 @agent.accepts 声明类型化操作的处理程序，用 @agent.activity_tool_defn 声明持久工具。",
      services: [
        { name: "Temporal 服务", command: "temporal server start-dev" },
        { name: "API 与控制台", command: "uv run temporal-agent-kit serve agents.toml" },
        { name: "Python 智能体工作进程", command: "uv run --env-file .env.local python -m my_agent.worker" }
      ]
    },
    {
      key: "typescript",
      label: "TypeScript",
      quickstart: `${DOCS}/typescript/packages/core/README.md#quickstart`,
      registry: REGISTRY.typescript,
      packageName: "@temporalio/agent-kit",
      packageUrl: "https://www.npmjs.com/package/@temporalio/agent-kit",
      prompt:
        "请在当前项目中配置 Temporal Agent Kit 的 TypeScript SDK。先运行 `npx -y -p @temporalio/agent-kit-worker@latest agent-kit init my-agent`，再运行 `npm run agent-kit:skill`。项目尚处于 1.0 之前的阶段，请锁定安装的版本。接着使用 /temporal-agent-kit-typescript 技能，通过 defineAgent 和类型化的 handler() 操作构建智能体工作流，并将其运行在启用了 AgentKitPlugin 的工作进程中。",
      services: [
        { name: "Temporal 服务", command: "temporal server start-dev" },
        { name: "API 与控制台", command: "npm run agent-kit:dev" },
        { name: "TypeScript 智能体工作进程", command: "npm start" }
      ]
    }
  ];

  /* How many agents have no worker to run them: the bay's status, shown in its head. */
  export function agentsWithoutWorker(agents: { worker?: { status?: string } | null }[]): number {
    return agents.filter((agent) => agent.worker?.status === "no_worker").length;
  }

  /* How much each bay row shows, chosen from the bay's pane header and remembered.
     Compact is one line; comfortable puts a line of description under the name; detailed wraps
     it to two. */
  export const BAY_DENSITIES = [
    { key: "compact", label: "紧凑行", icon: Rows4 },
    { key: "comfortable", label: "标准行", icon: Rows3 },
    { key: "detailed", label: "详细行", icon: LayoutList }
  ];
  const DENSITY_KEY = "temporal-agent-ui.bay-density";
  export const bayDensity = $state({ key: (typeof localStorage === "undefined" ? null : localStorage.getItem(DENSITY_KEY)) ?? "comfortable" });
  export function bayDensityAt(): number {
    return Math.max(0, BAY_DENSITIES.findIndex((item) => item.key === bayDensity.key));
  }
  /* The bay's columns in the order and at the widths a reader left them, kept across
     reloads. Table slices the app owns, as the TanStack Store atoms the table writes through. */
  const COLUMNS_KEY = "temporal-agent-ui.bay-columns";
  const keptColumns = (() => {
    try {
      const kept = JSON.parse((typeof localStorage === "undefined" ? null : localStorage.getItem(COLUMNS_KEY)) ?? "null") as { order?: unknown; sizes?: unknown } | null;
      const order = Array.isArray(kept?.order) ? kept.order.filter((item): item is string => typeof item === "string") : [];
      const sizes = Object.fromEntries(
        Object.entries(kept?.sizes && typeof kept.sizes === "object" ? kept.sizes : {}).filter((entry): entry is [string, number] => Number.isFinite(entry[1]))
      );
      return { order, sizes };
    } catch {
      return { order: [], sizes: {} };
    }
  })();
  const bayColumnOrder = createAtom<string[]>(keptColumns.order);
  const bayColumnSizing = createAtom<ColumnSizingState>(keptColumns.sizes);
  if (typeof localStorage !== "undefined") {
    const keep = () => localStorage.setItem(COLUMNS_KEY, JSON.stringify({ order: bayColumnOrder.get(), sizes: bayColumnSizing.get() }));
    bayColumnOrder.subscribe(keep);
    bayColumnSizing.subscribe(keep);
  }

  export function cycleBayDensity(): void {
    bayDensity.key = BAY_DENSITIES[(bayDensityAt() + 1) % BAY_DENSITIES.length].key;
    localStorage.setItem(DENSITY_KEY, bayDensity.key);
  }
</script>

<script lang="ts">
  /**
   * The body of one of the home desk's panes, the desk with no session open, or its status
   * line of links. PaneShell draws the frame and the head; this draws what is in it. The bay
   * and the counts are the server's; features and setup are fixed docs content, and releases
   * are a log kept in this file. Each pane's status rides in its own head, not the status line.
   */
  import { ArrowUpRight, Check, Copy, Package, PanelBottom, Play, Plus, ScrollText } from "@lucide/svelte";
  import type { AgentDescriptor, JsonRecord, Session } from "$lib/api/types";
  import type { AgentRegistryActions } from "$lib/state/agentRegistration";
  import StartSessionDialog, { agentEntries } from "$lib/components/chat/StartSessionDialog.svelte";
  import Chip from "$lib/components/primitives/Chip.svelte";
  import Copyable, { copyText } from "$lib/components/primitives/Copyable.svelte";
  import EmptyState from "$lib/components/primitives/EmptyState.svelte";
  import IconButton from "$lib/components/primitives/IconButton.svelte";
  import DataTable, { type DataColumn } from "$lib/components/primitives/DataTable.svelte";
  import StatusChip from "$lib/components/primitives/StatusChip.svelte";
  import { sessionAge } from "$lib/state/sessionHistory";

  type HomePart = "bay" | "setup" | "releases" | "capabilities" | "status";

  interface Props {
    part: HomePart;
    agents: AgentDescriptor[];
    sessions: Session[];
    starting?: boolean;
    refreshingAgents?: boolean;
    agentsError?: string | null;
    onStart: (workflowType: string, data?: JsonRecord) => void | Promise<void>;
    onRefreshAgents?: () => void | Promise<void>;
    registry?: AgentRegistryActions;
    /** Opens the form that registers agents with the server. */
    onAddAgents?: () => void;
    /** The status line stands in the transport's row, so it carries the drawer's switch too. */
    drawerOpen?: boolean;
    onToggleDrawer?: () => void;
  }

  let {
    part,
    agents,
    sessions,
    starting = false,
    refreshingAgents = false,
    agentsError = null,
    onStart,
    onRefreshAgents,
    registry,
    onAddAgents,
    drawerOpen = false,
    onToggleDrawer
  }: Props = $props();

  const id = $props.id();

  let sdkKey = $state("python");
  const sdk = $derived(SDKS.find((item) => item.key === sdkKey) ?? SDKS[0]);

  let copied = $state(false);
  let copyTimer: ReturnType<typeof setTimeout> | undefined;
  async function copyPrompt(): Promise<void> {
    try {
      await navigator.clipboard.writeText(sdk.prompt);
      copied = true;
      clearTimeout(copyTimer);
      copyTimer = setTimeout(() => (copied = false), 1800);
    } catch {
      /* No clipboard: the prompt is on screen to select. */
    }
  }

  /* Each agent with its running count on the row, so a sort by Running follows the count. */
  type BayRow = ReturnType<typeof agentEntries>[number] & { live: number };
  const activeAgents = $derived(agents.filter((agent) => !agent.retired));
  const bayRows = $derived(agentEntries(activeAgents).map((entry) => ({ ...entry, live: runningByType.get(entry.agent.workflow_type) ?? 0 })));
  const WORKER_LABELS: Record<string, string> = { no_worker: "无工作进程", unknown: "未知" };
  const workerLabel = (row: BayRow) => WORKER_LABELS[row.agent.worker?.status ?? ""] ?? "就绪";
  /* Status first, then the name and its task queue, then the figures, each sized to fit its
     header. Task queue, the least read, drops first in a narrow pane. */
  const BAY_COLUMNS: DataColumn<BayRow>[] = $derived([
    { id: "agent", header: "智能体", value: (row) => row.name, cell: agentCell, rowHeader: true },
    { id: "worker", header: "工作进程", value: workerLabel, cell: workerCell, filter: true, size: 104, minSize: 88, tip: "就绪：工作进程正在轮询该智能体的任务队列，可立即启动会话。\n无工作进程：新会话将等待工作进程接入。" },
    { id: "running", header: "运行中", value: (row) => row.live, cell: runningCell, align: "end", size: 64, tip: "此智能体当前运行的会话数" },
    { id: "queue", header: "任务队列", value: (row) => row.agent.task_queue, cell: queueCell, class: "c-queue", size: 160, minSize: 96, hideBelow: 560, tip: "此智能体的工作进程轮询的 Temporal 任务队列" },
    { id: "seen", header: "最近活跃", value: (row) => row.agent.worker?.last_seen ?? -1, cell: seenCell, align: "end", class: "c-seen", size: 80, tip: "工作进程上次轮询此智能体任务队列的时间" }
  ]);
  const bayActions = (row: BayRow) => [
    { label: "启动会话", icon: Play, run: () => (picked = row.agent.workflow_type) },
    { label: "复制任务队列", icon: Copy, run: () => void copyText(row.agent.task_queue) },
    { label: "复制工作流类型", icon: Copy, run: () => void copyText(row.agent.workflow_type) }
  ];
  const noWorker = $derived(agentsWithoutWorker(activeAgents));
  const running = $derived(sessions.filter((session) => !session.closed).length);

  /* What the server says about an agent's worker, for the tip on its status. */
  function workerTip(agent: AgentDescriptor): string | undefined {
    const worker = agent.worker;
    if (!worker) return undefined;
    if (worker.status === "unknown") return worker.error ?? "服务器无法检查此任务队列";
    if (worker.poller_count === 0) return `当前没有工作进程轮询 ${agent.task_queue}`;
    const seen = worker.last_seen == null ? "" : ` · 最近活跃时间：${sessionAge(worker.last_seen, Date.now()).long}`;
    return `${worker.poller_count} 个工作进程正在轮询${seen}`;
  }

  const runningByType = $derived(
    sessions.reduce((counts, session) => (session.closed ? counts : counts.set(session.agent_workflow_type, (counts.get(session.agent_workflow_type) ?? 0) + 1)), new Map<string, number>())
  );
  /* With nothing listed and a failed request, the console doesn't know whether there is
     anything to list, so it says it couldn't ask rather than that there is nothing. */
  const unreachable = $derived(Boolean(agentsError) && agents.length === 0 && !refreshingAgents);

  /* The agent a row was clicked for, or "" for the whole picker: New session's own dialog. */
  let picked = $state<string | null>(null);

</script>

{#if part === "capabilities"}
  <div class="stack home-pane">
    <ul class="scroll caps">
      {#each FEATURES as feature (feature.title)}
        <li><a class="cap" href={feature.href} target="_blank" rel="noopener noreferrer"><h3>{feature.title} <ArrowUpRight class="cap-go" size={12} aria-hidden="true" /></h3><p>{feature.body}</p></a></li>
      {/each}
    </ul>
  </div>
{:else if part === "bay"}
  <div class="stack home-pane">
    {#if agentsError && !unreachable}<p class="error" role="alert">{agentsError}</p>{/if}
    {#if unreachable}
      <EmptyState title="无法连接服务器。" >
        <p class="error-detail">{agentsError}</p>
        {#if onRefreshAgents}<Chip fill="bare" onclick={() => void onRefreshAgents?.()}>重试</Chip>{/if}
      </EmptyState>
    {:else if bayRows.length === 0}
      <EmptyState title={refreshingAgents ? "正在加载智能体…" : "尚未注册智能体。"} >
        {#if !refreshingAgents}<p>导入 agents.toml 或逐个填写信息即可将智能体添加到此服务器。配置指南说明了如何编写智能体并启动其工作进程。</p>{/if}
        <div class="row-of empty-actions">
          {#if onAddAgents && !refreshingAgents}
            <Chip fill="solid" tone="accent" onclick={onAddAgents}>
              {#snippet lead()}<Plus size={13} aria-hidden="true" />{/snippet}
              添加智能体
            </Chip>
          {/if}
          {#if onRefreshAgents}
            <Chip fill="bare" disabled={refreshingAgents} onclick={() => void onRefreshAgents?.()}>{refreshingAgents ? "正在检查…" : "重新检查"}</Chip>
          {/if}
        </div>
      </EmptyState>
    {:else}
      <DataTable
        class={`bay-cols density-${bayDensity.key}`}
        label="智能体"
        rows={bayRows}
        columns={BAY_COLUMNS}
        rowKey={(row) => row.agent.key}
        rowProps={(row) => ({ "aria-haspopup": "dialog", title: row.summary || undefined })}
        onRowClick={(row) => (picked = row.agent.workflow_type)}
        rowActions={bayActions}
        columnOrder={bayColumnOrder}
        columnSizing={bayColumnSizing}
      />
    {/if}
  </div>
{:else if part === "setup"}
  <div class="stack home-pane">
    <div class="scroll setup">
      <div class="setup-group">
        <div class="setup-bar">
          {@render sdkToggle(sdk.key, (key) => (sdkKey = key))}
        </div>
        <!-- The copy button sits in the block it copies, as the console's code blocks keep theirs. -->
        <figure class="prompt-box">
          <figcaption class="prompt-head">
            <span class="kicker" id={`${id}-prompt`}>智能体提示词</span>
            <Chip fill="solid" tone="accent" size="xs" onclick={copyPrompt} aria-describedby={`${id}-prompt`}>
              {#snippet lead()}{#if copied}<Check size={12} aria-hidden="true" />{:else}<Copy size={12} aria-hidden="true" />{/if}{/snippet}
              {copied ? "已复制" : "复制"}
            </Chip>
          </figcaption>
          <p class="prompt">{sdk.prompt}</p>
        </figure>
      </div>
      <div class="setup-group">
      <section class="run" aria-labelledby="home-run">
        <div class="run-head">
          <h3 class="kicker" id="home-run">启动三个服务</h3>
          <Chip fill="bare" tone="accent" toned href={sdk.quickstart} aria-label={`${sdk.label} 快速入门`}>快速入门 <ArrowUpRight size={12} aria-hidden="true" /></Chip>
        </div>
        <p class="run-note">在项目目录下打开三个终端，各运行一条命令。</p>
        <ol class="run-steps">
          {#each sdk.services as service, i (service.command)}
            <li>
              <span class="kicker">{i + 1}</span>
              <span class="service">
                <span class="service-name">{service.name}</span>
                <Copyable value={service.command} label={`复制${service.name}命令`}><code>{service.command}</code></Copyable>
              </span>
            </li>
          {/each}
        </ol>
      </section>
      </div>
    </div>
  </div>
{:else if part === "releases"}
  <!-- Where each package's versions are published, rather than a list of them typed in here:
       the registries and GitHub always have the current one. -->
  <div class="stack home-pane">
    <div class="thead link-cols" aria-hidden="true"><span>前往</span><span></span></div>
    <ol class="scroll table link-cols">
      {#each SDKS as item (item.key)}
        <li><a class="trow" href={item.packageUrl} target="_blank" rel="noopener noreferrer"><span class="c-main fade-end"><Package class="row-icon" size={14} aria-hidden="true" /><span class="t-name">{item.label}</span> <span class="t-desc">{item.registry} 上的 {item.packageName}</span></span><ArrowUpRight size={12} aria-hidden="true" /></a></li>
      {/each}
      <li><a class="trow" href={RELEASES} target="_blank" rel="noopener noreferrer"><span class="c-main fade-end"><ScrollText class="row-icon" size={14} aria-hidden="true" /><span class="t-name">版本说明</span> <span class="t-desc">在 GitHub 上查看两个 SDK 的所有版本</span></span><ArrowUpRight size={12} aria-hidden="true" /></a></li>
    </ol>
  </div>
{:else}
  <footer class="home-status" aria-label="状态">
    <nav class="resources" aria-label="资源">
      {#each RESOURCES as link (link.href)}
        {@const Icon = link.icon}
        <Chip size="xs" fill="bare" href={link.href} aria-label={link.name} title={link.name}>
          {#snippet lead()}<Icon size={12} aria-hidden="true" />{/snippet}
          <span class="status-label">{link.label}</span>
        </Chip>
      {/each}
    </nav>
    {#if onToggleDrawer}
      <IconButton
        label={drawerOpen ? "关闭底部抽屉" : "打开底部抽屉"}
        tip={drawerOpen ? "关闭底部抽屉\nD" : "打开底部抽屉\nD"}
        pressed={drawerOpen}
        onclick={onToggleDrawer}
      >
        <PanelBottom size={14} />
      </IconButton>
    {/if}
  </footer>
{/if}

<!-- The bay's cells; DataTable draws the rows and the header around them. -->
{#snippet agentCell(row: BayRow)}
  <span class="c-main fade-end" dir="auto"><span class="t-head"><span class="t-name">{row.name}</span>{#if row.agent.init_data?.required}{" "}<span class="kicker t-needs">需要初始数据</span>{/if}</span> <span class="t-desc">{row.summary || row.agent.workflow_type}</span></span>
{/snippet}

{#snippet runningCell(row: BayRow)}
  <span class={["count", row.live > 0 && "live"]}>{row.live.toLocaleString()}</span>
{/snippet}

{#snippet workerCell(row: BayRow)}
  {@const status = row.agent.worker?.status}
  <span class="c-worker" data-tip={workerTip(row.agent)}>
    <StatusChip plain label={workerLabel(row)} kind={status === "no_worker" ? "stuck" : status === "unknown" ? "idle" : "available"} />
  </span>
{/snippet}

{#snippet seenCell(row: BayRow)}
  {@const seen = row.agent.worker?.last_seen}
  {#if seen == null}
    <span class="count">—</span>
  {:else}
    {@const age = sessionAge(seen, Date.now())}
    <span class="count" title={age.long}>{age.short}</span>
  {/if}
{/snippet}

{#snippet queueCell(row: BayRow)}
  <span class="c-queue-text kicker fade-end" dir="auto">{row.agent.task_queue}</span>
{/snippet}

<!-- Setup's SDK switch. -->
{#snippet sdkToggle(chosen: string, choose: (key: string) => void)}
  <div class="row-of sdk-switch" role="group" aria-label="SDK">
    {#each SDKS as item (item.key)}
      <Chip size="xs" fill="bare" active={item.key === chosen} aria-pressed={item.key === chosen} onclick={() => choose(item.key)}>{item.label}</Chip>
    {/each}
  </div>
{/snippet}

{#if picked !== null}
  <StartSessionDialog
    {agents}
    preferredAgentType={picked || undefined}
    {starting}
    refreshing={refreshingAgents}
    error={agentsError}
    onRefresh={onRefreshAgents}
    {onStart}
    {registry}
    onClose={() => (picked = null)}
  />
{/if}

<style>
  /* Each body fills its pane at height: 100%, as the desk's do, and scrolls inside it. No
     pinned footers: stacked panes would lose a row of height to each. */
  .stack,
  .scroll {
    flex: 1 1 0;
    display: flex;
    flex-direction: column;
    min-height: 0;
    min-width: 0;
  }

  .stack {
    height: 100%;
  }

  .scroll {
    overflow-y: auto;
    scrollbar-gutter: stable;
  }

  /* One SDK is always chosen: it is outlined, as the header's toggles are when on, and the other
     is bare text, so the pair reads as a choice rather than two filters. */
  .sdk-switch :global(.chip.bare.active) {
    border-color: var(--border-strong);
    background: transparent;
    color: var(--text-1);
  }

  .row-of {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: var(--gap-sm);
  }

  .empty-actions {
    justify-content: center;
  }

  .error {
    margin: 0;
    padding: var(--gap-sm) var(--pane-inset);
    color: var(--error);
    font-size: var(--font-sm);
    overflow-wrap: anywhere;
  }

  /* Raised a pixel so the first row's rules land on the pane head's bottom border rather
     than drawing a second line just under it. */
  /* One, two, three or six columns: counts that divide the six cards, so every row is full
     and its rules run the pane's width. */
  .caps {
    display: grid;
    grid-template-columns: minmax(0, 1fr);
    align-content: start;
    gap: 0 var(--gutter);
    margin: -1px 0 0;
    padding: 0 calc(var(--gutter) - var(--scrollbar-size)) 0 var(--gutter);
    list-style: none;
  }

  .cap {
    display: grid;
    align-content: start;
    gap: var(--gap-xs);
    padding: var(--gutter) 0;
    border-top: 1px solid var(--border);
    color: inherit;
    text-decoration: none;
  }

  .cap:focus-visible {
    outline: 2px solid var(--focus-ring);
    outline-offset: -2px;
  }

  /* The way to the guide, shown where a pointer can hover only once it does. */
  .cap :global(.cap-go) {
    color: var(--accent);
    vertical-align: -1px;
  }

  @media (hover: hover) and (pointer: fine) {
    .cap :global(.cap-go) {
      opacity: 0;
    }

    .cap:is(:hover, :focus-visible) :global(.cap-go) {
      opacity: 1;
    }

    .cap:hover h3 {
      color: var(--accent);
    }
  }

  .cap h3 {
    margin: 0;
    color: var(--text-1);
    font-size: var(--font-lg);
    font-weight: 500;
  }

  .cap p {
    margin: 0;
    color: var(--text-3);
    font-size: var(--font-md);
    line-height: 1.5;
  }

  /* ---------- Bay: a DataTable ----------
     One line a row under a header, read top to bottom like the Temporal Web UI's workflow list. */
  .error-detail {
    color: var(--error);
    overflow-wrap: anywhere;
  }

  .c-main,
  .c-queue-text {
    display: block;
  }

  .c-main {
    color: var(--text-1);
    unicode-bidi: plaintext;
  }

  .t-name {
    font-weight: 500;
  }

  .t-desc {
    color: var(--text-3);
  }

  .count {
    color: var(--text-4);
    font-family: var(--font-mono);
    font-variant-numeric: tabular-nums;
  }

  .count.live {
    color: var(--accent-soft);
  }

  .c-worker :global(.chip) {
    height: auto;
  }

  .t-needs {
    color: var(--text-2);
  }

  /* ---------- Row density ---------- */
  /* Comfortable and detailed put the description on its own line under the name; the other
     cells keep to the name's line, the first baseline. Comfortable's one line still fades. */
  .home-pane :global(:is(.density-comfortable, .density-detailed) .trow > *) {
    padding-block: var(--gap-sm);
  }

  .home-pane :global(:is(.density-comfortable, .density-detailed) .c-main) {
    display: grid;
    gap: var(--gap-2xs);
  }

  .home-pane :global(.density-detailed .c-main) {
    white-space: normal;
    animation: none;
    -webkit-mask-image: none;
    mask-image: none;
  }

  .home-pane :global(.density-detailed .t-desc) {
    display: -webkit-box;
    -webkit-box-orient: vertical;
    -webkit-line-clamp: 2;
    line-clamp: 2;
    overflow: hidden;
    line-height: 1.45;
  }

  /* ---------- Releases' rows of links ---------- */
  .link-cols {
    --cols: minmax(0, 1fr) 1rem;
  }

  .thead.link-cols,
  .link-cols .trow {
    display: grid;
    grid-template-columns: var(--cols);
    gap: var(--gutter);
    align-items: center;
  }

  .thead.link-cols {
    flex: none;
    padding: var(--gap-sm) var(--pane-inset);
    border-bottom: 1px solid var(--border);
    color: var(--text-3);
    font-family: var(--font-mono);
    font-size: var(--label-size);
    font-weight: var(--label-weight);
    letter-spacing: var(--label-tracking);
    text-transform: uppercase;
  }

  .table.link-cols {
    display: block;
    margin: 0;
    padding: 0 calc(var(--pane-inset) - var(--scrollbar-size)) 0 var(--pane-inset);
    list-style: none;
  }

  .link-cols .trow {
    width: 100%;
    min-height: var(--control-height);
    padding: var(--gap-xs) 0;
    border: 0;
    border-bottom: 1px solid var(--border);
    background: transparent;
    color: inherit;
    font: inherit;
    font-size: var(--font-md);
    text-align: start;
    text-decoration: none;
    cursor: pointer;
  }

  .link-cols .c-main {
    display: flex;
    align-items: center;
    gap: var(--gap-sm);
    white-space: nowrap;
  }

  .link-cols :global(.row-icon) {
    flex: none;
    color: var(--text-3);
  }

  /* ---------- Setup ---------- */
  .setup {
    gap: calc(2 * var(--gutter));
    padding: var(--pane-inset);
    padding-inline-end: calc(var(--pane-inset) - var(--scrollbar-size));
  }

  /* The SDK switch and its links share one line; the links wrap under it when narrow. */
  .setup-bar {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: var(--gap-sm);
  }

  /* Quiet, as EmptyState's quick start is: it is text to hand an agent, not code to read, so
     it skips the violet code-block surface. Its caption and copy button sit in a head strip
     inside the border. */
  .prompt-box {
    flex: none;
    margin: 0;
    border: 1px solid var(--border);
    background: var(--surface-2);
  }

  .prompt-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: var(--gap-sm);
    padding: var(--gap-sm) var(--gap-sm) 0 var(--gap-lg);
  }

  .prompt-head .kicker {
    color: var(--text-4);
  }

  .prompt {
    max-height: 26vh;
    margin: 0;
    padding: var(--gap-md) var(--gap-lg) var(--gap-lg);
    overflow: auto;
    color: var(--text-2);
    font-size: var(--font-md);
    line-height: 1.55;
    overflow-wrap: anywhere;
  }

  .run {
    display: grid;
    gap: var(--gap-lg);
  }

  .run h3 {
    margin: 0;
  }

  .run-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: var(--gap-sm);
  }

  .run-steps {
    display: grid;
    gap: var(--gap-lg);
    margin: 0;
    padding: 0;
    list-style: none;
  }

  .run-note {
    margin: calc(-1 * var(--gap-md)) 0 0;
    color: var(--text-3);
    font-size: var(--font-sm);
  }

  .run-steps li {
    display: flex;
    gap: var(--gap-md);
    align-items: baseline;
    min-width: 0;
  }

  .service {
    display: grid;
    gap: var(--gap-xs);
    min-width: 0;
  }

  .service-name {
    color: var(--text-3);
    font-size: var(--font-sm);
  }

  .run-steps code {
    color: var(--text-1);
    font-family: var(--font-mono);
    font-size: var(--font-code);
    overflow-wrap: anywhere;
  }

  /* ---------- Status line: in the transport's row, drawn as the transport is ---------- */
  /* A status line, not a transport: it holds a line of small text and links, so it is
     slimmer than the session's transport row it stands in for. */
  .home-status {
    position: relative;
    z-index: 5;
    display: flex;
    align-items: center;
    gap: var(--gap-md);
    min-width: 0;
    padding: var(--gap-xs) var(--gutter);
    border-top: 1px solid var(--border);
    background: color-mix(in srgb, var(--surface-1) 92%, var(--surface-0));
  }

  /* On a narrow window the links scroll sideways rather than pushing the page wider. */
  .resources {
    flex: 1 1 auto;
    display: flex;
    justify-content: safe flex-end;
    gap: var(--gap-md);
    min-width: 0;
    overflow-x: auto;
  }

  /* ---------- Responsive to the pane, not the window ----------
     A home pane is a desk pane: it can be a tall narrow column in the rail, a short wide
     strip in the drawer, folded, or dragged anywhere between. Each one reads its own box,
     both ways, the way the desk's panes read theirs, at the desk's own breakpoints. */
  .home-pane {
    container: home-pane / size;
  }

  .setup-group {
    display: flex;
    flex-direction: column;
    gap: var(--gutter);
    min-width: 0;
  }

  @container home-pane (width >= 520px) {
    .caps {
      grid-template-columns: repeat(2, minmax(0, 1fr));
    }
  }

  @container home-pane (width >= 780px) {
    .caps {
      grid-template-columns: repeat(3, minmax(0, 1fr));
    }
  }

  @container home-pane (width >= 1560px) {
    .caps {
      grid-template-columns: repeat(6, minmax(0, 1fr));
    }
  }

  /* The status line: icons alone for the links when the row is narrow; each keeps its name
     for a screen reader and in the tip. */
  .home-status {
    container: home-status / inline-size;
  }

  @container home-status (width < 640px) {
    .resources .status-label {
      display: none;
    }
  }
</style>
