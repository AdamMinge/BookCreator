<script lang="ts">
  // Going back: what a change made out of date, said once for the whole step, with what can be
  // done about all of it at once. "3 pictures were drawn with Max's old look."
  let {
    total,
    named,
    names,
    disabled = false,
    onredraw,
    onkeep,
    onreview,
  }: {
    /** Every picture that is out of date. */
    total: number
    /** How many of them were drawn with the old look of someone in `names`. */
    named: number
    /** Whose new look made them out of date (people, places, things). */
    names: string[]
    disabled?: boolean
    onredraw: () => void
    onkeep: () => void
    onreview: () => void
  } = $props()

  const join = (words: string[]) =>
    words.length <= 1 ? (words[0] ?? '') : `${words.slice(0, -1).join(', ')} and ${words[words.length - 1]}`
  const pictures = (n: number) => `${n} ${n === 1 ? 'picture' : 'pictures'}`

  const sentence = $derived.by(() => {
    if (named === 0 || names.length === 0) return `${pictures(total)} ${total === 1 ? 'is' : 'are'} out of date.`
    const looks = names.length === 1 ? `${names[0]}'s old look` : `${join(names.map((n) => `${n}'s`))} old looks`
    const first = `${pictures(named)} ${named === 1 ? 'was' : 'were'} drawn with ${looks}.`
    const others = total - named
    return others > 0 ? `${first} ${others} more ${others === 1 ? 'is' : 'are'} out of date for another reason.` : first
  })
</script>

<section class="banner warning stale-banner" aria-label="Out of date pictures">
  <p class="what"><strong>{sentence}</strong></p>
  <p class="muted how">Redrawing says how many pictures it will make before anything is made. Keeping them accepts each picture as it is now, until what it is made from changes again.</p>
  <div class="actions">
    <button type="button" class="btn" {disabled} onclick={onredraw}>Redraw {pictures(total)}…</button>
    <button type="button" class="btn" {disabled} onclick={onkeep}>Keep all as they are</button>
    <button type="button" class="btn quiet" onclick={onreview}>Review one by one →</button>
  </div>
</section>

<style>
  .stale-banner {
    display: grid;
    gap: var(--space-2);
  }
  p {
    margin: 0;
  }
  .how {
    font-size: 0.9rem;
  }
  .actions {
    display: flex;
    flex-wrap: wrap;
    gap: var(--space-2);
  }
</style>
