<script lang="ts">
  import { rowsFor } from '../lib/rows'
  import type { BeatText, Character } from '../lib/types'
  import Select from './Select.svelte'

  let {
    beats = $bindable(),
    characters,
    cast,
    language,
    prose = false,
    disabled = false,
    onedit,
    onleave,
  }: {
    /** The beats behind one panel: the story's text, which is what the page shows. */
    beats: BeatText[]
    characters: Character[]
    /** The ids of the characters in the panel's picture: only they can speak a line. */
    cast: string[]
    /** The book's language, so that the text field spells and breaks words right. */
    language: string
    /** The book's dialogue is inside its narration: there are no separate lines to add. */
    prose?: boolean
    disabled?: boolean
    /** Something was typed. */
    onedit: () => void
    /** Focus left the text: save now. */
    onleave: () => void
  } = $props()

  // Who can speak: the characters in the picture, in the picture's order.
  const pictured = $derived(cast.map((id) => characters.find((c) => c.id === id)).filter((c): c is Character => c !== undefined))

  function addLine(beat: BeatText): void {
    const speaker = pictured[0]?.id
    if (!speaker) return
    beat.lines.push({ speaker, text: '' })
    onedit()
  }

  function removeLine(beat: BeatText, index: number): void {
    beat.lines.splice(index, 1)
    onedit()
    onleave()
  }

  const uid = $props.id()
  const inPicture = (id: string) => pictured.some((c) => c.id === id)
  const nameOf = (id: string) => characters.find((c) => c.id === id)?.name ?? id
</script>

<div class="editor">
  {#each beats as beat, b (beat.id)}
    <fieldset {disabled}>
      <legend>{beats.length > 1 ? `Beat ${b + 1} of ${beats.length}` : 'Page text'}</legend>
      <label class="field">
        <span>Narration</span>
        <textarea
          class="input"
          rows={rowsFor(beat.narration, 38, 4, 18)}
          lang={language}
          aria-label="Narration"
          bind:value={beat.narration}
          oninput={onedit}
          onblur={onleave}
        ></textarea>
      </label>
      {#each beat.lines as line, i (i)}
        <div class="line">
          <div class="speaker">
            <Select
              id="{uid}-speaker-{b}-{i}"
              ariaLabel="Line {i + 1} speaker"
              bind:value={line.speaker}
              options={[
                ...pictured.map((c) => ({ value: c.id, label: c.name })),
                // an older line may have a speaker who is not drawn: kept, and said so
                ...(inPicture(line.speaker) ? [] : [{ value: line.speaker, label: `${nameOf(line.speaker)} (not in the picture)` }]),
              ]}
              onchange={() => {
                onedit()
                onleave()
              }}
            />
          </div>
          <textarea
            class="input text"
            rows="2"
            lang={language}
            aria-label="Line {i + 1} text"
            bind:value={line.text}
            oninput={onedit}
            onblur={onleave}
          ></textarea>
          <button type="button" class="btn small quiet remove" aria-label="Remove line {i + 1}" onclick={() => removeLine(beat, i)}>Remove</button>
        </div>
      {/each}
      {#if !prose}<button
        type="button"
        class="btn small"
        disabled={disabled || pictured.length === 0}
        aria-describedby="{uid}-hint"
        onclick={() => addLine(beat)}
      >Add a line</button>{/if}
    </fieldset>
  {/each}
  {#if !prose}<p class="muted hint" id="{uid}-hint">To give a line to someone else, add them to the picture first.</p>{/if}
</div>

<style>
  .editor {
    display: grid;
    gap: 0.9rem;
  }
  fieldset {
    border: 1px solid var(--border);
    border-radius: var(--radius-s);
    padding: 0.6rem 0.8rem 0.8rem;
    display: grid;
    gap: 0.6rem;
    min-width: 0;
  }
  legend {
    padding: 0 0.3rem;
    font-weight: 600;
    font-size: 0.9rem;
  }
  .field {
    display: grid;
    gap: 0.25rem;
    font-size: 0.9rem;
  }
  /* The speaker and Remove share a row; the line gets the full width under them. */
  .line {
    display: grid;
    grid-template-columns: minmax(0, 1fr) auto;
    gap: 0.4rem 0.5rem;
    align-items: center;
  }
  .speaker {
    min-width: 0;
    grid-column: 1;
    grid-row: 1;
  }
  .remove {
    grid-column: 2;
    grid-row: 1;
  }
  .text {
    grid-column: 1 / -1;
    grid-row: 2;
  }
  textarea {
    width: 100%;
    resize: vertical;
  }
  .hint {
    font-size: 0.85rem;
  }
</style>
