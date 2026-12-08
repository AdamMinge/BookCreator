<script lang="ts" module>
  /** The id of the note, for the buttons it explains (`aria-describedby`). */
  export const STORY_MODEL_MISSING = 'story-model-missing'
</script>

<script lang="ts">
  import { navigate } from '../lib/stores'

  /** What cannot be used until then, in words: "Plan pages", "Generate outline and Write story". */
  let { actions }: { actions: string } = $props()
</script>

<!-- The book's text is written by the local AI engine's story model, and it is not installed. -->
<div class="banner warning setup">
  <p id={STORY_MODEL_MISSING}>
    Install the local AI engine and a story model in Settings. Until then, {actions} cannot be used.
  </p>
  <button type="button" class="btn" onclick={() => navigate({ name: 'settings', section: 'local-ai' })}>
    Open Local AI engine settings
  </button>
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
