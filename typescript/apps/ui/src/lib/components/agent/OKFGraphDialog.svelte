<script lang="ts">
  import { untrack } from "svelte";
  import { formatTimestamp, plural } from "$lib/state/replayLog";
  import { RefreshCw, Search, X } from "@lucide/svelte";
  import Chip from "$lib/components/primitives/Chip.svelte";
  import MarkdownMessage from "$lib/components/chat/MarkdownMessage.svelte";
  import OKFGraphView from "./OKFGraphView.svelte";
  import type { FileChunk, FileViewRequest, OKFGraph, OKFGraphRequest } from "$lib/api/types";
  import { contentBytes, decodeText, formatSize, type MountView } from "$lib/state/fileMounts";
  import {
    colorOf,
    linksOf,
    stripFrontmatter,
    typeColors,
    type WalkedGraph
  } from "$lib/state/okfGraph";

  /**
   * An OKF bundle mount's whole graph, beside the selected concept. Built like the file
   * viewer: a modal dialog over a scrim.
   *
   * The graph is the bundle as it is in its store NOW, walked by the filesystem's
   * `okf_graph` activity, not the files this session touched (the pane's tree) and not the
   * bundle as of the cursor. The dialog says so, and warns when the cursor is behind the
   * live edge.
   *
   * A walk reads the whole bundle, so it runs only when needed: on opening, unless the last
   * walk (`cached`) was taken since the mount's state last changed, and on Reload.
   */
  interface Props {
    mount: MountView;
    live: boolean;
    onOkfGraph: (request: OKFGraphRequest) => Promise<OKFGraph>;
    onViewFile: (request: FileViewRequest) => Promise<FileChunk>;
    onJumpToLive?: () => void;
    onClose: () => void;
    /** The mount's last walk, shown without walking again while it is current. */
    cached?: WalkedGraph | null;
    /** Called with each walk, for the caller to pass back as `cached` next time. */
    onWalked?: (walked: WalkedGraph) => void;
    selectedId?: string | null;
  }

  let {
    mount,
    live,
    onOkfGraph,
    onViewFile,
    onJumpToLive,
    onClose,
    cached = null,
    onWalked,
    selectedId = $bindable(null)
  }: Props = $props();

  let dialog = $state<HTMLDialogElement | null>(null);
  let searchInput = $state<HTMLInputElement | null>(null);
  /* The search takes focus, not Reload, the first button, which showModal() would give it to. */
  $effect(() => {
    if (!dialog || dialog.open) return;
    dialog.showModal();
    searchInput?.focus();
  });

  // ---------------------------------------------------------------- the graph

  let graph = $state<OKFGraph | null>(untrack(() => cached?.graph ?? null));
  let loading = $state(false);
  let graphError = $state<string | null>(null);
  let walks = 0;

  async function walk(): Promise<void> {
    const source = mount.source;
    if (!source || loading) return;
    const stateVersion = mount.stateVersion;
    const request = ++walks;
    loading = true;
    graphError = null;
    try {
      const walked = await onOkfGraph({ source });
      if (request === walks) {
        graph = walked;
        onWalked?.({ graph: walked, stateVersion });
      }
    } catch (error) {
      if (request === walks) graphError = error instanceof Error ? error.message : String(error);
    } finally {
      if (request === walks) loading = false;
    }
  }

  // On opening, or once the mount first records its source while the dialog is open.
  const walkable = $derived(mount.source !== null);
  $effect(() => {
    if (!walkable) return;
    untrack(() => {
      if (cached?.stateVersion !== mount.stateVersion) void walk();
    });
  });
  // A walk that finishes after the dialog closes is dropped.
  $effect(() => () => {
    walks += 1;
  });

  const colors = $derived(typeColors(graph?.concepts ?? []));
  const types = $derived(
    [...colors.keys()].map((type) => ({
      type,
      count: graph?.concepts.filter((c) => c.type === type).length ?? 0
    }))
  );

  let query = $state("");
  let hiddenTypes = $state<string[]>([]);

  function toggleType(type: string) {
    hiddenTypes = hiddenTypes.includes(type)
      ? hiddenTypes.filter((t) => t !== type)
      : [...hiddenTypes, type];
  }

  // ---------------------------------------------------------------- the selected concept

  const concept = $derived(graph?.concepts.find((c) => c.id === selectedId) ?? null);
  const related = $derived(graph && selectedId ? linksOf(graph, selectedId) : null);
  const titleOf = (id: string) => graph?.concepts.find((c) => c.id === id)?.title ?? id;

  let body = $state<{ path: string; text: string | null; size: number } | null>(null);
  let bodyError = $state<string | null>(null);
  let reads = 0;

  const bodyToken = $derived(
    concept && mount.source ? `${concept.path}\u0000${graph?.walked_at ?? 0}` : null
  );

  $effect(() => {
    const token = bodyToken;
    const path = untrack(() => concept?.path);
    const source = untrack(() => mount.source);
    const request = ++reads;
    body = null;
    bodyError = null;
    if (token === null || !path || !source) return;
    onViewFile({ source, path })
      .then((chunk) => {
        if (request !== reads) return;
        const text = decodeText(contentBytes(chunk.content, chunk.encoding));
        body = { path, text: text === null ? null : stripFrontmatter(text), size: chunk.size };
      })
      .catch((error) => {
        if (request === reads) bodyError = error instanceof Error ? error.message : String(error);
      });
  });

  const tierLabel = {
    unverified: "未验证",
    "machine-confirmed": "机器已确认",
    "human-reviewed": "人工已确认"
  } as const;
