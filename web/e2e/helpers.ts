import { execFileSync } from 'node:child_process'
import { existsSync, readdirSync, readFileSync } from 'node:fs'
import { join } from 'node:path'
import { expect, type Locator, type Page } from '@playwright/test'
import { LANGUAGES } from '../src/lib/languages.ts'
import { DATA_DIR, TOKEN } from './settings.ts'

export const bookIdOf = (page: Page): string => {
  const match = /#\/book\/([^/?]+)/.exec(page.url())
  if (!match) throw new Error(`Not on a book: ${page.url()}`)
  return decodeURIComponent(match[1])
}

/** Opens the app the way the desktop window does: once with the token, which sets the cookie. */
export async function openApp(page: Page): Promise<void> {
  await page.goto(`/?token=${TOKEN}`)
  await expect(page.getByRole('heading', { name: 'Your books' })).toBeVisible()
  // the server runs on fake providers, and says so
  await expect(page.getByRole('status').filter({ hasText: 'Test mode: fake providers' })).toBeVisible()
}

/**
 * Chooses an option of an in-page dropdown the way a person does: click the one named `label`,
 * then click the option named `option` in its list. (A native `selectOption` does not work on it.)
 */
export async function chooseOption(page: Page, label: string | RegExp, option: string | RegExp): Promise<void> {
  const trigger = page.getByRole('combobox', { name: label, exact: typeof label === 'string' })
  await trigger.click()
  const list = page.locator(`[id="${await trigger.getAttribute('aria-controls')}"]`)
  await expect(list).toBeVisible()
  await list.getByRole('option', { name: option, exact: typeof option === 'string' }).click()
  await expect(list).toBeHidden()
}

