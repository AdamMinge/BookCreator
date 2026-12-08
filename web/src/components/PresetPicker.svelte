<script lang="ts">
  import type { FormatPresetInfo, StylePresetInfo } from '../lib/types'

  type Item = FormatPresetInfo | StylePresetInfo

  let {
    label,
    name,
    kind,
    items,
    value,
    onchange,
    error = null,
  }: {
    label: string
    name: string
    kind: 'format' | 'style'
    items: Item[]
    value: string
    onchange: (id: string) => void
    error?: string | null
  } = $props()

  // A sample picture that cannot be loaded gives way to the colours, like a style with no sample.
  let broken = $state<Record<string, boolean>>({})
  const sampleOf = (item: Item): string | null =>
    'sample_url' in item && item.sample_url && !broken[item.id] ? item.sample_url : null

  function shape(item: Item): { w: number; h: number } | null {
    if (!('page_sizes' in item)) return null
    const size = item.page_sizes[item.default_page_size] ?? Object.values(item.page_sizes)[0]
    if (!size) return null
    const [w, h] = size
    const scale = 56 / Math.max(w, h)
    return { w: Math.round(w * scale), h: Math.round(h * scale) }
  }
</script>

{#snippet sketch(box: { w: number; h: number }, comic: boolean)}
  {@const pad = 4}
  {@const innerW = box.w - pad * 2}
  {@const innerH = box.h - pad * 2}
  {@const wide = box.w > box.h * 1.2}
  <svg class="page" width={box.w} height={box.h} viewBox="0 0 {box.w} {box.h}" focusable="false">
    <rect class="paper" x="0.5" y="0.5" width={box.w - 1} height={box.h - 1} />
    {#if comic}
      <!-- panels: one wide, two below -->
      {@const gap = 2}
      {@const top = Math.round(innerH * 0.42)}
      <rect class="art" x={pad} y={pad} width={innerW} height={top} />
      <rect class="art" x={pad} y={pad + top + gap} width={(innerW - gap) / 2} height={innerH - top - gap} />
      <rect class="art" x={pad + (innerW + gap) / 2} y={pad + top + gap} width={(innerW - gap) / 2} height={innerH - top - gap} />
    {:else if wide}
      <!-- picture on the left, text on the right -->
      <rect class="art" x={pad} y={pad} width={Math.round(innerW * 0.58)} height={innerH} />
      <rect class="ink" x={pad + Math.round(innerW * 0.58) + 3} y={pad + 2} width={Math.round(innerW * 0.4) - 3} height="2" />
      <rect class="ink" x={pad + Math.round(innerW * 0.58) + 3} y={pad + 7} width={Math.round(innerW * 0.3)} height="2" />
      <rect class="ink" x={pad + Math.round(innerW * 0.58) + 3} y={pad + 12} width={Math.round(innerW * 0.36)} height="2" />
    {:else}
      <!-- picture above, two lines of text below -->
      <rect class="art" x={pad} y={pad} width={innerW} height={Math.round(innerH * 0.66)} />
      <rect class="ink" x={pad} y={pad + Math.round(innerH * 0.66) + 4} width={innerW} height="2" />
      <rect class="ink" x={pad} y={pad + Math.round(innerH * 0.66) + 9} width={Math.round(innerW * 0.6)} height="2" />
    {/if}
  </svg>
{/snippet}

<fieldset class="picker" aria-describedby={error ? `${name}-error` : undefined}>
  <legend>{label}</legend>
  <div class="grid">
    {#each items as item (item.id)}
      {@const box = shape(item)}
      {@const sample = sampleOf(item)}
      <label class="option" class:selected={item.id === value}>
        <input
          type="radio"
          {name}
          value={item.id}
          checked={item.id === value}
          onchange={() => onchange(item.id)}
        />
        <span class="thumb" aria-hidden="true">
          {#if box}
            {@render sketch(box, 'kind' in item && item.kind === 'comic')}
          {:else if sample}
            <img src={sample} alt="" loading="lazy" onerror={() => (broken[item.id] = true)} />
          {:else if 'palette' in item}
            {#each item.palette.slice(0, 5) as colour}
              <span class="swatch" style:background={colour}></span>
            {/each}
          {/if}
        </span>
        <span class="text">
          <span class="name">{item.name}</span>
          {#if 'kind' in item}<span class="badge">{item.kind === 'comic' ? 'Comic' : 'Picture book'}</span>{/if}
          <span class="desc">{item.description}</span>
        </span>
      </label>
    {/each}
  </div>
  {#if error}<p id="{name}-error" class="error" role="alert">{error}</p>{/if}
</fieldset>

<style>
  .picker {
    border: 0;
    padding: 0;
    margin: 0;
    min-inline-size: 0;
  }
  legend {
    font-weight: 600;
    font-size: 0.9rem;
    padding: 0;
    margin-bottom: 0.5rem;
  }
  .grid {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(15rem, 1fr));
    gap: 0.75rem;
  }
  .option {
    position: relative;
    display: grid;
    grid-template-columns: 4.5rem 1fr;
    gap: 0.85rem;
    align-items: center;
    padding: 0.8rem;
    border: 2px solid var(--input-border);
    border-radius: var(--radius-l);
    background: var(--surface);
    cursor: pointer;
  }
  .option:hover {
    border-color: var(--text-muted);
  }
  .option.selected {
    border-color: var(--accent);
    background: var(--accent-soft);
  }
  /* The radio stays in the page for the keyboard and screen readers; the card shows it. */
  input {
    position: absolute;
    opacity: 0;
    inset: 0;
    margin: 0;
    cursor: pointer;
  }
  .option:has(input:focus-visible) {
    outline: 3px solid var(--accent);
    outline-offset: 2px;
  }
  .thumb {
    height: 4.5rem;
    border-radius: var(--radius-s);
    background: var(--surface-2);
    display: flex;
    align-items: center;
    justify-content: center;
    flex-wrap: wrap;
    overflow: hidden;
  }
  .page {
    box-shadow: 2px 2px 0 var(--border);
  }
  .page .paper {
    fill: var(--surface);
    stroke: var(--input-border);
  }
  .page .art {
    fill: var(--accent-soft);
    stroke: var(--accent);
    stroke-width: 0.75;
  }
  .page .ink {
    fill: var(--text-muted);
  }
  .thumb img {
    width: 100%;
    height: 100%;
    object-fit: cover;
  }
  .swatch {
    flex: 1 1 100%;
    height: 20%;
    min-height: 0.75rem;
  }
  .text {
    display: grid;
    gap: 0.15rem;
    justify-items: start;
  }
  .name {
    font-weight: 650;
  }
  .desc {
    color: var(--text-muted);
    font-size: 0.85rem;
  }
  .error {
    margin-top: 0.4rem;
    color: var(--tone-bad-fg);
    font-size: 0.875rem;
  }
</style>
