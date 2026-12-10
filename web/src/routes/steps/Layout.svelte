<script lang="ts">
  import { onDestroy, tick } from 'svelte'
  import { get } from 'svelte/store'
  import BubbleHandles from '../../components/BubbleHandles.svelte'
  import ConfirmDialog from '../../components/ConfirmDialog.svelte'
  import CropHandles from '../../components/CropHandles.svelte'
  import PagePreview from '../../components/PagePreview.svelte'
  import Select from '../../components/Select.svelte'
  import SaveState from '../../components/SaveState.svelte'
  import StepFooter from '../../components/StepFooter.svelte'
  import StepHeader from '../../components/StepHeader.svelte'
  import TextEditor from '../../components/TextEditor.svelte'
  import { createAction } from '../../lib/action.svelte'
  import { api, ApiError } from '../../lib/api'
  import { createAutosave, type SaveState as SaveStateName } from '../../lib/autosave'
  import { message } from '../../lib/errors'
  import { fileUrl } from '../../lib/files'
  import { focusTarget } from '../../lib/focus'
  import { isLive, runKey, runsFor } from '../../lib/stepRuns'
  import { continueTo } from '../../lib/steps'
  import { TEMPLATE_NAMES, templatesOf } from '../../lib/templates'
  import { UndoStack } from '../../lib/undo'
  import { createViewSync, type SaveToken } from '../../lib/viewSync'
  import type { BeatText, BookPayload, Crop, JobRun, LayoutView, PagePlan, PlanBubble, PlanPanel, Sheet } from '../../lib/types'

  let {
    bookId,
    book,
    runs,
    onbook,
    focus = null,
  }: {
    bookId: string
    book: BookPayload
    runs: JobRun[]
    onbook: (payload: BookPayload) => void
    /** What to select, from an issue link: `page/<id>` or `illustration/<id>`. */
    focus?: string | null
  } = $props()

  type Entry =
    | { kind: 'crop'; panelId: string; before: Crop; after: Crop }
    | { kind: 'text'; panelId: string; before: BeatText[]; after: BeatText[] }
    | { kind: 'bubbles'; panelId: string; before: PlanBubble[]; after: PlanBubble[] }
    | { kind: 'template'; pageId: string; before: string; after: string }

  const base = $derived(`/books/${encodeURIComponent(bookId)}`)
  const readOnly = $derived(book.read_only)
  const writing = $derived(isLive([...runsFor(runs, 'story'), ...runsFor(runs, 'plan')]))
  const locked = $derived(readOnly || writing)

  let view = $state<LayoutView | null>(null)
  // What is on screen and being edited: the plan (for crops and templates) and the text of each
  // panel's beats. `saved*` is what the server has, so that an edit knows what it changed.
  let plan = $state<PagePlan | null>(null)
  let texts = $state<Record<string, BeatText[]>>({})
  let savedCrops: Record<string, Crop> = {}
  let savedTexts: Record<string, string> = {}
  let savedBubbles: Record<string, string> = {} // JSON of each panel's bubbles, as the server has them
  const dirtyCrops = new Set<string>()
  const dirtyTexts = new Set<string>()
  const dirtyBubbles = new Set<string>()

  let selectedId = $state<string | null>(null)
  let previewVersion = $state(0)
  let loadError = $state<string | null>(null)
  let storyNote = $state(false)
  const act = createAction()
  let asking = $state<{ names: string[]; resolve: (go: boolean) => void } | null>(null)
  let canUndo = $state(false)
  let canRedo = $state(false)

  const history = new UndoStack<Entry>()
  const sync = () => {
    canUndo = history.canUndo
    canRedo = history.canRedo
  }

  const clone = <T,>(value: T): T => JSON.parse(JSON.stringify(value))
  const sameCrop = (a: Crop, b: Crop) => a.focus_x === b.focus_x && a.focus_y === b.focus_y && a.zoom === b.zoom
  const DEFAULT_CROP: Crop = { focus_x: 0.5, focus_y: 0.5, zoom: 1 }

  /** Take the server's whole view: the plan, the text and what is saved. */
  function adopt(next: LayoutView): void {
    view = next
    plan = next.plan ? clone(next.plan) : null
    texts = clone(next.beats)
    savedTexts = Object.fromEntries(Object.entries(next.beats).map(([id, beats]) => [id, JSON.stringify(beats)]))
    savedCrops = {}
    savedBubbles = {}
    for (const page of next.plan?.pages ?? []) {
      for (const panel of page.panels) {
        savedCrops[panel.id] = { ...DEFAULT_CROP, ...(panel.crop ?? {}) }
        savedBubbles[panel.id] = JSON.stringify(panel.bubbles ?? [])
      }
    }
    dirtyCrops.clear()
    dirtyTexts.clear()
    dirtyBubbles.clear()
    if (plan) for (const page of plan.pages) for (const panel of page.panels) panel.crop = { ...savedCrops[panel.id] }
    if (!selectedId || !next.pages.some((p) => p.page_id === selectedId)) selectedId = firstPageId(next)
  }

  const firstPageId = (v: LayoutView) => (v.pages.find((p) => p.kind === 'content') ?? v.pages[0])?.page_id ?? null

  const unsaved = () => [cropSave, textSave, bubbleSave].some((save) => get(save.state) !== 'saved')

  // An edit waiting or being saved stays on screen: a load then takes only the labels and numbers,
  // and the answer of a save that is out is still taken.
  const server = createViewSync<LayoutView>({
    fetch: () => api.get<LayoutView>(`${base}/layout`),
    keep: unsaved,
    take: (next, how) => {
      if (how === 'load') loadError = null
      if (how === 'load' && unsaved()) view = next
      else adopt(next)
    },
    fail: (e) => (loadError = message(e, 'Could not load the layout.')),
  })
  const load = server.load

  const keyOf = (b: BookPayload, rs: JobRun[]) =>
    `${runKey([...runsFor(rs, 'story'), ...runsFor(rs, 'plan')])}|${b.state.current.story ?? ''}|${b.state.current.plan ?? ''}|` +
    Object.entries(b.statuses.illustrations).map(([id, s]) => `${id}:${s}`).join(',')
  let seen = ''
  $effect(() => {
    const key = keyOf(book, runs)
    if (key === seen) return // our own save made this
    seen = key
    void load()
  })

  /** A save answered: take the labels and numbers, keep what is being edited, refresh the preview. */
  function saved(next: LayoutView, save: SaveToken): boolean {
    if (!save.isCurrent()) return false // the screen has taken a newer whole view since
    server.answered() // loads that started before this answer are older than it
    view = { ...next, plan: view?.plan ?? next.plan }
    seen = keyOf(next.book, runs)
    onbook(next.book)
    previewVersion += 1
    return true
  }

  const findPanel = (panelId: string): PlanPanel | undefined =>
    plan?.pages.flatMap((p) => p.panels).find((p) => p.id === panelId)

  async function saveCrop(panelId: string): Promise<void> {
    const panel = findPanel(panelId)
    const before = savedCrops[panelId]
    if (!panel || !panel.crop || !before) {
      dirtyCrops.delete(panelId)
      return
    }
    const sent = { ...panel.crop }
    if (sameCrop(sent, before)) {
      dirtyCrops.delete(panelId)
      return
    }
    const save = server.saving()
    const next = await api.put<LayoutView>(`${base}/layout/panels/${encodeURIComponent(panelId)}`, { crop: sent })
    if (!saved(next, save)) return
    savedCrops[panelId] = sent
    if (panel.crop && sameCrop(panel.crop, sent)) dirtyCrops.delete(panelId)
    else cropSave.schedule() // moved on while saving
    if (!applying) history.push({ kind: 'crop', panelId, before, after: sent })
    sync()
  }

  async function saveBubbles(panelId: string): Promise<void> {
    const panel = findPanel(panelId)
    const before = savedBubbles[panelId]
    if (!panel || before === undefined) {
      dirtyBubbles.delete(panelId)
      return
    }
    const sent = JSON.stringify(panel.bubbles ?? [])
    if (sent === before) {
      dirtyBubbles.delete(panelId)
      return
    }
    const save = server.saving()
    let next: LayoutView
    try {
      next = await api.put<LayoutView>(`${base}/layout/panels/${encodeURIComponent(panelId)}`, { bubbles: JSON.parse(sent) })
    } catch (e) {
      if (save.isCurrent()) {
        // refused: the bubbles go back to where the server has them, and nothing is left to send
        panel.bubbles = JSON.parse(before)
        dirtyBubbles.delete(panelId)
      }
      throw e
    }
    if (!saved(next, save)) return
    savedBubbles[panelId] = sent
    if (JSON.stringify(panel.bubbles ?? []) === sent) dirtyBubbles.delete(panelId)
    else bubbleSave.schedule() // moved on while saving
    if (!applying) history.push({ kind: 'bubbles', panelId, before: JSON.parse(before), after: JSON.parse(sent) })
    sync()
  }

  /** The server's bubbles for a panel, after a text edit: it makes new ones when the number of
  lines changed. Bubbles the author is moving right now stay. */
  function takeBubbles(next: LayoutView, panelId: string): void {
    if (dirtyBubbles.has(panelId)) return
    const theirs = next.plan?.pages.flatMap((p) => p.panels).find((p) => p.id === panelId)
    const mine = findPanel(panelId)
    if (!theirs || !mine) return
    mine.bubbles = clone(theirs.bubbles ?? [])
    savedBubbles[panelId] = JSON.stringify(mine.bubbles)
  }

  async function saveText(panelId: string): Promise<void> {
    const beats = texts[panelId]
    if (!beats) {
      dirtyTexts.delete(panelId)
      return
    }
    const sent = JSON.stringify(beats)
    const before = savedTexts[panelId]
    if (sent === before) {
      dirtyTexts.delete(panelId)
      return
    }
    const save = server.saving()
    const body = { beats: beats.map((b) => ({ id: b.id, narration: b.narration, lines: b.lines })) }
    const next = await api.put<LayoutView>(`${base}/layout/panels/${encodeURIComponent(panelId)}/text`, body)
    if (!saved(next, save)) return
    savedTexts[panelId] = sent
    takeBubbles(next, panelId)
    if (JSON.stringify(texts[panelId]) === sent) dirtyTexts.delete(panelId)
    else textSave.schedule()
    storyNote = next.story_approval.status === 'changes_not_approved'
    if (!applying) history.push({ kind: 'text', panelId, before: JSON.parse(before ?? '[]'), after: JSON.parse(sent) })
    sync()
  }

  const cropSave = createAutosave(async () => {
    for (const id of [...dirtyCrops]) await saveCrop(id)
  }, 500)
  const textSave = createAutosave(async () => {
    for (const id of [...dirtyTexts]) await saveText(id)
  }, 700)
  const bubbleSave = createAutosave(async () => {
    for (const id of [...dirtyBubbles]) {
      try {
        await saveBubbles(id)
      } catch (e) {
        act.error = detail(e) // the bubble is already back where the server has it
      }
    }
  }, 400)

  onDestroy(() => {
    void cropSave.flush()
    void textSave.flush()
    void bubbleSave.flush()
    cropSave.destroy()
    textSave.destroy()
    bubbleSave.destroy()
  })

  const cropState = cropSave.state
  const textState = textSave.state
  const cropError = cropSave.error
  const textError = textSave.error
  const bubbleState = bubbleSave.state
  const rank: SaveStateName[] = ['error', 'saving', 'unsaved', 'saved']
  const overall = $derived(rank.find((s) => s === $cropState || s === $textState || s === $bubbleState) ?? 'saved')

  async function flushAll(): Promise<boolean> {
    for (const save of [cropSave, textSave, bubbleSave]) {
      await save.flush()
      if (get(save.state) === 'error') {
        act.error = `Your last edit could not be saved: ${get(save.error) ?? 'unknown problem'}`
        return false
      }
    }
    return true
  }

  // ------------------------------------------------------------------ editing

  function cropped(panelId: string, next: Crop): void {
    const panel = findPanel(panelId)
    if (!panel) return
    panel.crop = next
    dirtyCrops.add(panelId)
  }

  function committed(panelId: string, now: boolean): void {
    dirtyCrops.add(panelId)
    cropSave.schedule()
    if (now) void cropSave.flush()
  }

  function bubbled(panelId: string, next: PlanBubble[]): void {
    const panel = findPanel(panelId)
    if (!panel) return
    panel.bubbles = next
    dirtyBubbles.add(panelId)
  }

  function bubbleCommitted(panelId: string, now: boolean): void {
    dirtyBubbles.add(panelId)
    bubbleSave.schedule()
    if (now) void bubbleSave.flush()
  }

  function typed(panelId: string): void {
    dirtyTexts.add(panelId)
    textSave.schedule()
  }

  const detail = (e: unknown): string => {
    if (e instanceof ApiError && e.detail?.length) return e.detail.map((d) => d.msg).join(' ')
    return message(e)
  }

  const nameOfIllustration = (id: string): string => {
    const index = plan?.pages.findIndex((p) => p.panels.some((x) => x.illustration_id === id)) ?? -1
    if (index >= 0) return `Page ${index + 1}`
    const found = plan?.illustrations.find((i) => i.id === id)
    return found?.kind === 'back_cover' ? 'The back cover' : found?.kind === 'cover' ? 'The cover' : id
  }

  function ask(names: string[]): Promise<boolean> {
    return new Promise((resolve) => {
      asking = { names, resolve }
    })
  }

  function answered(id: string): void {
    const question = asking
    asking = null
    question?.resolve(id === 'go')
  }

  /** Change a page's template. Asks first when that makes pictures out of date. False if nothing changed. */
  async function setTemplate(pageId: string, template: string, record: boolean): Promise<boolean> {
    act.error = null
    if (!(await flushAll())) return false
    const page = plan?.pages.find((p) => p.id === pageId)
    if (!page) return false
    const before = page.template
    if (before === template) return true
    const done = await act.run(async () => {
      try {
        const path = `${base}/layout/pages/${encodeURIComponent(pageId)}/template`
        const asked = await api.put<LayoutView>(path, { template, dry_run: true })
        if (asked.stales?.length && !(await ask(asked.stales.map(nameOfIllustration)))) return false
        const next = await server.action(api.put<LayoutView>(path, { template, dry_run: false }), (r) => r)
        seen = keyOf(next.book, runs)
        onbook(next.book)
        previewVersion += 1
        if (record) history.push({ kind: 'template', pageId, before, after: template })
        sync()
        return true
      } catch (e) {
        throw new Error(detail(e))
      }
    })
    return done ?? false
  }

  /** The dropdown always shows the page's own template: a change that was refused or declined shows as it was. */
  async function chooseTemplate(pageId: string, template: string): Promise<void> {
    await setTemplate(pageId, template, true)
  }

  // ------------------------------------------------------------------ undo

  let applying = false

  async function apply(entry: Entry, which: 'before' | 'after'): Promise<boolean> {
    applying = true
    try {
      if (entry.kind === 'template') return await setTemplate(entry.pageId, entry[which], false)
      if (entry.kind === 'crop') {
        const panel = findPanel(entry.panelId)
        if (!panel) return false
        panel.crop = { ...entry[which] }
        dirtyCrops.add(entry.panelId)
        await saveCrop(entry.panelId)
      } else if (entry.kind === 'bubbles') {
        const panel = findPanel(entry.panelId)
        if (!panel) return false
        panel.bubbles = clone(entry[which])
        dirtyBubbles.add(entry.panelId)
        await saveBubbles(entry.panelId)
      } else {
        texts[entry.panelId] = clone(entry[which])
        dirtyTexts.add(entry.panelId)
        await saveText(entry.panelId)
      }
      return true
    } catch (e) {
      act.error = detail(e)
      putBack(entry) // the server refused: the screen shows what the server has
      return false
    } finally {
      applying = false
    }
  }

  /** An undo or redo did not reach the server: show again what the server has, and forget the edit. */
  function putBack(entry: Entry): void {
    if (entry.kind === 'crop') {
      const panel = findPanel(entry.panelId)
      if (panel && savedCrops[entry.panelId]) panel.crop = { ...savedCrops[entry.panelId] }
      dirtyCrops.delete(entry.panelId)
    } else if (entry.kind === 'bubbles') {
      const panel = findPanel(entry.panelId)
      if (panel && savedBubbles[entry.panelId] !== undefined) panel.bubbles = JSON.parse(savedBubbles[entry.panelId])
      dirtyBubbles.delete(entry.panelId)
    } else if (entry.kind === 'text') {
      if (savedTexts[entry.panelId] !== undefined) texts[entry.panelId] = JSON.parse(savedTexts[entry.panelId])
      dirtyTexts.delete(entry.panelId)
    }
  }

  async function step(direction: 'undo' | 'redo'): Promise<void> {
    if (locked || act.working || asking) return
    act.error = null
    if (!(await flushAll())) return
    const entry = direction === 'undo' ? history.undo() : history.redo()
    sync()
    if (!entry) return
    selectedId = entry.kind === 'template' ? entry.pageId : (plan?.pages.find((p) => p.panels.some((x) => x.id === entry.panelId))?.id ?? selectedId)
    const ok = await apply(entry, direction === 'undo' ? 'before' : 'after')
    if (!ok) {
      if (direction === 'undo') history.redo()
      else history.undo()
      sync()
    }
  }

  /** Text fields keep their own undo; so does anything else that takes typing. */
  function typing(target: EventTarget | null): boolean {
    if (!(target instanceof HTMLElement)) return false
    if (target.isContentEditable || target instanceof HTMLTextAreaElement) return true
    if (target instanceof HTMLInputElement) return !['range', 'checkbox', 'radio', 'button'].includes(target.type)
    return false
  }

  function keydown(event: KeyboardEvent): void {
    if (!(event.ctrlKey || event.metaKey) || event.key.toLowerCase() !== 'z' || event.altKey) return
    if (typing(event.target)) return
    event.preventDefault()
    void step(event.shiftKey ? 'redo' : 'undo')
  }

  // ------------------------------------------------------------------ pages

  interface PageEntry {
    sheet: Sheet
    label: string
    pageIndex: number
  }

  const KIND_LABELS: Record<string, string> = {
    cover: 'Cover',
    title: 'Title page',
    dedication: 'Dedication',
    end: 'End page',
    back_cover: 'Back cover',
  }

  const entries = $derived<PageEntry[]>(
    (view?.pages ?? [])
      .filter((s) => s.half !== 'right') // a spread is one entry
      .map((sheet) => {
        const pageIndex = sheet.kind === 'content' ? (plan?.pages.findIndex((p) => p.id === sheet.page_id) ?? -1) : -1
        const spread = sheet.half === 'left'
        return {
          sheet,
          pageIndex,
          label: sheet.kind === 'content' ? `Page ${pageIndex + 1}${spread ? ' (two-page spread)' : ''}` : (KIND_LABELS[sheet.kind] ?? sheet.kind),
        }
      }),
  )

  const selected = $derived(entries.find((e) => e.sheet.page_id === selectedId) ?? null)
  const selectedPage = $derived(selected && plan ? (plan.pages.find((p) => p.id === selected.sheet.page_id) ?? null) : null)

  async function select(pageId: string): Promise<void> {
    if (pageId === selectedId) return
    await flushAll()
    selectedId = pageId
  }

  // An issue's link names what to look at: a page (front matter too), a panel, or the picture on
  // one. The page is selected, then the thing itself gets the focus.
  const SHEET_OF_COVER: Record<string, string> = { cover: 'cover', 'back-cover': 'back-cover' }
  let focused: string | null = null
  $effect(() => {
    if (!focus || !view || !plan || focus === focused) return
    focused = focus
    const at = focus.indexOf('/')
    const [kind, id] = [focus.slice(0, at), focus.slice(at + 1)]
    let sheetId: string | undefined
    if (kind === 'page') sheetId = view.pages.find((s) => s.page_id === id)?.page_id
    else if (kind === 'panel') sheetId = plan.pages.find((p) => p.panels.some((x) => x.id === id))?.id
    else if (kind === 'illustration') {
      sheetId =
        plan.pages.find((p) => p.panels.some((x) => x.illustration_id === id))?.id ??
        view.pages.find((s) => s.page_id === SHEET_OF_COVER[id])?.page_id
    }
    if (!sheetId) return
    selectedId = sheetId
    void tick().then(() => focusTarget(focus))
  })

  const templates = $derived(templatesOf(book.spec))
  // A picture book's dialogue is in its prose; only comics, and older picture books, have lines apart.
  const prose = $derived(
    book.spec.format.kind !== 'comic' && !Object.values(texts).some((beats) => beats.some((b) => b.lines.length > 0)),
  )
  const illustrationOf = (panel: PlanPanel) => plan?.illustrations.find((i) => i.id === panel.illustration_id)
  const pictureOf = (panel: PlanPanel) => (panel.illustration_id && view?.pictures[panel.illustration_id]) || null

  // Where the pages stand, for the footer: the pictures that are still missing or out of date.
  const footerStatus = $derived.by(() => {
    if (!view || !plan) return 'No pages to lay out yet.'
    const pictures = Object.values(view.pictures)
    const missing = pictures.filter((p) => p === null).length
    const stale = pictures.filter((p) => p?.status === 'stale').length
    const parts = [
      ...(missing > 0 ? [`${missing} ${missing === 1 ? 'picture is' : 'pictures are'} not chosen yet`] : []),
      ...(stale > 0 ? [`${stale} ${stale === 1 ? 'picture is' : 'pictures are'} out of date`] : []),
    ]
    return parts.length > 0 ? `${parts.join(', ')}.` : 'Every page has its picture. Export checks that all the text fits.'
  })
