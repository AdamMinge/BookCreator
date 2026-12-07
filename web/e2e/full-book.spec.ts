import { expect, test } from '@playwright/test'
import {
  addCharacter,
  approveCharacter,
  bookIdOf,
  bubbleOnDisk,
  createBook,
  exportBook,
  goBackAndChangeACharacter,
  makeAnimalLookAndBody,
  makePictures,
  openApp,
  planPages,
  readPdf,
  step,
  writeStory,
} from './helpers.ts'

// A whole book through the real backend with fake providers: every choice is the author's click,
// including going back to change a character. The files on disk are the evidence at the end.

test.describe.configure({ mode: 'serial' })

test('a picture book: two characters, a pilot, going back, a PDF of 6 pages', async ({ page }) => {
  await openApp(page)
  await createBook(page, { title: 'Księżycowy Królik', pages: 4, format: /^Square picture book/ })

  await addCharacter(page, 'Max', 'A small boy with a green jumper and messy hair')
  await addCharacter(page, 'Zo', 'A girl with long braids and a yellow raincoat')
  await addCharacter(page, 'Pip', 'A small brown rabbit with floppy ears')
  await makeAnimalLookAndBody(page, 'Pip') // Drawn as and Body, and they survive a reload
  await approveCharacter(page, 'Max')
  await approveCharacter(page, 'Zo')
  await approveCharacter(page, 'Pip')

  await writeStory(page)
  await planPages(page, 4)
  await makePictures(page, 5) // four pages and the cover

  await goBackAndChangeACharacter(page, 'Max')

  // the layout: a text in Polish on page 2, which must reach the PDF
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

  await addCharacter(page, 'Max', 'A small boy with a green jumper and messy hair')
  await addCharacter(page, 'Zo', 'A girl with long braids and a yellow raincoat')
  await approveCharacter(page, 'Max')
  await approveCharacter(page, 'Zo')

  await writeStory(page)
  await planPages(page, 2)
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
