<script module lang="ts">
  export type { IconName } from './icons'
</script>

<script lang="ts">
  import { ICONS, type IconName } from './icons'

  /** An inline icon in the current text colour. Decorative (hidden from screen readers) unless it has a title. */
  let { name, size = 16, title }: { name: IconName; size?: number; title?: string } = $props()
</script>

<svg
  class="icon"
  width={size}
  height={size}
  viewBox="0 0 24 24"
  fill="none"
  stroke="currentColor"
  stroke-width="2"
  stroke-linecap="round"
  stroke-linejoin="round"
  focusable="false"
  role={title ? 'img' : undefined}
  aria-label={title}
  aria-hidden={title ? undefined : 'true'}
>
  {#if title}<title>{title}</title>{/if}
  {#each ICONS[name] as path, index (index)}
    <path d={path.d} fill={path.fill ? 'currentColor' : undefined} stroke={path.fill ? 'none' : undefined} />
  {/each}
</svg>

<style>
  .icon {
    flex: none;
    display: inline-block;
    vertical-align: -0.15em;
  }
</style>