</script>

<svelte:window onkeydown={keydown} />

{#snippet bubbleLayer(panelId: string)}
  {@const found = findPanel(panelId)}
  {#if found?.bubbles?.length && selectedPage?.panels.some((p) => p.id === panelId) && selected}
    {@const where = `page ${selected.pageIndex + 1}, panel ${selectedPage.panels.findIndex((p) => p.id === panelId) + 1}`}
    <BubbleHandles
      bubbles={found.bubbles}
      label={where}
      disabled={locked || act.working}
      onchange={(next) => bubbled(panelId, next)}
      oncommit={(now) => bubbleCommitted(panelId, now)}
    />
  {/if}
{/snippet}

<section class="layout">
  <StepHeader title="Layout">
    {#snippet intro()}
      Look at every page as it will be printed, move the focus of a picture, and fix the text. Pictures made for the shape of a page only change when you change that shape.
    {/snippet}
    {#snippet tools()}
      <button type="button" class="btn small" disabled={locked || act.working || !canUndo} onclick={() => step('undo')}>Undo</button>
      <button type="button" class="btn small" disabled={locked || act.working || !canRedo} onclick={() => step('redo')}>Redo</button>
      <SaveState state={readOnly ? 'saved' : overall} message={$cropError ?? $textError} />
    {/snippet}
  </StepHeader>

  {#if loadError}<div class="banner error" role="alert">{loadError}</div>{/if}
  {#if act.error}<div class="banner error" role="alert">{act.error}</div>{/if}
  {#if writing}
    <p class="banner" role="status" aria-label="Text is being written">The story or the pages are being written. Editing waits until that is done.</p>
  {/if}
  {#if storyNote}
    <p class="banner" role="note" aria-label="Story text changed">
      Page text belongs to the story, so the Story step now reads “Changes not approved”. Nothing else changed: the pictures stay as they are.
    </p>
  {/if}

  {#if view && !plan}
    <p class="muted empty">There are no pages to lay out. <a href="#/book/{encodeURIComponent(bookId)}/pages">Plan the pages first.</a></p>
  {:else if view && plan}
    <div class="grid">
      <nav aria-label="Pages in the book" class="pages">
        <ol aria-label="Pages">
          {#each entries as entry (entry.sheet.page_id)}
            {@const stale = entry.pageIndex >= 0 && (plan.pages[entry.pageIndex]?.panels ?? []).some((p) => pictureOf(p)?.status === 'stale')}
            <li>
              <button
                type="button"
                class="page-button"
                data-focus="page/{entry.sheet.page_id}"
                aria-current={entry.sheet.page_id === selectedId ? 'true' : undefined}
                onclick={() => select(entry.sheet.page_id)}
              >
                {entry.label}
                {#if stale}<span class="badge stale">Out of date</span>{/if}
              </button>
            </li>
          {/each}
        </ol>
      </nav>

      <div class="stage">
        <PagePreview
          {bookId}
          page={selected?.sheet.number ?? null}
          version={previewVersion}
          label={selected ? selected.label.toLowerCase() : 'the page'}
          panel={bubbleLayer}
        />
        {#if selectedPage?.panels.some((p) => p.bubbles?.length)}
          <p class="muted small">Drag a speech bubble on the preview to move it, and drag its dot to point the tail at the speaker.</p>
        {/if}
        <p class="muted small">The preview shows placeholders where a picture is missing. Nothing is cut off: text that does not fit is reported in Export.</p>
      </div>

      <aside class="side" aria-label="Edit {selected?.label ?? 'the page'}">
        {#if selectedPage && selected}
          {@const n = selected.pageIndex + 1}
          <label class="field">
            <span>Template</span>
            <Select
              id="layout-template"
              ariaLabel="Template, page {n}"
              bind:value={() => selectedPage?.template ?? '', () => {}}
              disabled={locked || act.working}
              options={templates.map((t) => ({ value: t, label: TEMPLATE_NAMES[t] ?? t }))}
              onchange={(template) => chooseTemplate(selectedPage.id, template)}
            />
          </label>
          {#each selectedPage.panels as panel, p (panel.id)}
            {@const picture = pictureOf(panel)}
            {@const where = selectedPage.panels.length > 1 ? `page ${n}, panel ${p + 1}` : `page ${n}`}
            <section class="panel" aria-label="Panel {p + 1} of page {n}" data-focus="panel/{panel.id}" tabindex="-1">
              {#if selectedPage.panels.length > 1}<h3 class="panel-heading">Panel {p + 1}</h3>{/if}
              {#if panel.illustration_id === null}
                <p class="muted nopicture">Text only: this page has no picture. Choose another template to give it one.</p>
              {:else}
              <div class="picture" data-focus="illustration/{panel.illustration_id}" tabindex="-1">
              {#if picture && panel.crop}
                <CropHandles
                  src={fileUrl(bookId, picture.path, 1024)}
                  aspect={illustrationOf(panel)?.aspect_ratio ?? 1}
                  crop={panel.crop}
                  label={where}
                  disabled={locked || act.working}
                  onchange={(next) => cropped(panel.id, next)}
                  oncommit={(now) => committed(panel.id, now)}
                />
                {#if picture.status === 'stale'}
                  <p class="muted small"><span class="badge stale">Out of date</span> The picture was made for something that has changed. <a href="#/book/{encodeURIComponent(bookId)}/illustrations?focus=illustration%2F{encodeURIComponent(panel.illustration_id)}">Make a new one</a></p>
                {/if}
              {:else}
                <p class="muted nopicture"><strong>No picture yet</strong> <a href="#/book/{encodeURIComponent(bookId)}/illustrations?focus=illustration%2F{encodeURIComponent(panel.illustration_id)}">Make the pictures</a></p>
              {/if}
              </div>
              {/if}
              {#if texts[panel.id]?.length}
                <TextEditor
                  bind:beats={texts[panel.id]}
                  characters={book.spec.characters}
                  cast={(illustrationOf(panel)?.cast ?? []).map((m) => m.character_id)}
                  language={book.spec.language}
                  {prose}
                  disabled={locked || act.working}
                  onedit={() => typed(panel.id)}
                  onleave={() => void textSave.flush()}
                />
              {:else if panel.beat_ids.length === 0}
                <p class="muted">This panel has no story text to edit.</p>
              {:else}
                <p class="banner warning" role="status">
                  This page's text no longer matches the story, because the beats it shows were replaced, so it cannot be edited here.
                  <a href="#/book/{encodeURIComponent(bookId)}/pages">Plan the pages again</a> to bring it in line.
                </p>
              {/if}
            </section>
          {/each}
        {:else if selected}
          <p class="muted">{selected.label} comes from the book settings (title, dedication and closing line), not from the pages.</p>
        {/if}
      </aside>
    </div>
  {:else if !loadError}
    <p class="muted" aria-live="polite">Loading the layout…</p>
  {/if}

  <StepFooter status={footerStatus} primary={continueTo(bookId, 'layout')} />
</section>

{#if asking}
  {@const names = asking.names}
  {@const one = names.length === 1}
  <ConfirmDialog
    title="This changes the shape of a picture"
    message="{names.join(', ')} {one ? 'was' : 'were'} made for the old shape, so {one ? 'its picture goes' : 'their pictures go'} out of date. Nothing is deleted: you can make a new version or accept the old one as it is."
    dismissId="keep"
    onchoose={answered}
    choices={[
      { id: 'keep', label: 'Keep the template' },
      { id: 'go', label: `Change the template and mark ${one ? 'the picture' : 'the pictures'} out of date`, kind: 'primary' },
    ]}
  />
{/if}

<style>
  .layout {
    display: grid;
    gap: 1rem;
  }
  .grid {
    display: grid;
    grid-template-columns: 11rem minmax(0, 1fr) 22rem;
    gap: 1rem;
    align-items: start;
  }
  .pages ol {
    list-style: none;
    margin: 0;
    padding: 0;
    display: grid;
    gap: 0.25rem;
  }
  .page-button {
    width: 100%;
    text-align: left;
    padding: 0.45rem 0.65rem;
    border: 1px solid var(--border);
    border-radius: var(--radius-s);
    background: var(--surface);
    color: var(--text);
    cursor: pointer;
    display: flex;
    justify-content: space-between;
    gap: 0.4rem;
    align-items: center;
  }
  .page-button[aria-current='true'] {
    background: var(--accent-soft);
    border-color: var(--accent);
    color: var(--accent);
    font-weight: 600;
  }
  .stage {
    display: grid;
    gap: 0.5rem;
    min-width: 0;
  }
  .side {
    display: grid;
    gap: 1rem;
    min-width: 0;
  }
  .panel {
    display: grid;
    gap: 0.8rem;
  }
  .panel-heading {
    font-size: 0.95rem;
    padding-top: 0.2rem;
    border-top: 1px solid var(--border);
  }
  .panel:first-of-type .panel-heading {
    border-top: 0;
  }
  .field {
    display: grid;
    gap: 0.25rem;
    font-size: 0.9rem;
  }
  .empty {
    text-align: center;
  }
  .small {
    font-size: 0.85rem;
    margin: 0;
  }
  @media (max-width: 1200px) {
    .grid {
      grid-template-columns: 9rem minmax(0, 1fr);
    }
    .side {
      grid-column: 1 / -1;
    }
  }
</style>
