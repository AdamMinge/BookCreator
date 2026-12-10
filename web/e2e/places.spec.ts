import { expect, test } from '@playwright/test'
import {
  addPlace,
  approveFound,
  approvePlace,
  changePlaceDescription,
  confirmBatch,
  createBook,
  illustrationCards,
  makePictures,
  openApp,
  openPlace,
  planPages,
  step,
  useInScenes,
  versionsByPicture,
  writeStory,
} from './helpers.ts'

// A place through the real backend with fake providers: a photo and a description, a look the
// author approves, two scenes that use it, and then going back to change it, which marks exactly
// those scenes out of date. Every choice is the author's click.

test('a place: a look from a photo, two scenes, going back and keeping the old look, then a new look', async ({ page }) => {
  await openApp(page)
  await createBook(page, { title: 'Ogród Babci', pages: 3, format: /^Square picture book/ })
  await writeStory(page)
  await planPages(page, 3)
  await approveFound(page)

  // the place, with a photo; its look is made, chosen and approved
  await addPlace(page, 'Garden', {
    description: 'A small garden with an apple tree and a red gate',
    photo: true,
  })
  await approvePlace(page, 'Garden')
  const sidebar = page.getByRole('navigation', { name: 'Book steps' })
  await expect(sidebar.getByRole('link', { name: /^Places & things/ })).toContainText('done')

  // used in two scenes, attached with Use in scenes (nothing is ticked for the author)
  await useInScenes(page, 'Garden', ['Page 1', 'Page 2'])
  await expect(card(page, 'Garden').getByRole('button', { name: /Use in scenes \(2 of 4\)/ })).toBeVisible()

  // the scenes are generated and the author chooses their pictures
  await makePictures(page, 4) // three pages and the cover

  // going back: a new description makes the look out of date, and the two scenes with it
  const garden = await changePlaceDescription(page, 'Garden', 'A small garden with a pear tree, a blue gate and a bench')
  await expect(garden.getByText('Out of date', { exact: true })).toHaveCount(1)
  await expect(sidebar.getByRole('link', { name: /^Places & things/ })).toContainText('1 stale')
  await step(page, 'Illustrations')
  const banner = page.getByRole('region', { name: 'Out of date pictures' })
  await expect(banner).toContainText("2 pictures were drawn with Garden's old look")
  await expect(illustrationCards(page).filter({ hasText: 'Out of date' })).toHaveCount(2)

  // Keep the old look: the look is back and the place is no longer out of date. The two scenes were
  // drawn from the old description, so they stay out of date (as a character's would): the banner
  // keeps them as they are, and then nothing is out of date.
  await (await openPlace(page, 'Garden')).getByRole('button', { name: 'Keep the old look' }).click()
  await expect(card(page, 'Garden').getByText('Approved', { exact: true }).first()).toBeVisible()
  await expect(sidebar.getByRole('link', { name: /^Places & things/ })).not.toContainText('stale')
  await step(page, 'Illustrations')
  const kept = page.getByRole('region', { name: 'Out of date pictures' })
  await expect(illustrationCards(page).filter({ hasText: 'Out of date' })).toHaveCount(2)
  await kept.getByRole('button', { name: 'Keep all as they are' }).click()
  await expect(kept).toBeHidden()
  await expect(illustrationCards(page).filter({ hasText: 'Out of date' })).toHaveCount(0)
  await expect(illustrationCards(page).filter({ hasText: 'Accepted as is' })).toHaveCount(2)

  // change it again, make new looks and approve one: the two scenes are out of date for good
  await changePlaceDescription(page, 'Garden', 'A big garden with a pond and a wooden shed')
  await approvePlace(page, 'Garden', 4) // the first of the new looks (the old three come first)
  await step(page, 'Illustrations')
  const again = page.getByRole('region', { name: 'Out of date pictures' })
  await expect(again).toContainText("2 pictures were drawn with Garden's old look")
  const stale = illustrationCards(page).filter({ hasText: 'Out of date' })
  await expect(stale).toHaveCount(2)

  // the banner redraws exactly those two
  const before = await versionsByPicture(page)
  await again.getByRole('button', { name: 'Redraw 2 pictures…' }).click()
  await confirmBatch(page)
  await expect
    .poll(async () => {
      const now = await versionsByPicture(page)
      return Object.keys(now).filter((id) => now[id] > before[id]).length
    })
    .toBe(2)
})

const card = (page: import('@playwright/test').Page, name: string) => page.getByRole('article', { name, exact: true })
