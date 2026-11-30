<script lang="ts">
  import Chip from "$lib/components/primitives/Chip.svelte";
  import Select from "$lib/components/primitives/Select.svelte";
  import { datasetItems, evaluationError, evaluationRequest, type ImportTable } from "./evaluationDataset";
  import ResourceTableUpload from "./ResourceTableUpload.svelte";

  interface Props { agent: string; initialFile?: File; onCreated: (name: string, count: number) => void; onCancel: () => void; }
  let { agent, initialFile, onCreated, onCancel }: Props = $props();
  const uid = $props.id();
  let name = $state("");
  let input = $state("");
  let expected = $state("");
  let table = $state.raw<ImportTable | null>(null);
  let error = $state("");
  let busy = $state(false);

  function setTable(parsed: ImportTable | null, filename: string) {
    table = parsed;
    error = "";
    if (!parsed) return;
    if (!name && filename) name = agent + "/" + filename.replace(/\.(xlsx|csv|json)$/i, "");
    const columns = parsed.columns;
    if (!columns.includes(input)) input = columns.includes("input") ? "input" : columns[0] ?? "";
    if (!columns.includes(expected) || expected === input) {
      expected = columns.includes("expected") && input !== "expected" ? "expected" : columns.find(key => key !== input) ?? "";
    }
  }

  const preview = $derived.by(() => {
    if (!table) return { items: [], error: "" };
    try {
      return { items: datasetItems(table, input, expected), error: "" };
    } catch (reason) {
      return { items: [], error: evaluationError(reason) };
    }
  });

  async function createDataset() {
    if (busy || !name.trim() || !preview.items.length) return;
    busy = true;
    error = "";
    try {
      const saved = await evaluationRequest<{ name: string; count: number }>("datasets", { name: name.trim(), items: preview.items });
      onCreated(saved.name, saved.count);
    } catch (reason) {
      error = evaluationError(reason);
    } finally {
      busy = false;
    }
  }
</script>

<section class="editor" aria-labelledby={uid}>
  <h4 id={uid}>新建数据集</h4>
  <label>数据集名称<input class="form-control" bind:value={name} disabled={busy} placeholder={agent + "/售后问答回归"} /></label>
  <ResourceTableUpload {initialFile} onTable={setTable} disabled={busy} />
  {#if table}
    <div class="columns">
      <div><label for={uid + "-in"}>输入列</label><Select id={uid + "-in"} options={table.columns} bind:value={input} disabled={busy} /></div>
      <div><label for={uid + "-out"}>期望输出列</label><Select id={uid + "-out"} options={table.columns} bind:value={expected} disabled={busy} /></div>
    </div>
    {#if preview.error}<p role="alert">{preview.error}</p>
    {:else}
      <table><caption>预览前 {Math.min(5, preview.items.length)} 条，共 {preview.items.length} 条</caption>
        <thead><tr><th>输入 · {input}</th><th>期望输出 · {expected}</th></tr></thead>
        <tbody>{#each preview.items.slice(0, 5) as item}<tr><td>{item.input}</td><td>{item.expected}</td></tr>{/each}</tbody>
      </table>
    {/if}
  {/if}
  {#if error}<p role="alert">{error}</p>{/if}
  <div class="actions">
    <Chip fill="quiet" disabled={busy} onclick={onCancel}>取消新建</Chip>
    <Chip fill="solid" tone="accent" disabled={busy || !name.trim() || !preview.items.length} onclick={createDataset}>创建数据集</Chip>
  </div>
</section>

<style>
  .editor { display: grid; gap: var(--gap-md); padding: var(--pane-inset); background: var(--surface-2); border: 1px solid var(--border); }
  h4, p { margin: 0; }
  label, .columns > div { display: grid; gap: var(--gap-xs); min-width: 0; }
  .columns { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 150px), 1fr)); gap: var(--gap-md); }
  .actions { display: flex; flex-wrap: wrap; gap: var(--gap-sm); }
  table { width: 100%; table-layout: fixed; border-collapse: collapse; }
  caption, th, td { text-align: start; padding: var(--gap-xs); overflow-wrap: anywhere; }
  td { border-top: 1px solid var(--border); white-space: pre-wrap; }
  caption { color: var(--text-2); }
  [role="alert"] { color: var(--error); }
</style>
