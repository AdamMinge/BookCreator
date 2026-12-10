<script lang="ts">
  import { TEMPLATE_NAMES } from '../lib/templates'
  import type { Character, PagePlan, PlanIllustration, PlanPanel, PlanProblem } from '../lib/types'
  import Select from './Select.svelte'

  const uid = $props.id()

  let {
    plan = $bindable(),
    problems,
    characters,
    templates,
    disabled,
    onedit,
    onmove,
    ontemplate,
    onsplit,
    onmerge,
    backCover = false,
  }: {
    plan: PagePlan
    /** What is wrong, with the page it is about; messages are shown whole, never shortened. */
    problems: PlanProblem[]
    characters: Character[]
    templates: string[]
    disabled: boolean
    /** A description or cast was edited. */
    onedit: () => void
    onmove: (pageId: string, toIndex: number) => void
    ontemplate: (pageId: string, template: string) => void
    onsplit: (pageId: string) => void
    onmerge: (pageId: string, withPageId: string) => void
    /** The format has a back cover, so a plan without one has something missing there too. */
    backCover?: boolean
  } = $props()

  const NAMES = TEMPLATE_NAMES

  const picture = (id: string | null) => plan.illustrations.find((i) => i.id === id)
  const nameOf = (id: string) => characters.find((c) => c.id === id)?.name ?? id
  const covers = (kind: 'cover' | 'back_cover') => plan.illustrations.filter((i) => i.kind === kind)
  const at = (pageId: string) => problems.filter((p) => p.page_id === pageId)

  function inPicture(ill: PlanIllustration, characterId: string): boolean {
    return ill.cast.some((m) => m.character_id === characterId)
  }

  function toggle(ill: PlanIllustration, character: Character, on: boolean): void {
    if (on && !inPicture(ill, character.id)) ill.cast.push({ character_id: character.id, outfit: character.default_outfit })
    if (!on) ill.cast = ill.cast.filter((m) => m.character_id !== character.id)
    onedit()
  }

  /** Which parts of the story a page shows, by number; an id that is not a plain number is never shown. */
  function partsLabel(ids: string[]): string {
    if (ids.length === 0) return 'no story parts'
    const numbers = ids.map((id) => /^b(\d+)$/.exec(id)?.[1])
    if (numbers.every((n) => n !== undefined)) return `Story ${ids.length === 1 ? 'part' : 'parts'} ${numbers.join(', ')}`
    return `${ids.length} story ${ids.length === 1 ? 'part' : 'parts'}`
  }

  let dragging: string | null = null
</script>

