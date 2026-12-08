<script lang="ts">
  import { onMount, type Snippet } from 'svelte'

  export interface Choice {
    id: string
    label: string
    kind?: 'primary' | 'danger' | 'default'
    disabled?: boolean
  }

  let {
    title,
    message = '',
    choices,
    dismissId,
    onchoose,
    children,
  }: {
    title: string
    message?: string
    choices: Choice[]
    /** The choice Escape stands for. */
    dismissId: string
    onchoose: (id: string) => void
    children?: Snippet
  } = $props()

  let dialog: HTMLDivElement
  const uid = Math.random().toString(36).slice(2, 8)

  function focusable(): HTMLElement[] {
    return [
      ...dialog.querySelectorAll<HTMLElement>(
        'button:not(:disabled), input:not(:disabled), select:not(:disabled), textarea:not(:disabled), [href]',
      ),
    ]
  }

  onMount(() => {
    const before = document.activeElement as HTMLElement | null
    const first = dialog.querySelector<HTMLElement>('input, select, textarea') ?? dialog.querySelector<HTMLElement>('[data-safe]') ?? focusable()[0]
    first?.focus()
    return () => before?.focus?.()
  })

  function keydown(event: KeyboardEvent): void {
    if (event.key === 'Escape') {
      event.preventDefault()
      event.stopPropagation()
      onchoose(dismissId)
    } else if (event.key === 'Tab') {
      const items = focusable()
      if (items.length === 0) return
      const first = items[0]
      const last = items[items.length - 1]
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault()
        last.focus()
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault()
        first.focus()
      }
    }
  }
</script>

<div class="scrim">
  <div
    bind:this={dialog}
    class="dialog card"
    role="dialog"
    aria-modal="true"
    aria-labelledby="dlg-title-{uid}"
    aria-describedby={message ? `dlg-msg-${uid}` : undefined}
    tabindex="-1"
    onkeydown={keydown}
  >
    <h2 id="dlg-title-{uid}">{title}</h2>
    {#if message}<p id="dlg-msg-{uid}" class="message">{message}</p>{/if}
    {#if children}<div class="body">{@render children()}</div>{/if}
    <div class="actions">
      {#each choices as choice (choice.id)}
        <button
          type="button"
          class="btn {choice.kind ?? 'default'}"
          class:solid={choice.kind === 'danger'}
          data-safe={choice.id === dismissId ? '' : undefined}
          disabled={choice.disabled}
          onclick={() => onchoose(choice.id)}
        >
          {choice.label}
        </button>
      {/each}
    </div>
  </div>
</div>

<style>
  .scrim {
    position: fixed;
    inset: 0;
    z-index: 100;
    display: grid;
    place-items: center;
    background: var(--backdrop);
    backdrop-filter: blur(3px);
    padding: 1rem;
  }
  .dialog {
    width: min(32rem, 100%);
    padding: 1.5rem;
    display: grid;
    gap: 0.9rem;
  }
  .message {
    color: var(--text-muted);
  }
  .actions {
    display: flex;
    flex-wrap: wrap;
    justify-content: flex-end;
    gap: 0.5rem;
    margin-top: 0.4rem;
  }
</style>
