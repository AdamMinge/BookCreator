<script lang="ts">
  import type { BeatText, Character } from '../lib/types'
  import Select from './Select.svelte'

  let {
    beats = $bindable(),
    characters,
    language,
    disabled = false,
    onedit,
    onleave,
  }: {
    /** The beats behind one panel: the story's text, which is what the page shows. */
    beats: BeatText[]
    characters: Character[]
    /** The book's language, so that the text field spells and breaks words right. */
    language: string
    disabled?: boolean
    /** Something was typed. */
    onedit: () => void
    /** Focus left the text: save now. */
    onleave: () => void
  } = $props()

  function addLine(beat: BeatText): void {
    const speaker = characters[0]?.id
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
  const known = (id: string) => characters.some((c) => c.id === id)
</script>

<div class="editor">
  {#each beats as beat, b (beat.id)}
    <fieldset {disabled}>
      <legend>{beats.length > 1 ? `Beat ${b + 1} of ${beats.length}` : 'Page text'}</legend>
      <label class="field">
        <span>Narration</span>
        <textarea
          class="input"
          rows="4"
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
                ...characters.map((c) => ({ value: c.id, label: c.name })),
                ...(known(line.speaker) ? [] : [{ value: line.speaker, label: line.speaker }]),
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
      <button type="button" class="btn small" disabled={disabled || characters.length === 0} onclick={() => addLine(beat)}>Add a line</button>
    </fieldset>
  {/each}
</div>

<style>
  .editor {
    display: grid;
    gap: 0.9rem;
  }
  fieldset {
    border: 1px solid var(--line);
    border-radius: var(--radius-sm);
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
</style>
