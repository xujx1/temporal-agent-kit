<script lang="ts">
  import { X } from "@lucide/svelte";
  import { onMount, untrack } from "svelte";
  import Chip from "$lib/components/primitives/Chip.svelte";
  import Select from "$lib/components/primitives/Select.svelte";
  import EvaluationDatasetEditor from "./EvaluationDatasetEditor.svelte";
  import { evaluationError, evaluationRequest, type DatasetItem } from "./evaluationDataset";

  type Source = "prompt" | "skill";
  interface Binding { skill: string; prompt: string; dataset: string; scorer: string; instruction_source?: Source }
  interface ManagedSkill { name: string; versions: number[] }
  interface Arm { arm: string; session: string; version: number; hits?: number; total?: number }
  interface Snapshot {
    instruction_source?: Source; model?: string; skill_sha256?: string; tool_sha256?: string;
    dataset_sha256?: string; dataset_as_of?: string; prompt_sha256?: string[]; scorer?: string; score_sha256?: string;
  }
  interface Run {
    id: string; status: string; skill: string; dataset: string; prompt: string; instruction_source?: Source;
    versions: [number, number]; arms: Arm[]; error?: string; snapshot?: Snapshot;
  }
  const scorers = [
    { value: "policy_reply", label: "策略回复评分" },
    { value: "text_exact", label: "文本完全匹配" },
    { value: "label_exact", label: "标签集合完全匹配" }
  ];
  const statuses: Record<string, string> = {
    queued: "排队中", preparing: "准备中", running: "运行中", exporting: "导出中", completed: "已完成", failed: "失败", interrupted: "已中断"
  };
  const activeStatuses = ["queued", "preparing", "running", "exporting"];

  const sourceOptions = [{ value: "skill", label: "托管 Skill" }, { value: "prompt", label: "Prompt" }];

  interface Props { agent: string; onClose: () => void; initialFile?: File }
  let { agent, onClose, initialFile }: Props = $props();
  const uid = $props.id();
  let dialog: HTMLDialogElement;
  let catalog = $state<{ prompts: string[]; datasets: string[] }>({ prompts: [], datasets: [] });
  let bindings = $state<Binding[]>([]);
  let runs = $state<Run[]>([]);
  let managedSkills = $state.raw<ManagedSkill[]>([]);
  let loadingSkills = $state(true);
  let skillsError = $state("");
  let source = $state<Source>("skill");
  let skill = $state("");
  let prompt = $state("");
  let dataset = $state("");
  let scorer = $state("policy_reply");
  let versionA = $state<number | undefined>(1);
  let versionB = $state<number | undefined>(2);
  let tab = $state<"settings" | "runs">("settings");
  let creating = $state(untrack(() => !!initialFile));
  let editorFile = $state.raw(untrack(() => initialFile));
  let loading = $state(true);
  let busy = $state(false);
  let error = $state("");
  let runError = $state("");
  let notice = $state("");
  let loaded = $state(false);
  let previewOpen = $state(false);
  const requestSignal = new AbortController();
  let runQuery = 0;
  let pendingStart: { key: string; requestId: string } | null = null;
  const bindingPath = $derived("bindings/" + encodeURIComponent(agent));
  const saved = $derived(bindings.find(item => (item.instruction_source ?? "prompt") === source &&
    item.skill === skill.trim() && item.dataset === dataset && item.prompt === prompt && item.scorer === scorer));
  const selectedSkill = $derived(source === "skill" ? managedSkills.find(item => item.name === prompt) : undefined);
  const versions = $derived(selectedSkill?.versions ?? []);
  const versionOptions = $derived(versions.map(version => ({ value: String(version), label: "v" + version })));
  let managedA = $derived(String(versions.at(-2) ?? versions.at(-1) ?? ""));
  let managedB = $derived(versions.length >= 2 ? String(versions.at(-1)) : "");
  const selectedA = $derived(source === "skill" ? Number(managedA) : versionA);
  const selectedB = $derived(source === "skill" ? Number(managedB) : versionB);
  const validVersions = $derived(selectedA !== selectedB && (source === "skill"
    ? !loadingSkills && !skillsError && versions.includes(Number(selectedA)) && versions.includes(Number(selectedB))
    : Number.isSafeInteger(selectedA) && Number.isSafeInteger(selectedB) && Number(selectedA) > 0 && Number(selectedB) > 0));
  const canSave = $derived(!!skill.trim() && !!prompt && !!dataset && !saved &&
    (source === "prompt" || (!!selectedSkill && versions.length > 0 && !loadingSkills && !skillsError)));
  const preview = $derived(previewOpen && dataset
    ? evaluationRequest<{items: DatasetItem[]}>("datasets?" + new URLSearchParams({ name: dataset }), undefined, requestSignal.signal)
    : null);

  function changeSource(value: string) {
    source = value === "skill" ? "skill" : "prompt";
    prompt = notice = "";
  }

  function selectBinding(binding: Binding) {
    source = binding.instruction_source ?? "prompt";
    skill = binding.skill;
    prompt = binding.prompt;
    dataset = binding.dataset;
    scorer = binding.scorer;
    notice = "";
  }

  async function loadSettings() {
    loading = true;
    error = "";
    try {
      const [available, response] = await Promise.all([
        evaluationRequest<typeof catalog>("catalog", undefined, requestSignal.signal),
        evaluationRequest<{ bindings: Binding[] }>(bindingPath, undefined, requestSignal.signal)
      ]);
      catalog = available;
      bindings = response.bindings;
      if (!loaded && bindings.length) selectBinding(bindings[0]);
      loaded = true;
    } catch (reason) {
      if (!requestSignal.signal.aborted) error = evaluationError(reason);
    } finally {
      loading = false;
    }
  }

  async function loadSkills() {
    loadingSkills = true;
    skillsError = "";
    try {
      const result = await evaluationRequest<{ skills: ManagedSkill[] }>("managed-skills", undefined, requestSignal.signal);
      managedSkills = result.skills;
    } catch (reason) {
      if (!requestSignal.signal.aborted) skillsError = evaluationError(reason);
    } finally {
      loadingSkills = false;
    }
  }

  async function loadRuns() {
    const query = ++runQuery;
    try {
      const result = await evaluationRequest<{ runs: Run[] }>("runs?" + new URLSearchParams({ agent }), undefined, requestSignal.signal);
      if (query !== runQuery) return;
      runs = result.runs;
      runError = "";
    } catch (reason) {
      if (query === runQuery && !requestSignal.signal.aborted) runError = evaluationError(reason);
    }
  }

  onMount(() => {
    dialog.showModal();
    void loadSettings();
    void loadSkills();
    let timer: ReturnType<typeof setTimeout>;
    async function poll() {
      await loadRuns();
      if (!requestSignal.signal.aborted) timer = setTimeout(poll, runs.some(run => activeStatuses.includes(run.status)) ? 2000 : 10000);
    }
    void poll();
    return () => {
      requestSignal.abort();
      clearTimeout(timer);
    };
  });

  function closeDatasetEditor() {
    creating = false;
    editorFile = undefined;
  }

  function datasetCreated(name: string, count: number) {
    catalog.datasets = [...new Set([...catalog.datasets, name])];
    dataset = name;
    closeDatasetEditor();
    notice = `已创建「${name}」，共 ${count} 条样本。`;
  }

  async function saveBinding() {
    if (busy || !canSave) return;
    busy = true;
    error = notice = "";
    try {
      await evaluationRequest(bindingPath, { skill: skill.trim(), prompt, dataset, scorer, instruction_source: source });
      const result = await evaluationRequest<{ bindings: Binding[] }>(bindingPath);
      bindings = result.bindings;
      notice = "绑定已保存。";
    } catch (reason) {
      error = evaluationError(reason);
    } finally {
      busy = false;
    }
  }

  async function startRun(resume?: string) {
    if (busy || (!resume && (!saved || !validVersions))) return;
    busy = true;
    error = runError = notice = "";
    try {
      const request = {
        agent, skill: skill.trim(), dataset, versions: [selectedA, selectedB],
        prompt: saved?.prompt, instruction_source: saved?.instruction_source ?? "prompt"
      };
      const key = JSON.stringify([request, saved?.scorer]);
      if (!resume && pendingStart?.key !== key) {
        pendingStart = typeof globalThis.crypto?.randomUUID === "function" ? { key, requestId: crypto.randomUUID() } : null;
      }
      const run = resume
        ? await evaluationRequest<Run>("runs/" + encodeURIComponent(resume) + "/resume", {})
        : await evaluationRequest<Run>("runs", { ...request, request_id: pendingStart?.requestId });
      pendingStart = null;
      runQuery++;
      runs = [run, ...runs.filter(item => item.id !== run.id)];
      tab = "runs";
      await loadRuns();
    } catch (reason) {
      if (resume) runError = evaluationError(reason);
      else error = evaluationError(reason);
    } finally {
      busy = false;
    }
  }