{#snippet cast(ill: PlanIllustration, where: string)}
  {#if characters.length > 0}
    <div class="cast">
      <span class="label">In the picture</span>
      {#each characters as character (character.id)}
        {@const member = ill.cast.find((m) => m.character_id === character.id)}
        <span class="who">
          <label>
            <input
              type="checkbox"
              checked={member !== undefined}
              {disabled}
              aria-label="{character.name} in the picture, {where}"
              onchange={(e) => toggle(ill, character, e.currentTarget.checked)}
            />
            {character.name}
          </label>
          {#if member}
            <Select
              id="{uid}-{ill.id}-{character.id}-outfit"
              compact
              ariaLabel="{character.name} outfit, {where}"
              bind:value={member.outfit}
              {disabled}
              options={[
                ...Object.keys(character.outfits).map((outfit) => ({ value: outfit, label: outfit })),
                ...(member.outfit in character.outfits ? [] : [{ value: member.outfit, label: `${member.outfit} (missing)` }]),
              ]}
              onchange={onedit}
            />
          {/if}
        </span>
      {/each}
    </div>
  {/if}
{/snippet}

{#snippet words(panel: PlanPanel)}
  {#if panel.narration || panel.lines.length > 0}
    <div class="words">
      {#if panel.narration}<p>{panel.narration}</p>{/if}
      {#each panel.lines as line, i (i)}<p><strong>{nameOf(line.speaker)}:</strong> {line.text}</p>{/each}
    </div>
  {/if}
{/snippet}

{#snippet missingCover(id: string, name: string)}
  <section class="card cover missing" aria-label="{name}, no picture planned" data-focus="illustration/{id}" tabindex="-1">
    <h3>{name}</h3>
    <p class="muted">
      No picture planned for the {name.toLowerCase()}, so the book would have none. Plan the pages again to add one.
    </p>
  </section>
{/snippet}

{#snippet cover(ill: PlanIllustration, name: string)}
  <section class="card cover" aria-label={name} data-focus="illustration/{ill.id}" tabindex="-1">
    <h3>{name}</h3>
    <textarea
      class="textarea"
      rows="2"
      aria-label="Picture description, {name.toLowerCase()}"
      bind:value={ill.description}
      {disabled}
      oninput={onedit}
    ></textarea>
    {@render cast(ill, name.toLowerCase())}
  </section>
{/snippet}

<div class="pages">
  {#each covers('cover') as ill (ill.id)}{@render cover(ill, 'Front cover')}{:else}{@render missingCover('cover', 'Front cover')}{/each}

  <ol class="list" aria-label="Pages">
    {#each plan.pages as page, index (page.id)}
      {@const n = index + 1}
      {@const issues = at(page.id)}
      <li
        class="card page"
        data-focus="page/{page.id}"
        tabindex="-1"
        class:problem={issues.length > 0}
        aria-label="Page {n}"
        ondragover={(e) => dragging && e.preventDefault()}
        ondrop={(e) => {
          e.preventDefault()
          if (dragging && dragging !== page.id) onmove(dragging, index)
          dragging = null
        }}
      >
        <div class="head">
          <span
            class="grip"
            role="presentation"
            draggable={!disabled}
            title="Drag to move this page"
            ondragstart={() => (dragging = page.id)}
            ondragend={() => (dragging = null)}>⋮⋮</span
          >
          <h3>Page {n}</h3>
          <span class="muted beats">{partsLabel(page.panels.flatMap((p) => p.beat_ids))}</span>
          <span class="spacer"></span>
          <button type="button" class="btn small quiet" aria-label="Move page {n} up" disabled={disabled || index === 0} onclick={() => onmove(page.id, index - 1)}>Up</button>
          <button type="button" class="btn small quiet" aria-label="Move page {n} down" disabled={disabled || index === plan.pages.length - 1} onclick={() => onmove(page.id, index + 1)}>Down</button>
        </div>

        <div class="chips" role="group" aria-label="Template, page {n}">
          {#each templates as template (template)}
            <button
              type="button"
              class="chip"
              aria-pressed={page.template === template}
              {disabled}
              onclick={() => page.template !== template && ontemplate(page.id, template)}
            >
              {NAMES[template] ?? template}
            </button>
          {/each}
        </div>

        {#each page.panels as panel, k (panel.id)}
          {@const ill = picture(panel.illustration_id)}
          {@const where = page.panels.length > 1 ? `page ${n} panel ${k + 1}` : `page ${n}`}
          {@render words(panel)}
          {#if ill}
            <div class="panel">
              <textarea
                class="textarea"
                rows="3"
                aria-label="Picture description, {where}"
                bind:value={ill.description}
                {disabled}
                oninput={onedit}
              ></textarea>
              {@render cast(ill, where)}
            </div>
          {:else if panel.illustration_id === null}
            <p class="muted">Text only: this page has no picture. Choose another template above to give it one.</p>
          {:else}
            <p class="muted">The picture for this panel is missing from the plan.</p>
          {/if}
        {/each}

        {#if issues.length > 0}
          <ul class="problems" aria-label="Problems on page {n}">
            {#each issues as issue, i (i)}<li>{issue.message}</li>{/each}
          </ul>
        {/if}

        <div class="ops">
          <button type="button" class="btn small" aria-label="Split page {n}" {disabled} onclick={() => onsplit(page.id)}>Split</button>
          {#if index < plan.pages.length - 1}
            <button
              type="button"
              class="btn small"
              aria-label="Merge page {n} with page {n + 1}"
              {disabled}
              onclick={() => onmerge(page.id, plan.pages[index + 1].id)}
            >
              Merge with next
            </button>
          {/if}
        </div>
      </li>
    {/each}
  </ol>

  {#each covers('back_cover') as ill (ill.id)}{@render cover(ill, 'Back cover')}{:else}{#if backCover}{@render missingCover('back-cover', 'Back cover')}{/if}{/each}
</div>

<style>
  .pages {
    display: grid;
    gap: 0.9rem;
  }
  .list {
    list-style: none;
    margin: 0;
    padding: 0;
    display: grid;
    gap: 0.9rem;
  }
  .card {
    padding: 0.9rem 1.1rem;
    display: grid;
    gap: 0.6rem;
  }
  .page.problem {
    border-color: var(--tone-bad-fg);
  }
  .cover {
    background: var(--surface-2);
  }
  .head {
    display: flex;
    align-items: center;
    gap: 0.6rem;
  }
  .spacer {
    flex: 1;
  }
  .cover.missing {
    border-style: dashed;
  }
  .grip {
    cursor: grab;
    color: var(--text-muted);
    user-select: none;
  }
  .beats {
    font-size: 0.875rem;
  }
  .chips {
    display: flex;
    flex-wrap: wrap;
    gap: 0.4rem;
  }
  .chip {
    border: 1px solid var(--input-border);
    background: var(--surface);
    color: var(--text);
    border-radius: 999px;
    padding: 0.15rem 0.7rem;
    font: inherit;
    font-size: 0.85rem;
    cursor: pointer;
  }
  .chip[aria-pressed='true'] {
    background: var(--accent-soft);
    border-color: var(--accent);
    font-weight: 650;
  }
  .chip:disabled {
    background: var(--disabled-bg);
    color: var(--text-muted);
    cursor: not-allowed;
  }
  .chip[aria-pressed='true']:disabled {
    border-color: var(--text-muted);
  }
  .panel {
    display: grid;
    gap: 0.5rem;
  }
  .words {
    display: grid;
    gap: 0.35rem;
    max-width: 46rem;
    padding-left: 0.8rem;
    border-left: 3px solid var(--border);
  }
  .words p {
    margin: 0;
    white-space: pre-line;
  }
  .cast {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 0.4rem 1rem;
    font-size: 0.9rem;
  }
  .label {
    font-weight: 600;
  }
  .who {
    display: inline-flex;
    align-items: center;
    gap: 0.4rem;
  }
  .problems {
    margin: 0;
    padding-left: 1.2rem;
    color: var(--tone-bad-fg);
    font-size: 0.9rem;
  }
  .ops {
    display: flex;
    gap: 0.5rem;
  }
</style>