export async function createBook(
  page: Page,
  options: { title: string; pages: number; format: RegExp; style?: RegExp; language?: string; pictures?: string },
): Promise<string> {
  await page.getByRole('link', { name: 'New book', exact: true }).click()
  await page.getByLabel('Title', { exact: true }).fill(options.title)
  const code = options.language ?? 'pl'
  await chooseOption(page, 'Language', LANGUAGES.find((l) => l.code === code)?.name ?? code)
  await page.getByLabel('Number of story pages').fill(String(options.pages))
  await page.getByRole('radio', { name: options.format }).check({ force: true })
  if (options.pictures) await chooseOption(page, 'Pictures', options.pictures)
  if (options.style) await page.getByRole('radio', { name: options.style }).check({ force: true })
  await page.getByRole('button', { name: 'Create book' }).click()
  await expect(page).toHaveURL(/#\/book\/[^/]+\/story/)
  return bookIdOf(page)
}

export async function step(page: Page, name: string): Promise<void> {
  await page.getByRole('navigation', { name: 'Book steps' }).getByRole('link', { name: new RegExp(`^${name}`) }).click()
  await expect(page.getByRole('heading', { level: 1, name })).toBeVisible()
}

const card = (page: Page, name: string): Locator => page.getByRole('article', { name, exact: true })

/** Names a main character on the Story step, before the story is written. */
export async function addMainCharacter(
  page: Page,
  name: string,
  words: string,
  kind: 'Person' | 'Animal' | 'Animal that talks' = 'Person',
): Promise<void> {
  const main = page.getByRole('region', { name: 'Main characters' })
  await main.getByLabel('Name', { exact: true }).fill(name)
  if (kind !== 'Person') await chooseOptionIn(page, main, 'Kind', kind)
  await main.getByLabel('A few words').fill(words)
  await main.getByRole('button', { name: 'Add character' }).click()
  await expect(main.getByRole('listitem').filter({ hasText: name })).toContainText(words)
}

/**
 * An animal character's card: what the story said it looks like is there, "Write from description"
 * writes it anew (the fake text provider answers), the body is a real animal, and both are still
 * there after the page is reloaded.
 */
export async function checkAnimalLookAndBody(page: Page, name: string): Promise<void> {
  const who = card(page, name)
  await expect(who.getByRole('combobox', { name: 'Kind', exact: true })).toContainText('Animal')
  await expect(who.getByRole('combobox', { name: 'Body', exact: true })).toContainText('Real animal')
  const drawnAs = who.getByLabel('Drawn as')
  await expect(drawnAs).not.toHaveValue('')
  await drawnAs.fill('')
  await drawnAs.blur()
  await who.getByRole('button', { name: 'Write from description' }).click()
  await expect(drawnAs).not.toHaveValue('')
  await expect(who.getByText('Saved', { exact: true }).first()).toBeVisible()
  const written = await drawnAs.inputValue()
  await page.reload()
  const again = card(page, name)
  await expect(again.getByLabel('Drawn as')).toHaveValue(written)
  await expect(again.getByRole('combobox', { name: 'Body', exact: true })).toContainText('Real animal')
}

/** The looks of who and what the fake story always brings in: an owl and a meadow. */
export async function approveFound(page: Page): Promise<void> {
  await step(page, 'Characters')
  await approveCharacter(page, 'Hoot')
  await step(page, 'Places & things')
  await approvePlace(page, 'Sunny Meadow')
}

/** Like `chooseOption`, for the dropdown named `label` inside one card. */
async function chooseOptionIn(page: Page, within: Locator, label: string, option: string): Promise<void> {
  const trigger = within.getByRole('combobox', { name: label, exact: true })
  await trigger.click()
  const list = page.locator(`[id="${await trigger.getAttribute('aria-controls')}"]`)
  await expect(list).toBeVisible()
  await list.getByRole('option', { name: option, exact: true }).click()
  await expect(list).toBeHidden()
}

/** Designs, views and approval for one character: every choice is made, nothing is automatic. */
export async function approveCharacter(page: Page, name: string): Promise<void> {
  const who = card(page, name)
  await who.getByRole('button', { name: 'Generate designs' }).click()
  const design = who.getByRole('button', { name: 'Choose design 1', exact: true })
  await expect(design).toBeVisible()
  await design.click()
  await expect(design).toHaveAttribute('aria-pressed', 'true')
  await who.getByRole('button', { name: 'Generate views from the chosen design' }).click()
  for (const view of ['face view', 'full body view', 'three-quarter view']) {
    const pick = who.getByRole('button', { name: `Choose ${view} 1`, exact: true })
    await expect(pick).toBeVisible()
    await pick.click()
    await expect(pick).toHaveAttribute('aria-pressed', 'true')
  }
  await who.getByRole('button', { name: 'Approve references' }).click()
  await expect(who.getByText('Approved', { exact: true }).first()).toBeVisible()
}

export async function writeStory(page: Page): Promise<void> {
  await step(page, 'Story')
  await page.getByLabel('Premise').fill('Two friends find a kite and follow it to the moon.')
  await page.getByLabel('Tone').fill('warm')
  await page.getByRole('button', { name: 'Generate outline' }).click()
  await expect(page.getByRole('textbox', { name: 'Outline, beat 1' })).toBeVisible()
  await page.getByRole('button', { name: 'Write story' }).click()
  await expect(page.getByRole('textbox', { name: 'Narration, beat 1' })).toBeVisible()
  // who and what the story has is listed, and not one picture was made
  const cast = page.getByRole('region', { name: 'Who and what is in the story' })
  await expect(cast.getByRole('listitem').filter({ hasText: 'From the story' })).toHaveCount(2)
  await expect(cast).toContainText('Hoot')
  await expect(cast).toContainText('Sunny Meadow')
  await page.getByRole('button', { name: 'Approve story' }).click()
  await expect(page.getByRole('region', { name: 'Approval' }).getByText('Approved', { exact: true })).toBeVisible()
}

export async function planPages(page: Page, count: number): Promise<void> {
  await step(page, 'Pages')
  await page.getByRole('button', { name: 'Plan pages' }).click()
  await expect(page.getByRole('textbox', { name: /^Picture description, page 1/ }).first()).toBeVisible()
  await expect(page.getByRole('list', { name: 'Pages' }).getByRole('listitem')).toHaveCount(count)
  await page.getByRole('button', { name: 'Approve pages' }).click()
  await expect(page.getByRole('region', { name: 'Approval' }).getByText('Approved', { exact: true })).toBeVisible()
}

const illustrationCards = (page: Page): Locator => page.locator('article[data-focus^="illustration/"]')

const review = (page: Page): Locator => page.getByRole('dialog', { name: 'Review pictures' })

/** Chooses the first version of every picture that has versions but no choice, in the review:
 *  the first such picture is opened, and "Choose & next" goes on to the next one, in order. */
export async function chooseVersions(page: Page): Promise<number> {
  const names = await illustrationCards(page).evaluateAll((els) =>
    els
      .filter((el) => el.textContent?.includes('Choose one'))
      .map((el) => el.getAttribute('aria-label') ?? ''),
  )
  if (names.length === 0) return 0
  await page.getByRole('button', { name: `Open ${names[0]}`, exact: true }).click()
  const drawer = review(page)
  for (const name of names) {
    const detail = drawer.getByRole('region', { name: `${name} in detail` })
    await expect(detail).toBeVisible()
    const pick = detail.getByRole('button', { name: 'Choose version 1', exact: true })
    await expect(pick).toBeVisible()
    await pick.click()
    await expect(pick).toHaveAttribute('aria-pressed', 'true')
    await drawer.getByRole('button', { name: 'Choose & next' }).click()
  }
  await expect(drawer.getByText('Every picture has a version chosen.')).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(drawer).toBeHidden()
  return names.length
}

async function confirmBatch(page: Page): Promise<void> {
  // the question before a batch (the review may be open behind it): every picture is made here
  const go = /^(Make \d+ images?|Approve and generate)$/
  const dialog = page.getByRole('dialog').filter({ has: page.getByRole('button', { name: go }) })
  await expect(dialog).toBeVisible()
  await expect(dialog).toContainText(/This will make \d+ image requests? on this computer\./)
  await dialog.getByRole('button', { name: go }).click()
  await expect(dialog).toBeHidden()
}

type IllustrationsAnswer = {
  pilot: { ids: string[] }
  illustrations: { id: string; candidate_count: number }[]
}

/** What the server has made so far (the truth the screen has to catch up with). */
async function madeSoFar(page: Page): Promise<IllustrationsAnswer> {
  const answer = await page.request.get(`/api/books/${encodeURIComponent(bookIdOf(page))}/illustrations`)
  expect(answer.ok()).toBe(true)
  return (await answer.json()) as IllustrationsAnswer
}

/** Every one of `count` pictures shows "Choose one" or "Chosen": the screen has caught up. */
const shownMade = (page: Page, count: number) =>
  expect(illustrationCards(page).filter({ hasText: /Choose one|Chosen/ })).toHaveCount(count)

/** The pilot, marked OK once every pilot scene has a choice, then the rest of the book. */
export async function makePictures(page: Page, total: number): Promise<void> {
  await step(page, 'Illustrations')
  await page.getByRole('button', { name: 'Generate pilot' }).click()
  await confirmBatch(page)
  // wait for the server to have every pilot scene, then for the screen to show all of them
  await expect
    .poll(async () => {
      const made = await madeSoFar(page)
      const ids = made.pilot.ids
      return ids.length > 0 && ids.every((id) => (made.illustrations.find((i) => i.id === id)?.candidate_count ?? 0) > 0)
    })
    .toBe(true)
  const pilot = (await madeSoFar(page)).pilot.ids.length
  await shownMade(page, pilot)
  expect(await chooseVersions(page)).toBe(pilot)
  await page.getByRole('button', { name: 'The pilot looks right' }).click()
  await expect(page.getByText('Pilot marked OK')).toBeVisible()
  await page.getByRole('button', { name: 'Generate all' }).click()
  await confirmBatch(page)
  // every picture has versions on the server, and the screen shows each of them
  await expect
    .poll(async () => {
      const made = await madeSoFar(page)
      return made.illustrations.length === total && made.illustrations.every((i) => i.candidate_count > 0)
    })
    .toBe(true)
  await shownMade(page, total)
  await chooseVersions(page)
  await expect(page.getByText('Chosen', { exact: true })).toHaveCount(total)
}

/** Going back: change what a character looks like and see which pictures it makes out of date. */
export async function goBackAndChangeACharacter(page: Page, name: string): Promise<void> {
  await step(page, 'Characters')
  const who = card(page, name)
  // an approved character is one row: open it to change it
  await who.getByRole('button', { name: 'Edit', exact: true }).click()
  const field = who.getByLabel('What they look like')
  await field.fill('A tall child with a bright red scarf and curly hair')
  await field.blur()
  await expect(who.getByRole('status').filter({ hasText: 'changed after these references were approved' })).toBeVisible()
  await expect(page.getByRole('navigation', { name: 'Book steps' }).getByRole('link', { name: /^Characters/ })).toContainText('1 stale')
  // the character is drawn again from the new description and approved again, so that new
  // pictures may use it (approving the old pictures would leave them out of date)
  await who.getByRole('button', { name: 'Generate designs' }).click()
  const designs = who.getByRole('button', { name: /^Choose design \d+$/ })
  await expect(designs).toHaveCount(6)
  await designs.last().click()
  await who.getByRole('button', { name: 'Generate views from the chosen design' }).click()
  for (const view of ['face view', 'full body view', 'three-quarter view']) {
    const picks = who.getByRole('button', { name: new RegExp(`^Choose ${view} \\d+$`) })
    await expect(picks).toHaveCount(2)
    await picks.last().click()
    await expect(picks.last()).toHaveAttribute('aria-pressed', 'true')
  }
  await who.getByRole('button', { name: 'Approve references' }).click()
  await expect(who.getByText('Approved', { exact: true }).first()).toBeVisible()

  // the Illustrations step says which pictures that made out of date, all at once
  await step(page, 'Illustrations')
  const banner = page.getByRole('region', { name: 'Out of date pictures' })
  await expect(banner).toContainText(`drawn with ${name}'s old look`)
  const stale = illustrationCards(page).filter({ hasText: 'Out of date' })
  await expect(stale.first()).toBeVisible()
  const count = await stale.count()
  expect(count).toBeGreaterThanOrEqual(2)
  const [first] = await stale.evaluateAll((els) => els.map((el) => el.getAttribute('aria-label') ?? ''))

  // review them one by one: the first is drawn again, a new version chosen by the author
  await banner.getByRole('button', { name: 'Review one by one →' }).click()
  const drawer = review(page)
  const detail = drawer.getByRole('region', { name: `${first} in detail` })
  await expect(detail).toBeVisible()
  await detail.getByRole('button', { name: 'Generate more' }).click()
  await confirmBatch(page)
  const fresh = detail.getByRole('button', { name: 'Choose version 4', exact: true })
  await expect(fresh).toBeVisible()
  await fresh.click()
  await expect(detail.getByRole('button', { name: 'Accept as is' })).toBeHidden()
  await detail.getByRole('button', { name: 'Close' }).click()
  await expect(drawer).toBeHidden()
  await expect(card(page, first)).toContainText('Chosen')

  // and keep all the others as they are, in one go
  await expect(banner).toContainText(`${count - 1} ${count - 1 === 1 ? 'picture was' : 'pictures were'} drawn`)
  await banner.getByRole('button', { name: 'Keep all as they are' }).click()
  await expect(banner).toBeHidden()
  await expect(illustrationCards(page).filter({ hasText: 'Out of date' })).toHaveCount(0)
  await expect(illustrationCards(page).filter({ hasText: 'Accepted as is' })).toHaveCount(count - 1)
  await expect(card(page, first)).toBeVisible()
}

/** Where the first bubble of the first panel of page 1 is, as the book's files on disk say (the
 *  current plan revision), not as the server's memory or the page say. */
export function bubbleOnDisk(bookId: string): { x: number; y: number } {
  const folder = join(DATA_DIR, 'books', bookId)
  const state = JSON.parse(readFileSync(join(folder, 'state.json'), 'utf-8')) as { current: { plan: string } }
  const plan = JSON.parse(readFileSync(join(folder, 'plan', `${state.current.plan}.json`), 'utf-8')) as {
    pages: { panels: { bubbles: { x: number; y: number }[] }[] }[]
  }
  const { x, y } = plan.pages[0].panels[0].bubbles[0]
  return { x, y }
}

export async function exportBook(page: Page): Promise<string> {
  await step(page, 'Export')
  await page.getByRole('button', { name: 'Export the book' }).click()
  const exports = page.getByRole('list', { name: 'Exports' })
  await expect(exports.getByRole('listitem').first()).toContainText('Up to date')
  await expect(exports.getByRole('button', { name: 'Open the PDF' })).toBeVisible()
  return exportedPdf(bookIdOf(page))
}

/** The PDF of the newest export in the book's folder (the files are the evidence, not the UI). */
export function exportedPdf(bookId: string): string {
  const exports = join(DATA_DIR, 'books', bookId, 'exports')
  const folders = readdirSync(exports).filter((n) => !n.startsWith('.')).sort()
  expect(folders.length).toBeGreaterThan(0)
  const pdf = join(exports, folders[folders.length - 1], 'book.pdf')
  const found = readdirSync(join(exports, folders[folders.length - 1])).find((n) => n.endsWith('.pdf'))
  expect(found, `a PDF in ${folders[folders.length - 1]}`).toBeTruthy()
  return existsSync(pdf) ? pdf : join(exports, folders[folders.length - 1], found as string)
}

/** Number of pages and the text of a PDF, read with pypdf (a development dependency). */
export function readPdf(path: string): { pages: number; text: string } {
  const script = [
    'import sys, json',
    'from pypdf import PdfReader',
    'r = PdfReader(sys.argv[1])',
    'print(json.dumps({"pages": len(r.pages), "text": " ".join(p.extract_text() for p in r.pages)}))',
  ].join('\n')
  const out = execFileSync('uv', ['run', 'python', '-I', '-c', script, path], { cwd: join(import.meta.dirname, '..', '..'), encoding: 'utf8' })
  return JSON.parse(out.trim().split('\n').pop() as string)
}

// ------------------------------------------------------------------------------ places & things

/** A 1x1 PNG: a photo the intake accepts (it is decoded and stored again with only the picture in it). */
const PHOTO = Buffer.from(
  'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==',
  'base64',
)

/** Adds a place or a thing on the Places & things step; the description is saved when its box loses the focus. */
export async function addPlace(
  page: Page,
  name: string,
  options: { kind?: 'Place' | 'Thing'; description: string; photo?: boolean },
): Promise<void> {
  await step(page, 'Places & things')
  await page.getByRole('radio', { name: options.kind ?? 'Place' }).check()
  await page.getByLabel('New place or thing').fill(name)
  await page.getByRole('button', { name: 'Add', exact: true }).click()
  const it = card(page, name)
  await expect(it).toBeVisible()
  const field = it.getByLabel('What it looks like')
  await field.fill(options.description)
  await field.blur()
  if (options.photo) {
    await it.locator('input[type="file"]').setInputFiles({ name: 'photo.png', mimeType: 'image/png', buffer: PHOTO })
    await expect(it.getByRole('img', { name: 'Reference 1' })).toBeVisible()
  }
}

/** Looks, a choice and approval for one place or thing; `pick` is the look chosen (1 is the first). */
export async function approvePlace(page: Page, name: string, pick = 1): Promise<void> {
  const it = card(page, name)
  await it.getByRole('button', { name: 'Generate looks' }).click()
  const look = it.getByRole('button', { name: new RegExp(`^Choose look ${pick}$`) })
  await expect(look).toBeVisible()
  await look.click()
  await expect(look).toHaveAttribute('aria-pressed', 'true')
  await it.getByRole('button', { name: 'Approve look' }).click()
  await expect(it.getByText('Approved', { exact: true }).first()).toBeVisible()
}

/** Opens the card of an approved place or thing (it is one row until then). */
export async function openPlace(page: Page, name: string): Promise<Locator> {
  await step(page, 'Places & things')
  const it = card(page, name)
  const edit = it.getByRole('button', { name: 'Edit', exact: true })
  if (await edit.isVisible()) await edit.click()
  await expect(it.getByLabel('What it looks like')).toBeVisible()
  return it
}

/** "Use in scenes": ticks the pictures called `labels` and saves, once. */
export async function useInScenes(page: Page, name: string, labels: string[]): Promise<void> {
  const it = await openPlace(page, name)
  await it.getByRole('button', { name: /Use in scenes/ }).click()
  const group = it.getByRole('group', { name: 'Use in scenes' })
  for (const label of labels) await group.getByRole('checkbox', { name: new RegExp(`^${label}\\b`) }).check()
  await group.getByRole('button', { name: 'Save' }).click()
  await expect(group.getByText(/^Saved\./)).toBeVisible()
}

/** Changes what a place or thing looks like, as an author going back would. */
export async function changePlaceDescription(page: Page, name: string, description: string): Promise<Locator> {
  const it = await openPlace(page, name)
  const field = it.getByLabel('What it looks like')
  await field.fill(description)
  await field.blur()
  return it
}

/** The pictures (and how many versions each has) as the server has them now. */
export async function versionsByPicture(page: Page): Promise<Record<string, number>> {
  const made = await madeSoFar(page)
  return Object.fromEntries(made.illustrations.map((i) => [i.id, i.candidate_count]))
}

export { confirmBatch, illustrationCards }