</script>

<dialog bind:this={dialog} aria-label="评估配置" onclose={onClose} onkeydown={(event) => event.stopPropagation()}>
  <header class="surface-head">
    <div class="head-name"><h2 class="head-title">评估配置</h2><p class="head-subtitle" title={agent}>{agent}</p></div>
    <button type="button" class="head-button" aria-label="关闭评估配置" onclick={() => dialog.close()}><X size={14} aria-hidden="true" /></button>
  </header>
  <nav aria-label="评估视图">
    <Chip fill="quiet" active={tab === "settings"} aria-pressed={tab === "settings"} onclick={() => (tab = "settings")}>绑定与运行</Chip>
    <Chip fill="quiet" active={tab === "runs"} aria-pressed={tab === "runs"} onclick={() => { tab = "runs"; void loadRuns(); }}>实验记录（{runs.length}）</Chip>
  </nav>
  <div class="body">
    {#if tab === "settings"}
      {#if loading}<p role="status">正在读取评估配置…</p>{/if}
      {#if loaded}
        {#if bindings.length}
          <section><h3>此 Agent 已绑定的资源</h3><div class="bindings">
            {#each bindings as binding}
              <Chip fill="quiet" active={saved === binding} onclick={() => selectBinding(binding)}>{binding.skill} · {binding.instruction_source === "skill" ? "托管 Skill" : "Prompt"} · {binding.prompt} · {binding.dataset} · {scorers.find(s => s.value === binding.scorer)?.label ?? binding.scorer}</Chip>
            {/each}
          </div></section>
        {/if}
        <section><h3>Skill 评估绑定</h3>
          <div class="fields">
            <label>Skill 名称<input class="form-control" bind:value={skill} placeholder="输入本地 Skill 适配器名称" /></label>
            <div><label for={uid + "-source"}>指令来源</label><Select id={uid + "-source"} options={sourceOptions} value={source} onchange={event => changeSource(event.currentTarget.value)} /></div>
            {#if source === "skill"}
              <div><label for={uid + "-managed"}>托管 Skill</label><Select id={uid + "-managed"} options={managedSkills.map(item => item.name)} bind:value={prompt} disabled={loadingSkills || !!skillsError} placeholder="选择托管 Skill" /></div>
            {:else}
              <div><label for={uid + "-prompt"}>Prompt</label><Select id={uid + "-prompt"} options={catalog.prompts} bind:value={prompt} placeholder="选择 Prompt" /></div>
            {/if}
            <div><label for={uid + "-dataset"}>Dataset</label><Select id={uid + "-dataset"} options={catalog.datasets} bind:value={dataset} placeholder="选择数据集" /></div>
            <div><label for={uid + "-scorer"}>评分方式</label><Select id={uid + "-scorer"} options={scorers} bind:value={scorer} /></div>
          </div>
          <p class="muted">
            {#if scorer === "policy_reply"}期望输出填写政策主题。回复非空且成功调用对应主题的 lookup_policy 工具时记为命中。
            {:else if scorer === "label_exact"}期望输出填写标签，多个标签用中文分号分隔。返回的 hits 标签集合完全相同时记为命中。
            {:else}忽略两端空白后，回复与期望输出完全相同时记为命中。{/if}
          </p>
          {#if source === "skill"}
            {#if loadingSkills}<p role="status">正在读取托管 Skill…</p>
            {:else if skillsError}<p role="alert">{skillsError}</p>
            {:else if !managedSkills.length}<p class="muted">暂无托管 Skill。发布 Skill 版本后可刷新列表。</p>
            {:else if prompt && !selectedSkill}<p role="alert">列表中找不到已绑定的托管 Skill「{prompt}」，请刷新或重新选择。</p>{/if}
          {:else if !catalog.prompts.length}<p class="muted">暂无可选 Prompt。</p>{/if}
          <div class="actions">
            <Chip fill="quiet" disabled={!dataset} aria-expanded={previewOpen} onclick={() => (previewOpen = !previewOpen)}>{previewOpen ? "收起样本" : "查看样本"}</Chip>
            {#if source === "skill"}<Chip fill="quiet" disabled={loadingSkills || busy} onclick={loadSkills}>刷新托管 Skill</Chip>{/if}
            <Chip fill="quiet" disabled={creating || busy} onclick={() => { creating = true; notice = ""; }}>新建数据集</Chip>
          </div>
          {#if preview}
            {#await preview}<p role="status">正在读取样本…</p>
            {:then data}<table><caption>预览前 {Math.min(data.items.length, 5)} 条，共 {data.items.length} 条</caption>
              <thead><tr><th>输入</th><th>期望输出</th></tr></thead>
              <tbody>{#each data.items.slice(0, 5) as row}<tr><td>{row.input}</td><td>{row.expected}</td></tr>{/each}</tbody>
            </table>
            {:catch reason}<p role="alert">{evaluationError(reason)}</p>{/await}
          {/if}
          {#if creating}
            <EvaluationDatasetEditor {agent} initialFile={editorFile} onCreated={datasetCreated} onCancel={closeDatasetEditor} />
          {/if}
          <div><Chip fill="solid" tone="accent" disabled={busy || !canSave} onclick={saveBinding}>保存绑定</Chip></div>
          {#if notice}<p role="status">{notice}</p>{/if}
        </section>
        <section><h3>A/B 评估</h3>
          <p class="muted">{saved ? "两个版本将使用相同的数据集和评分方式。" : "保存上方绑定后即可比较两个版本。"}</p>
          <div class="fields">
            {#if source === "skill"}
              <div><label for={uid + "-a"}>版本 A</label><Select id={uid + "-a"} options={versionOptions} bind:value={managedA} disabled={!versions.length || loadingSkills || !!skillsError} placeholder="选择版本 A" /></div>
              <div><label for={uid + "-b"}>版本 B</label><Select id={uid + "-b"} options={versionOptions} bind:value={managedB} disabled={!versions.length || loadingSkills || !!skillsError} placeholder="选择版本 B" /></div>
            {:else}
              <label>版本 A<input class="form-control" type="number" min="1" step="1" bind:value={versionA} /></label>
              <label>版本 B<input class="form-control" type="number" min="1" step="1" bind:value={versionB} /></label>
            {/if}
          </div>
          {#if source === "skill"}
            {#if selectedSkill && !loadingSkills && !skillsError && versions.length < 2}<p class="muted">A/B 评估需要该 Skill 至少发布两个版本。</p>
            {:else if versions.length >= 2 && managedA === managedB}<p role="alert">请选择两个不同的 Skill 版本。</p>{/if}
          {:else if !validVersions}<p role="alert">请输入两个不同的正整数版本号。</p>{/if}
          <div><Chip fill="solid" tone="accent" disabled={busy || !saved || !validVersions} onclick={() => startRun()}>开始 A/B 评估</Chip></div>
        </section>
      {/if}
      {#if error}<p role="alert">{error}</p><div><Chip fill="quiet" disabled={loading || busy} onclick={loadSettings}>重新读取配置</Chip></div>{/if}
    {:else}
      <section><div class="section-head"><h3>实验记录</h3><Chip fill="quiet" onclick={loadRuns}>刷新记录</Chip></div>
        {#if runError}<p role="alert">{runError}</p>{/if}
        {#if !runs.length && !runError}<p class="muted">暂无实验记录。</p>{/if}
        {#each runs as run (run.id)}
          {@const resourceLabel = (run.instruction_source ?? run.snapshot?.instruction_source) === "skill" ? "托管 Skill" : "Prompt"}
          <article>
            <div class="section-head"><h4>{run.skill}</h4><span>{statuses[run.status] ?? run.status}</span></div>
            <p>{resourceLabel} · {run.prompt} · v{run.versions[0]} / v{run.versions[1]} · {run.dataset}</p><small>实验 ID · {run.id}</small>
            {#if run.arms.length}
              <table><thead><tr><th>实验组</th><th>版本</th><th>命中 / 总数</th><th>会话</th></tr></thead>
                <tbody>{#each run.arms as arm}<tr><td>{arm.arm}</td><td>v{arm.version}</td><td>{#if arm.hits !== undefined && arm.total !== undefined}{arm.hits} / {arm.total}{arm.total ? ' · ' + (100 * arm.hits / arm.total).toFixed(1) + '%' : ''}{:else}待评分{/if}</td>
                  <td>{#if arm.session}<a href={'/?s=' + encodeURIComponent(arm.session)} title={arm.session}>打开会话</a>{:else}待创建{/if}</td>
                </tr>{/each}</tbody>
              </table>
            {/if}
            <div><Chip fill="quiet" href={'/evaluation-observability/' + encodeURIComponent(run.id)} target="_blank" rel="noopener noreferrer">查看评分与 Trace</Chip></div>
            {#if run.snapshot && Object.keys(run.snapshot).length}
              <details><summary>版本凭据</summary><dl>
                {#each [["模型",run.snapshot.model],["Skill SHA-256",run.snapshot.skill_sha256],["工具 SHA-256",run.snapshot.tool_sha256],["Dataset SHA-256",run.snapshot.dataset_sha256],["数据集版本时间",run.snapshot.dataset_as_of],["评分方式",run.snapshot.scorer],["评分 SHA-256",run.snapshot.score_sha256]] as [label, value]}
                  {#if value}<dt>{label}</dt><dd>{value}</dd>{/if}
                {/each}
                {#each run.snapshot.prompt_sha256 ?? [] as hash, i}<dt>{resourceLabel} v{run.versions[i]} SHA-256</dt><dd>{hash}</dd>{/each}
              </dl></details>
            {/if}
            {#if run.error}<p role="alert">{run.error}</p>{/if}
            {#if run.status === "interrupted" || run.status === "failed"}<div><Chip fill="quiet" disabled={busy} onclick={() => startRun(run.id)}>恢复实验</Chip></div>{/if}
          </article>
        {/each}
      </section>
    {/if}
  </div>
</dialog>

<style>
  dialog {
    width: min(720px, calc(100% - var(--gutter) * 2)); max-height: 88dvh; padding: 0;
    box-sizing: border-box; border: 1px solid var(--border-strong); background: var(--surface-1);
    color: var(--text-1); box-shadow: var(--shadow-modal); overflow: hidden;
  }
  dialog[open] { display: flex; flex-direction: column; }
  dialog::backdrop { background: var(--overlay-scrim); }
  header, nav { flex: none; }
  nav, .actions, .bindings, .section-head { display: flex; flex-wrap: wrap; align-items: center; gap: var(--gap-sm); }
  nav { padding: var(--gap-sm) var(--pane-inset); border-bottom: 1px solid var(--border); }
  .section-head { justify-content: space-between; }
  .body { display: grid; gap: var(--pane-inset); padding: var(--pane-inset); overflow: auto; }
  section, article { display: grid; gap: var(--gap-md); min-width: 0; }
  section + section, article { border-top: 1px solid var(--border); padding-top: var(--pane-inset); }
  h2, h3, h4, p, dl, dd { margin: 0; }
  h3 { font-size: 1rem; }
  .fields { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 230px), 1fr)); gap: var(--gap-md); }
  .fields > label, .fields > div { display: grid; gap: var(--gap-xs); min-width: 0; }
  .muted, small, dt, caption { color: var(--text-2); }
  [role="alert"] { color: var(--error); }
  p, small, dd, h4 { overflow-wrap: anywhere; }
  table { table-layout: fixed; width: 100%; border-collapse: collapse; }
  caption, th, td { text-align: start; padding: var(--gap-xs); overflow-wrap: anywhere; }
  td { white-space: pre-wrap; border-top: 1px solid var(--border); }
  a { color: inherit; text-decoration: underline; }
  summary { cursor: pointer; }
  dl { display: grid; gap: var(--gap-xs) var(--gap-md); grid-template-columns: auto minmax(0, 1fr); margin-block-start: var(--gap-sm); }
  dd { font-family: var(--font-mono); }
</style>
