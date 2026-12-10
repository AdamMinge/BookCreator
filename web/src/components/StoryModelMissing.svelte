<script lang="ts" module>
  /** The id of the note, for the buttons it explains (`aria-describedby`). */
  export const STORY_MODEL_MISSING = 'story-model-missing'
</script>

<script lang="ts">
  import { navigate } from '../lib/stores'
  import type { StoryWriter } from '../lib/types'

  /** What cannot be used until then, in words: "Plan pages", "Generate outline and Write story". */
  let { actions, writer = 'local' }: { actions: string; writer?: StoryWriter } = $props()
  const todo = $derived(
    writer === 'openai' ? 'Add your OpenAI API key in Settings.' : 'Install the local AI engine and a story model in Settings.',
  )
</script>

<!-- Who writes the book's text is not ready: the local story model is not installed, or OpenAI has no key. -->
<div class="banner warning setup">
  <p id={STORY_MODEL_MISSING}>
    {todo} Until then, {actions} cannot be used.
  </p>
  {#if writer === 'openai'}
    <button type="button" class="btn" onclick={() => navigate({ name: 'settings', section: 'stories' })}>Add the key in Settings</button>
  {:else}
    <button type="button" class="btn" onclick={() => navigate({ name: 'settings', section: 'local-ai' })}>
      Open Local AI engine settings
    </button>
  {/if}
</div>

<style>
  .setup {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 0.75rem 1.25rem;
    flex-wrap: wrap;
  }
  .setup p {
    margin: 0;
    font-weight: 600;
  }
</style>
