import { rmSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { expect, test } from '@playwright/test'
import {
  addMainCharacter,
  approveCharacter,
  approveFound,
  bookIdOf,
  bubbleOnDisk,
  checkAnimalLookAndBody,
  chooseVersions,
  confirmBatch,
  createBook,
  exportBook,
  goBackAndChangeACharacter,
  makePictures,
  openApp,
  planPages,
  readPdf,
  step,
  writeStory,
} from './helpers.ts'
import { DATA_DIR } from './settings.ts'

// A whole book through the real backend with fake providers: every choice is the author's click,
// including going back to change a character. The files on disk are the evidence at the end.

test.describe.configure({ mode: 'serial' })

test('a picture book: the story first, who it found, a picture on every second page, going back, a PDF of 6 pages', async ({ page }) => {
  await openApp(page)
  await createBook(page, { title: 'Księżycowy Królik', pages: 4, format: /^Square picture book/, pictures: 'On every second page' })

  await addMainCharacter(page, 'Max', 'A small boy with a green jumper and messy hair')
  await addMainCharacter(page, 'Zo', 'A girl with long braids and a yellow raincoat')
  await addMainCharacter(page, 'Pip', 'A small brown rabbit with floppy ears', 'Animal')
  await writeStory(page)
  await planPages(page, 4)
  await expect(page.getByText('Text only: this page has no picture.')).toHaveCount(2)

  // the pictures wait for the looks, and say whose
  await step(page, 'Illustrations')
  await expect(page.getByText('Pictures are drawn from approved looks.')).toContainText('Max')

  await step(page, 'Characters')
  await checkAnimalLookAndBody(page, 'Pip') // Drawn as and Body, and they survive a reload
  await approveCharacter(page, 'Max')
  await approveCharacter(page, 'Zo')
  await approveCharacter(page, 'Pip')
  await approveFound(page)
  await makePictures(page, 3) // two of the four pages, and the cover

  await goBackAndChangeACharacter(page, 'Max')

  // the layout: a text in Polish on page 2, which has no picture; it must reach the PDF
  await step(page, 'Layout')
  await page.getByRole('button', { name: /^Page 2/ }).click()
  const narration = page.getByRole('textbox', { name: 'Narration' }).first()
  await narration.fill('Zażółć gęślą jaźń wróciła do domu.')
  await narration.blur()
  await expect(page.getByText('Saved', { exact: false }).first()).toBeVisible()

  const pdf = await exportBook(page)
  const { pages, text } = readPdf(pdf)
  expect(pages).toBe(6) // cover, title page and four story pages
  expect(text).toContain('Zażółć gęślą jaźń wróciła do domu.')
  expect(text).toContain('Księżycowy Królik')

  // the sidebar now says the book is exported
  await expect(page.getByRole('navigation', { name: 'Book steps' }).getByRole('link', { name: /^Export/ })).toContainText('done')
})

test('a comic: two pages, a dragged bubble that is still there when the book is reopened', async ({ page }) => {
  await openApp(page)
  const id = await createBook(page, { title: 'Komiks Testowy', pages: 2, format: /^A4 comic/, style: /^Ink comic/ })

  await addMainCharacter(page, 'Max', 'A small boy with a green jumper and messy hair')
  await addMainCharacter(page, 'Zo', 'A girl with long braids and a yellow raincoat')
  await writeStory(page)
  await planPages(page, 2)
  await step(page, 'Characters')
  await approveCharacter(page, 'Max')
  await approveCharacter(page, 'Zo')
  await approveFound(page)
  await makePictures(page, 5) // the cover and two panels on each of the two pages

  await step(page, 'Layout')
  await page.getByRole('button', { name: /^Page 1/ }).click()
  const bubble = page.getByRole('button', { name: /^Speech bubble 1 on page 1, panel 1/ })
  await expect(bubble).toBeVisible()
  const before = await bubble.boundingBox()
  expect(before).not.toBeNull()
  const placed = bubbleOnDisk(id) // where the bubble starts, in the book's files
  const from = { x: before!.x + before!.width / 2, y: before!.y + before!.height / 2 }
  await page.mouse.move(from.x, from.y)
  await page.mouse.down()
  await page.mouse.move(from.x + 40, from.y + 30, { steps: 8 })
  await page.mouse.move(from.x + 90, from.y + 60, { steps: 8 })
  await page.mouse.up()
  const moved = await bubble.boundingBox()
  expect(Math.abs(moved!.x - before!.x) + Math.abs(moved!.y - before!.y)).toBeGreaterThan(40)

  // this edit reached the disk: a new plan revision whose bubble is somewhere else than it was
  await expect.poll(() => bubbleOnDisk(id), { message: 'the moved bubble is saved in the book' }).not.toEqual(placed)
  const stored = bubbleOnDisk(id)
  expect(Math.abs(stored.x - placed.x) + Math.abs(stored.y - placed.y)).toBeGreaterThan(0.01)

  // leave the book, make the server forget it (so that opening reads the files again), and reload
  await page.getByRole('navigation', { name: 'Main' }).getByRole('link', { name: 'Library' }).click()
  await expect(page.getByRole('heading', { name: 'Your books' })).toBeVisible()
  expect((await page.request.post(`/api/books/${id}/close`)).ok()).toBe(true)
  await page.reload()
  await expect(page.getByRole('heading', { name: 'Your books' })).toBeVisible()
  await page.getByRole('button', { name: 'Open Komiks Testowy' }).click()
  await expect(page).toHaveURL(/#\/book\/[^/]+\//)
  await step(page, 'Layout')
  await page.getByRole('button', { name: /^Page 1/ }).click()
  const again = page.getByRole('button', { name: /^Speech bubble 1 on page 1, panel 1/ })
  await expect(again).toBeVisible()
  const after = await again.boundingBox()
  expect(Math.abs(after!.x - moved!.x)).toBeLessThan(3)
  expect(Math.abs(after!.y - moved!.y)).toBeLessThan(3)
  expect(bubbleOnDisk(id)).toEqual(stored)

  const pdf = await exportBook(page)
  expect(readPdf(pdf).pages).toBe(4) // cover, title page and two comic pages
  expect(bookIdOf(page)).toBe(id)
})

// The picture check, with the fake checker: it answers from a file in the server's data folder.
// Pictures are checked once the (fake) local AI engine is installed, which this test does through
// the API, as the Settings page would. The first check of page 1 fails (the one answer is an
// answer for the first try only; the last answer repeats), so that one version is made again.
const CHECK_FILE = join(DATA_DIR, 'check-answers.json')

test.afterEach(() => rmSync(CHECK_FILE, { force: true }))

test('a picture that fails its check is made again and ends "✓ Checked"', async ({ page }) => {
  await openApp(page)
  const engine = await page.request.get('/api/engine')
  expect(engine.ok()).toBe(true)
  if (!((await engine.json()) as { installed: boolean }).installed) {
    expect((await page.request.post('/api/engine/install')).ok()).toBe(true)
  }
  writeFileSync(
    CHECK_FILE,
    JSON.stringify({
      'ill-1-1': [
        { status: 'failed', problems: ['Ruby looks like a person'] },
        { status: 'passed', problems: [] },
      ],
    }),
  )

  await createBook(page, { title: 'Sprawdzanie', pages: 2, format: /^Square picture book/ })
  await writeStory(page)
  await planPages(page, 2)
  await approveFound(page)
  await step(page, 'Illustrations')
  const bookId = bookIdOf(page)

  // the pilot is the smallest batch: both pages (the cover is not in it)
  await page.getByRole('button', { name: 'Generate pilot' }).click()
  await confirmBatch(page)
  const cards = page.getByRole('article', { name: /^Page \d+$/ })
  await expect(cards.filter({ hasText: 'Choose one' })).toHaveCount(2)

  // the run's details tell the story: made, checked, made again
  await page.getByRole('button', { name: /^Activity/ }).click()
  const drawer = page.getByRole('complementary', { name: 'Activity' })
  await drawer.getByRole('button', { name: /^All \(/ }).click()
  await drawer.getByRole('list', { name: 'Runs' }).getByRole('button').first().click()
  const timeline = drawer.getByRole('list', { name: 'Timeline' })
  await expect(timeline).toContainText('Making 6 pictures')
  await expect(timeline).toContainText('Checking 6 pictures')
  await expect(timeline).toContainText('Remaking 1, try 2 of 3')
  await expect(timeline).toContainText('Finished')
  await drawer.getByRole('button', { name: 'Close activity' }).click()

  // nothing is marked wrong: the version that failed was made again and passed
  const made = (await (await page.request.get(`/api/books/${bookId}/candidates?target=illustration/ill-1-1`)).json()) as {
    candidates: { check?: { status: string; tries: number } }[]
  }
  expect(made.candidates).toHaveLength(3)
  expect(made.candidates.map((c) => c.check?.status)).toEqual(['passed', 'passed', 'passed'])
  expect(made.candidates.map((c) => c.check?.tries).sort()).toEqual([1, 1, 2])

  await chooseVersions(page)
  await expect(cards.filter({ hasText: '✓ Checked' })).toHaveCount(2)
  await expect(page.getByText(/⚠/)).toHaveCount(0)
})
