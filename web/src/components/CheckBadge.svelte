<script lang="ts">
  import { checkBadge } from '../lib/check'
  import type { PictureCheck } from '../lib/types'

  let { check }: { check: PictureCheck | null | undefined } = $props()
  const info = $derived(checkBadge(check))
</script>

{#if info}<span class="badge check-{info.kind}">{info.text}</span>{/if}
