<script lang="ts">
  import { onMount } from "svelte";
  import Chip from "$lib/components/primitives/Chip.svelte";
  import Select from "$lib/components/primitives/Select.svelte";
  import { evaluationError, importTable, type ImportTable } from "./evaluationDataset";
  import { readResourceWorkbook, type ResourceWorkbook } from "./resourceWorkbook";

  interface Props {
    onTable: (table: ImportTable | null, filename: string) => void;
    initialFile?: File;
    disabled?: boolean;
  }
  let { onTable, initialFile, disabled = false }: Props = $props();
  const uid = $props.id();
  let filename = $state("");
  let source = $state("");
  let workbook = $state.raw<ResourceWorkbook | null>(null);
  let sheet = $state("");
  let error = $state("");
  let loading = $state(false);
  let generation = 0;
  let controller: AbortController | undefined;
  let headerRow = $state<number | undefined>(1);
  let startRow = $state<number | undefined>(2);
  let rowCount = $state<number | undefined>(50);

  function invalidate() {
    generation++;
    controller?.abort();
    loading = false;
    error = "";
    onTable(null, filename);
  }

  onMount(() => {
    if (initialFile) void loadFile(initialFile);
    return () => { generation++; controller?.abort(); };
  });

  async function previewSheet() {
    if (!workbook) return;
    invalidate();
    const current = generation;
    controller = new AbortController();
    loading = true;
    try {
      const range = workbook.windowed ? { header: Number(headerRow), start: Number(startRow), count: Number(rowCount) } : undefined;
      const table = await workbook.table(sheet, range, controller.signal);
      if (current === generation) onTable(table, filename);
    } catch (reason) {
      if (current === generation) error = evaluationError(reason);
    } finally {
      if (current === generation) loading = false;
    }
  }

  function selectSheet(name: string) {
    sheet = name;
    if (workbook?.windowed) invalidate();
    else void previewSheet();
  }

  function parseText(text: string) {
    source = text;
    error = "";
    try {
      onTable(text.trim() ? importTable(text) : null, filename);
    } catch (reason) {
      error = evaluationError(reason);
      onTable(null, filename);
    }
  }

  function paste(text: string) {
    invalidate();
    workbook = null;
    sheet = "";
    filename = "";
    parseText(text);
  }

  async function loadFile(file: File) {
    filename = file.name;
    invalidate();
    const current = generation;
    workbook = null;
    source = "";
    error = "";
    sheet = "";
    loading = true;
    try {
      if (/\.xlsx$/i.test(file.name)) {
        const parsed = await readResourceWorkbook(file);
        if (current !== generation) return;
        workbook = parsed;
        headerRow = 1;
        startRow = 2;
        rowCount = 50;
        selectSheet(workbook.sheets[0]);
      } else if (/\.(csv|json)$/i.test(file.name)) {
        const text = await file.text();
        if (current === generation) parseText(text);
      } else {
        throw new Error("请选择 .xlsx、.csv 或 .json 文件。");
      }
    } catch (reason) {
      if (current === generation) error = reason instanceof Error && !("code" in reason)
        ? reason.message : "文件读取失败，请检查文件格式并重新选择。";
    } finally {
      if (current === generation) loading = false;
    }
  }

  function chooseFile(event: Event) {
    const target = event.currentTarget as HTMLInputElement;
    const file = target.files?.[0];
    target.value = "";
    if (file) void loadFile(file);
  }
</script>

<div class="upload">
  <label>上传 Excel、CSV 或 JSON 文件<input type="file" accept=".xlsx,.csv,.json" {disabled} onchange={chooseFile} /></label>
  {#if filename}<span class="filename">{filename}</span>{/if}
  {#if loading}<span role="status">正在读取文件…</span>{/if}
  {#if workbook}
    <div class="sheet"><label for={uid + "-sheet"}>工作表</label>
      <Select id={uid + "-sheet"} options={workbook.sheets} value={sheet} {disabled}
        onchange={(event) => selectSheet(event.currentTarget.value)} />
    </div>
    {#if workbook.windowed}
      <p>大工作簿按 Excel 行号分段导入。仅保存所选范围内的非空行，无表头的列按列字母显示。</p>
      <div class="range">
        <label>表头行<input class="form-control" type="number" min="1" max="1048575" bind:value={headerRow} {disabled} oninput={invalidate} /></label>
        <label>首条数据行<input class="form-control" type="number" min="2" max="1048576" bind:value={startRow} {disabled} oninput={invalidate} /></label>
        <label>读取行数<input class="form-control" type="number" min="1" max="500" bind:value={rowCount} {disabled} oninput={invalidate} /></label>
      </div>
      <div><Chip fill="quiet" disabled={disabled || loading} onclick={previewSheet}>预览所选行</Chip></div>
    {/if}
  {/if}
  <label>粘贴 CSV 或 JSON 数据<textarea class="form-control" rows="3" {disabled} value={source}
    oninput={(event) => paste(event.currentTarget.value)}></textarea></label>
  {#if error}<p role="alert">{error}</p>{/if}
</div>

<style>
  .upload { display: grid; gap: var(--gap-sm); min-width: 0; }
  .range { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 90px), 1fr)); gap: var(--gap-sm); }
  p { margin: 0; }
  label, .sheet { display: grid; gap: var(--gap-xs); min-width: 0; }
  input { max-width: 100%; }
  textarea.form-control { height: auto; resize: vertical; }
  .filename { color: var(--text-2); overflow-wrap: anywhere; }
  [role="alert"] { margin: 0; color: var(--error); }
</style>
