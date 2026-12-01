<script lang="ts">
  /**
   * What the desk says about a link that asked for a pane it does not have.
   *
   * One line under the status line, in the chrome rather than in a pane: the pane
   * a bad token was meant to be is by definition not on screen, so there is
   * nowhere inside the rail this could reliably be read. A strip that only
   * exists while there is something wrong with the link costs the desk no
   * permanent chrome.
   *
   * It states the token as written and, when the token is a typo away from
   * exactly one kind, what it was probably reaching for. The guess is never
   * acted on — the reader compares it against what they typed, which is the one
   * thing that tells "you asked for a pane that does not exist" apart from "a
   * pane broke".
   */
  import Chip from "$lib/components/primitives/Chip.svelte";
  import type { UnknownPaneReport } from "$lib/state/paneStack.svelte";

  interface Props {
    report: UnknownPaneReport;
    onDismiss: () => void;
  }

  let { report, onDismiss }: Props = $props();

  const outcome = $derived(
    report.fellBack
      ? "链接中的面板均不存在，已打开默认工作区。"
      : "链接中的其余面板已打开。"
  );
</script>

<div class="link-notice" role="status">
  <span class="kicker">链接</span>

  <p class="said">
    {#each report.tokens as token (token.written)}
      找不到面板 <code>{token.written}</code>{#if token.meant}，你想打开的是 <code>{token.meant}</code> 吗？{:else}。{/if}
    {/each}
    <span class="outcome">{outcome}</span>
  </p>

  <Chip label="知道了" size="xs" fill="bare" onclick={onDismiss} />
</div>

<style>
  /* The status line's row, one step quieter: same inset, same hairline under it,
     so the two read as one frame rather than as a band that arrived. */
  .link-notice {
    flex: none;
    display: flex;
    align-items: center;
    gap: var(--gutter-tight);
    padding: var(--gap-sm) var(--gutter);
    border-bottom: 1px solid var(--border);
    background: var(--surface-2);
    opacity: 1;
    transform: none;
    transition:
      opacity var(--duration-fast) var(--ease-out),
      transform var(--duration-fast) var(--ease-out);
  }

  /* It arrives with the page and pushes the rail down, so it fades and settles
     rather than snapping in under a desk the reader is already reading. */
  @starting-style {
    .link-notice {
      opacity: 0;
      transform: translateY(-3px);
    }
  }

  .said {
    flex: 1;
    min-width: 0;
    margin: 0;
    color: var(--text-3);
    font-size: var(--font-md);
    line-height: 1.5;
    text-wrap: pretty;
  }

  /* The tokens are the part to be compared against a link, so they are set the
     way every identifier in the console is. */
  code {
    color: var(--text-1);
    font-family: var(--font-mono);
    font-size: var(--figure-size);
  }

  .outcome {
    color: var(--text-4);
  }

  @media (prefers-reduced-motion: reduce) {
    /* Still fades — it just stops travelling. */
    @starting-style {
      .link-notice {
        opacity: 0;
        transform: none;
      }
    }
  }
</style>