</script>

<dialog
  bind:this={dialog}
  class="okf-graph"
  aria-label={`${mount.mount} 知识图谱`}
  onclose={onClose}
  onclick={(event) => {
    if (event.target === dialog) dialog?.close();
  }}
>
  <header class="surface-head">
    <div class="head-name">
      <h2 class="head-title" title={`${mount.mount} 知识图谱`}>{mount.mount} 知识图谱</h2>
      <p class="head-subtitle">
        {#if graph}
          {plural(graph.concepts.length, "个概念")} · {plural(graph.links.length, "条链接")}
          {#if graph.truncated}<span class="truncated"> · 知识包超出读取上限，仅显示部分内容。</span>{/if}
        {:else if loading}
          正在读取知识包…
        {/if}
      </p>
    </div>
    <!-- Never `disabled` mid-walk: a disabled button drops its focus to <body>, inside an open
         modal. It says it is busy instead, and a press while it is does nothing. -->
    <button
      type="button"
      class="head-button"
      aria-label="重新加载图谱"
      aria-disabled={loading}
      data-tip="重新扫描知识包"
      data-tip-below
      data-tip-align="end"
      disabled={!mount.source}
      onclick={() => void walk()}
    ><RefreshCw size={13} aria-hidden="true" /></button>
    <button
      type="button"
      class="head-button"
      aria-label="关闭图谱"
      data-tip="关闭图谱"
      data-tip-below
      data-tip-align="end"
      onclick={() => dialog?.close()}
    ><X size={14} aria-hidden="true" /></button>
  </header>

  <div class="graph-body">

    <p class="provenance">
      存储中知识包的 <strong>当前内容</strong>{graph
        ? `，读取于 ${formatTimestamp(graph.walked_at)}`
        : ""}，包含所有概念。
    </p>
    {#if !live}
      <div class="scrubbed callout-warning" role="note">
        <p>
          你正在回放较早的会话记录。图谱显示当前内容，可能包含智能体后来才写入的记忆。
        </p>
        {#if onJumpToLive}
          <Chip label="跳至最新步骤" tone="accent" size="xs" onclick={onJumpToLive} />
        {/if}
      </div>
    {/if}

    <div class="columns">
      <section class="canvas" aria-label="图谱">
        <div class="filters">
          <label class="field">
            <Search size={14} aria-hidden="true" />
            <input
              bind:this={searchInput}
              type="search"
              placeholder="搜索标题、ID 或标签"
              aria-label="搜索概念"
              bind:value={query}
            />
          </label>
          <div class="types" role="group" aria-label="概念类型">
            {#each types as { type, count } (type)}
              {@const shown = !hiddenTypes.includes(type)}
              <Chip fill="quiet" size="xs" active={shown} aria-pressed={shown} onclick={() => toggleType(type)}>
                {#snippet lead()}<span class="swatch" style={`--node: ${colorOf(colors, type)}`}></span>{/snippet}
                {type}&nbsp;<span class="count">{count}</span>
              </Chip>
            {/each}
          </div>
        </div>
        <div class="stage">
          {#if graphError}
            <p class="callout-warning">{graphError}</p>
          {:else if !mount.source}
            <p class="hint">
              本会话访问挂载点后，控制台即可找到知识包并显示图谱。
            </p>
          {:else if loading && !graph}
            <p class="hint">正在读取知识包…</p>
          {:else if graph && graph.concepts.length === 0}
            <p class="hint">知识包中暂无概念。</p>
          {:else if graph}
            <OKFGraphView {graph} {colors} {query} {hiddenTypes} bind:selectedId />
          {/if}
        </div>
      </section>

      <aside class="concept" aria-live="polite">
        {#if !selectedId}
          <p class="hint">选择要阅读的概念。</p>
        {:else if !concept}
          <h3>{selectedId}</h3>
          <p class="hint">
            其他概念链接到了这里，但知识包中尚无
            <code>{selectedId}.md</code>.
          </p>
        {:else}
          <h3>{concept.title}</h3>
          <p class="path">{mount.mount}/{concept.path} <span class="size">{formatSize(concept.size)}</span></p>
          <div class="facts">
            <Chip label={concept.type} size="sm" fill="quiet" />
            {#if concept.status !== "stable"}<Chip label={concept.status} size="sm" fill="quiet" />{/if}
            {#if concept.stale}<Chip label="已过期" size="sm" fill="quiet" />{/if}
            <Chip label={tierLabel[concept.trust_tier]} size="sm" fill="quiet" />
          </div>
          {#if concept.description}<div class="description"><MarkdownMessage text={concept.description} compact /></div>{/if}
          {#if concept.tags.length > 0}
            <p class="tags">{#each concept.tags as tag, i (i)}<span class="tag">{tag}</span>{/each}</p>
          {/if}
          {#if concept.problem}
            <p class="callout-warning">{concept.problem}</p>
          {/if}

          {#if related && (related.linksTo.length > 0 || related.citedBy.length > 0)}
            <div class="links">
              {#if related.linksTo.length > 0}
                <h4>链接到</h4>
                <ul>
                  {#each related.linksTo as link (link.target)}
                    <li>
                      <button type="button" class="link" onclick={() => (selectedId = link.target)}>
                        {titleOf(link.target)}{#if link.dangling}<span class="ghost-note"> （尚未编写）</span>{/if}
                      </button>
                    </li>
                  {/each}
                </ul>
              {/if}
              {#if related.citedBy.length > 0}
                <h4>被引用于</h4>
                <ul>
                  {#each related.citedBy as link (link.source)}
                    <li>
                      <button type="button" class="link" onclick={() => (selectedId = link.source)}>
                        {titleOf(link.source)}
                      </button>
                    </li>
                  {/each}
                </ul>
              {/if}
            </div>
          {/if}

          <div class="contents">
            {#if bodyError}
              <p class="callout-warning">{bodyError}</p>
            {:else if !body || body.path !== concept.path}
              <p class="hint">读取中…</p>
            {:else if body.text === null}
              <p class="hint">二进制文件，无法预览。</p>
            {:else}
              <MarkdownMessage text={body.text} />
            {/if}
          </div>
        {/if}
        {#if related && !concept && related.citedBy.length > 0}
          <div class="links">
            <h4>被引用于</h4>
            <ul>
              {#each related.citedBy as link (link.source)}
                <li>
                  <button type="button" class="link" onclick={() => (selectedId = link.source)}>
                    {titleOf(link.source)}
                  </button>
                </li>
              {/each}
            </ul>
          </div>
        {/if}
      </aside>
    </div>
  </div>
</dialog>

<style>
  .okf-graph {
    container: okf-graph / inline-size;
    display: flex;
    flex-direction: column;
    width: min(1320px, calc(100% - var(--gutter) * 4));
    height: min(880px, calc(100% - var(--gutter) * 4));
    padding: 0;
    overflow: hidden;
    border: 1px solid color-mix(in srgb, var(--accent) 72%, var(--text-1) 6%);
    background: color-mix(in srgb, var(--accent) 9%, var(--surface-2));
    color: var(--text-1);
    box-shadow: var(--shadow-modal);
  }

  .okf-graph::backdrop {
    background: var(--overlay-scrim);
  }

  .graph-body {
    flex: 1;
    min-width: 0;
    min-height: 0;
    display: flex;
    flex-direction: column;
    gap: var(--gap-md);
    padding: var(--gutter);
  }

  .head-title {
    max-width: 60%;
    margin: 0;
  }

  .truncated {
    color: var(--warning);
  }

  .head-button[aria-disabled="true"] {
    opacity: var(--disabled-opacity);
    cursor: default;
  }

  .provenance {
    margin: 0;
    color: var(--text-2);
    font-size: var(--font-sm);
    line-height: 1.45;
  }

  .scrubbed {
    display: grid;
    gap: var(--gap-sm);
    justify-items: start;
  }

  .scrubbed p {
    margin: 0;
  }

  .columns {
    flex: 1;
    min-height: 0;
    display: grid;
    grid-template-columns: minmax(0, 1fr) minmax(280px, 380px);
    gap: var(--gutter);
  }

  .canvas {
    min-width: 0;
    min-height: 0;
    display: flex;
    flex-direction: column;
    gap: var(--gap-sm);
  }

  .filters {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: var(--gap-sm);
  }

  .filters > .field {
    flex: 0 1 240px;
    min-width: 140px;
  }

  .types {
    display: flex;
    flex-wrap: wrap;
    gap: var(--gap-xs);
  }

  .swatch {
    display: block;
    width: 9px;
    height: 9px;
    border-radius: 50%;
    background: var(--node);
  }

  .count {
    color: var(--text-4);
  }

  .stage {
    flex: 1;
    min-height: 0;
    display: flex;
    border: 1px solid var(--border);
    background: var(--surface-0);
    overflow: hidden;
  }

  .stage > :global(svg) {
    flex: 1;
  }

  .stage > .hint,
  .stage > .callout-warning {
    margin: var(--gutter-tight);
  }

  .concept {
    min-height: 0;
    overflow: auto;
    display: flex;
    flex-direction: column;
    gap: var(--gap-sm);
    padding-left: var(--gutter-tight);
    border-left: 1px solid var(--border);
  }

  /* A phone can't hold the graph beside a 280px reading column: stack them. */
  @container okf-graph (max-width: 40rem) {
    .columns {
      grid-template-columns: minmax(0, 1fr);
      grid-template-rows: minmax(0, 1fr) minmax(0, 1fr);
    }

    .concept {
      padding-left: 0;
      border-left: 0;
      border-top: 1px solid var(--border);
    }
  }

  .concept h3 {
    margin: 0;
    font-size: var(--font-lg);
    overflow-wrap: anywhere;
  }

  .concept h4 {
    margin: var(--gap-xs) 0 0;
    color: var(--text-3);
    font-size: var(--font-xs);
    font-weight: var(--label-weight);
    letter-spacing: var(--label-tracking);
    text-transform: uppercase;
  }

  .path {
    margin: 0;
    color: var(--text-2);
    font-family: var(--font-mono);
    font-size: var(--font-sm);
    overflow-wrap: anywhere;
  }

  .size {
    color: var(--text-4);
    font-family: var(--font-sans);
    font-size: var(--font-2xs);
  }

  .facts,
  .tags {
    display: flex;
    flex-wrap: wrap;
    gap: var(--gap-xs);
    margin: 0;
  }

  .tag {
    padding: 1px 6px;
    border-radius: var(--radius-chip);
    background: var(--surface-1);
    color: var(--text-3);
    font-size: var(--font-xs);
  }

  .description {
    margin: 0;
    color: var(--text-1);
    font-size: var(--font-sm);
    line-height: 1.45;
  }

  .links ul {
    margin: 0;
    padding: 0;
    list-style: none;
  }

  .link {
    padding: 2px 0;
    border: 0;
    background: none;
    color: var(--accent);
    font-size: var(--font-sm);
    text-align: left;
    cursor: pointer;
  }

  .ghost-note {
    color: var(--text-4);
  }

  .contents {
    flex: 1 0 auto;
    padding: var(--gutter-tight);
    border: 1px solid var(--border);
    background: var(--surface-0);
  }

  .hint {
    margin: 0;
    color: var(--text-3);
    font-size: var(--font-sm);
  }
</style>
