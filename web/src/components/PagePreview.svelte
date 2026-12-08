<script lang="ts">
  import { tick, type Snippet } from 'svelte'
  import { api } from '../lib/api'
  import { message } from '../lib/errors'
  import { createViewSync } from '../lib/viewSync'

  let {
    bookId,
    page,
    version = 0,
    label,
    panel,
  }: {
    bookId: string
    /** The 1-based page of the PDF; a spread shows both of its halves. */
    page: number | null
    /** Change it to load the preview again (something about the page was saved). */
    version?: number
    /** What the page is called, for the frame's title ("page 3"). */
    label: string
    /** Drawn over each panel of a comic page (given the panel's id); fills the panel it is put in. */
    panel?: Snippet<[string]>
  } = $props()

  // The same limits the server sends with the preview. A srcdoc frame has no response headers.
  const CSP = "default-src 'none'; img-src 'self'; font-src 'self'; style-src 'unsafe-inline'"
  const MARGIN = 30 // the preview's own padding around the pages, in CSS pixels

  let html = $state<string | null>(null)
  let loading = $state(false)
  let error = $state<string | null>(null)
  let available = $state(0)
  // How big the page(s) are at 100%; measured when the frame has loaded.
  let natural = $state<{ w: number; h: number } | null>(null)
  // The last size measured: the box keeps it while the next page is measured, so it does not jump.
  let lastSize = $state<{ w: number; h: number } | null>(null)
  let frame = $state<HTMLIFrameElement | undefined>()
  // Where each comic panel is in the page, at 100%; measured with the page.
  let panels = $state<{ id: string; left: number; top: number; width: number; height: number }[]>([])

  let shownPage: number | null = null

  // Only the newest request's answer (or error) is shown; an older one that answers later is dropped.
  const preview = createViewSync<string>({
    fetch: () => api.text(`/books/${encodeURIComponent(bookId)}/preview?page=${page}`),
    take: (text) => {
      if (text !== html) {
        // New content makes the frame load again, and it is measured again in the wide frame (it
        // may be a spread now). The same content does not reload, so it keeps what was measured.
        html = text
        natural = null
      } else if (natural !== null) {
        // The frame shows this HTML already and does not load again, but a page change has cleared
        // the panels: measure them here (the frame has its final width).
        measurePanels()
      }
      loading = false
    },
    fail: (e) => {
      error = message(e, 'Could not make the preview.')
      loading = false // the last good preview stays
    },
  })

  $effect(() => {
    const n = page
    bookId
    version
    if (n !== shownPage) panels = [] // another page: the last page's panels are not over this one
    shownPage = n
    if (n === null) {
      preview.answered() // a request still out for the last page is out of date
      html = null
      loading = false
      error = null
      return
    }
    loading = true
    error = null
    void preview.load()
  })

  const WIDE = 4000 // wide enough that two pages sit side by side while they are measured
  async function measure(): Promise<void> {
    const doc = frame?.contentDocument
    const pages = doc ? [...doc.querySelectorAll<HTMLElement>('.page')] : []
    if (!doc || pages.length === 0) return
    // The measuring frame is very wide and the pages sit in the middle of it: what counts is the
    // space they take together, not where they are.
    let left = Infinity
    let right = 0
    let h = 0
    for (const el of pages) {
      const r = el.getBoundingClientRect()
      left = Math.min(left, r.left)
      right = Math.max(right, r.right)
      h = Math.max(h, r.bottom)
    }
    const w = right - left
    if (w > 0 && h > 0) natural = lastSize = { w: Math.ceil(w + 2 * MARGIN) + 2, h: Math.ceil(h + MARGIN) }
    // While being measured the frame is very wide and the pages sit in the middle of it. The panels
    // are measured when it has its own width, which is where they are shown.
    await tick()
    measurePanels()
  }

  function measurePanels(): void {
    const doc = frame?.contentDocument
    if (!doc) return
    panels = [...doc.querySelectorAll<HTMLElement>('.panel[data-panel-id]')].map((el) => {
      const r = el.getBoundingClientRect()
      return { id: el.dataset.panelId ?? '', left: r.left, top: r.top, width: r.width, height: r.height }
    })
  }

  const size = $derived(natural ?? lastSize ?? { w: 820, h: 820 })
  const scale = $derived(
    available > 0 ? Math.min(available / size.w, (window.innerHeight * 0.7) / size.h, 1.5) : 0.5,
  )
</script>

<div class="preview">
  {#if error}<div class="banner error" role="alert">{error}</div>{/if}
  {#if page === null}
    <p class="muted">Choose a page to preview.</p>
  {:else}
    <div class="stage" class:dim={loading} bind:clientWidth={available} aria-busy={loading}>
      {#if html !== null}
        <div class="box" style:width="{size.w * scale}px" style:height="{size.h * scale}px">
          <iframe
            bind:this={frame}
            title="Preview of {label}"
            sandbox="allow-same-origin"
            srcdoc={html}
            onload={() => void measure()}
            style:width="{natural ? size.w : WIDE}px"
            style:height="{size.h}px"
            style:transform="scale({scale})"
            {...{ csp: CSP }}
          ></iframe>
          {#if panel}
            {#each panels as p (p.id)}
              <div class="layer" style:left="{p.left * scale}px" style:top="{p.top * scale}px" style:width="{p.width * scale}px" style:height="{p.height * scale}px">
                {@render panel(p.id)}
              </div>
            {/each}
          {/if}
        </div>
      {/if}
      {#if loading}
        <p class="updating" role="status">Updating preview…</p>
      {/if}
    </div>
  {/if}
</div>

<style>
  .preview {
    display: grid;
    gap: 0.5rem;
  }
  .stage {
    position: relative;
    min-height: 8rem;
    display: grid;
    justify-items: center;
    transition: opacity 0.15s;
  }
  .stage.dim {
    opacity: 0.45;
  }
  .box {
    position: relative;
    overflow: hidden;
    border-radius: var(--radius-s);
    background: var(--canvas);
  }
  .layer {
    position: absolute;
    pointer-events: none;
  }
  iframe {
    border: 0;
    display: block;
    transform-origin: 0 0;
    background: var(--canvas);
  }
  .updating {
    position: absolute;
    top: 0.5rem;
    left: 50%;
    transform: translateX(-50%);
    margin: 0;
    padding: 0.25rem 0.75rem;
    border-radius: 999px;
    background: var(--surface);
    border: 1px solid var(--border);
    font-size: 0.875rem;
  }
</style>
