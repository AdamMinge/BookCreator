<script lang="ts" module>
  /** A button of the step footer. */
  export interface FooterAction {
    label: string
    onclick: () => void
    disabled?: boolean
    /** A longer name for people who cannot see the screen. */
    ariaLabel?: string
    /** The id of the text that says why it is disabled (or more about it). */
    describedBy?: string
  }
</script>

<script lang="ts">
  import { onMount, type Snippet } from 'svelte'

  // The bottom of every step, always in view: where the step stands, the other things that can be
  // done, and one primary button for the next thing to do ("Approve story", then "Continue to
  // Pages →"). Never more than one primary.
  let {
    status,
    statusKind = null,
    label = 'Step actions',
    primary,
    secondary = [],
    children,
  }: {
    status: string
    /** Show the status as a badge of this kind (done, attention or neutral); plain text if unset. */
    statusKind?: 'done' | 'attention' | 'neutral' | null
    /** What the footer is called for people who cannot see the screen. */
    label?: string
    primary?: FooterAction
    secondary?: FooterAction[]
    /** Shown under the buttons (an export's result). */
    children?: Snippet
  } = $props()

  // The footer may wrap to two rows. It tells the page how tall it is (--footer-h), so that a
  // control that takes the focus is scrolled clear of it, not under it.
  let footer: HTMLElement
  onMount(() => {
    const root = document.documentElement
    const tell = () => {
      if (footer.offsetHeight > 0) root.style.setProperty('--footer-h', `${footer.offsetHeight}px`)
    }
    tell()
    const watcher = new ResizeObserver(tell)
    watcher.observe(footer)
    return () => {
      watcher.disconnect()
      root.style.removeProperty('--footer-h')
    }
  })
</script>

<section bind:this={footer} class="step-footer" aria-label={label}>
  <div class="row">
    <p class="status">
      {#if statusKind}
        <span class="badge" class:done={statusKind === 'done'} class:attention={statusKind === 'attention'}>{status}</span>
      {:else}
        <span class="muted">{status}</span>
      {/if}
    </p>
    <div class="actions">
      {#each secondary as action (action.label)}
        <button type="button" class="btn" disabled={action.disabled} aria-label={action.ariaLabel} aria-describedby={action.describedBy} onclick={action.onclick}>{action.label}</button>
      {/each}
      {#if primary}
        <button type="button" class="btn primary" disabled={primary.disabled} aria-label={primary.ariaLabel} aria-describedby={primary.describedBy} onclick={primary.onclick}>{primary.label}</button>
      {/if}
    </div>
  </div>
  {#if children}<div class="more">{@render children()}</div>{/if}
</section>

<style>
  .step-footer {
    position: sticky;
    bottom: 0;
    z-index: 2;
    margin-top: var(--space-2);
    padding: var(--space-3) 0 var(--space-4);
    background: var(--bg);
    border-top: 1px solid var(--border-strong);
    display: grid;
    gap: var(--space-2);
  }
  .row {
    display: flex;
    align-items: center;
    gap: var(--space-3);
    flex-wrap: wrap;
  }
  .status {
    flex: 1;
    min-width: 12rem;
    margin: 0;
  }
  .actions {
    display: flex;
    gap: var(--space-2);
    flex-wrap: wrap;
    justify-content: flex-end;
  }
</style>
