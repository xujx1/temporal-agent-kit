<script lang="ts" module>
  export const ariaLabelConfig = {
    "controls.ariaLabel": "流程图视图控件",
    "controls.zoomIn.ariaLabel": "放大",
    "controls.zoomOut.ariaLabel": "缩小",
    "controls.fitView.ariaLabel": "适应视图",
    "controls.interactive.ariaLabel": "切换交互模式",
    "minimap.ariaLabel": "缩略图",
    "handle.ariaLabel": "连接点",
    "node.a11yDescription.default": "按 Enter 或空格选择节点，按 Esc 取消。",
    "node.a11yDescription.keyboardDisabled": "按 Enter 或空格选择节点，按 Esc 取消。",
    "node.a11yDescription.ariaLiveMessage": ({ x, y }: { x: number; y: number }) => `已将节点移至坐标（${x}，${y}）`,
    "edge.a11yDescription.default": "按 Enter 或空格选择连线，按 Esc 取消。"
  };
</script>

<script lang="ts">
  import { Workflow } from "@lucide/svelte";
  import { Background, BackgroundVariant, Controls, SvelteFlow, type Edge, type Node } from "@xyflow/svelte";
  import "@xyflow/svelte/dist/style.css";
  import EmptyState from "$lib/components/primitives/EmptyState.svelte";

  /**
   * The State Flow before a run's first turn: the canvas with nothing on it, and the empty
   * state pinned to its corner. The root agent's box arrives with the first turn, together
   * with everything it frames, rather than standing empty until then.
   */
  interface Props {
    agentLabel: string;
    /** Names of the handlers the agent declares. */
    accepts: string[];
  }

  let { agentLabel, accepts }: Props = $props();
  let nodes = $state.raw<Node[]>([]);
  let edges = $state.raw<Edge[]>([]);
  let textWidth = $state(0);
  let textHeight = $state(0);
</script>

<div class="flow-empty" style:--clear-w={`${textWidth}px`} style:--clear-h={`${textHeight}px`}>
  <SvelteFlow
    {ariaLabelConfig}
    bind:nodes
    bind:edges
    preventScrolling={false}
    colorMode="dark"
    nodesDraggable={false}
    nodesConnectable={false}
    elementsSelectable={false}
    proOptions={{ hideAttribution: true }}
  >
    <Controls showLock={false} />
    <!-- AgentStateFlow's pattern, so the dots don't change when the first turn swaps it in. -->
    <Background
      variant={BackgroundVariant.Dots}
      gap={18}
      size={1}
      bgColor="var(--flow-canvas)"
      patternColor="var(--flow-dots)"
    />
  </SvelteFlow>
  <div class="pinned" bind:clientWidth={textWidth} bind:clientHeight={textHeight}>
    <EmptyState title="暂无轮次" icon={Workflow}>
      <p>
        这里会展示 {agentLabel || "智能体"} 每轮的模型调用和工具执行流程。
      </p>
      {#if accepts.length > 0}
        <p>
          可接收
          {#each accepts as name, index (name)}<code>{name}</code>{index < accepts.length - 1
              ? "、"
              : ""}{/each}。
        </p>
      {/if}
    </EmptyState>
  </div>
</div>

<style>
  .flow-empty {
    position: relative;
    width: 100%;
    height: 100%;
    background: var(--flow-canvas);
  }

  /* Pinned in screen space, and transparent to the pointer, so a drag that starts on the
     text still pans the canvas under it. */
  .pinned {
    position: absolute;
    top: 0;
    left: 0;
    z-index: 5;
    max-width: 100%;
    pointer-events: none;
  }

  /* The dots thin out in an ellipse around the text rather than stopping at a box, which
     draws an edge. Only the pattern is masked; the canvas colour under it is the same. */
  .flow-empty :global(.svelte-flow__background) {
    mask-image: radial-gradient(
      ellipse calc(var(--clear-w) * 1.2) calc(var(--clear-h) * 1.5) at 0 0,
      transparent 62%,
      #000 100%
    );
  }
</style>
