import { rmSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { expect, test } from '@playwright/test'
import { approveFound, confirmBatch, createBook, openApp, planPages, step, writeStory } from './helpers.ts'
import { DATA_DIR } from './settings.ts'

// The activity drawer through the real backend with fake providers. The fake pictures are instant,
// so the server is told (through a file in its data folder) to take a moment over each one: a run
// that can be paused, resumed and cancelled while it goes.
const DELAY_FILE = join(DATA_DIR, 'image-delay')

test.afterEach(() => rmSync(DELAY_FILE, { force: true }))

test('a picture run in the activity drawer: pause, resume, cancel, and open an item', async ({ page }) => {
  await openApp(page)
  await createBook(page, { title: 'Aktywność', pages: 3, format: /^Square picture book/ })
  await writeStory(page)
  await planPages(page, 3)
  await approveFound(page)
  await step(page, 'Illustrations')

  // 1. a batch is started
  writeFileSync(DELAY_FILE, '1.2')
  await page.getByRole('button', { name: 'Generate pilot' }).click()
  await confirmBatch(page)
  const bar = page.getByRole('region', { name: 'Activity summary' })
  await expect(bar.getByRole('button', { name: 'Cancel' })).toBeVisible()

  // 2. the drawer is hidden until asked for, and shows the run under Running
  const drawer = page.getByRole('complementary', { name: 'Activity' })
  await expect(drawer).toBeHidden()
  await page.getByRole('button', { name: /^Activity/ }).click()
  await expect(drawer).toBeVisible()
  await expect(drawer.getByRole('button', { name: /^Running \(1\)/ })).toHaveAttribute('aria-pressed', 'true')
  const runs = drawer.getByRole('list', { name: 'Runs' })
  await expect(runs.getByRole('listitem')).toHaveCount(1)
  await expect(runs.getByRole('listitem')).toContainText('Running')

  // 3. pause, then resume: the history of the run shows both
  await runs.getByRole('button', { name: 'Pause' }).click()
  await expect(runs.getByRole('listitem')).toContainText('Paused')
  await runs.getByRole('button', { name: /Illustrations|Pilot/ }).first().click()
  const timeline = drawer.getByRole('list', { name: 'Timeline' })
  await expect(timeline).toContainText('Paused by you')
  await drawer.getByRole('button', { name: 'Resume' }).click()
  await expect(timeline).toContainText('Resumed')
  await expect(timeline.getByRole('listitem')).toHaveCount(3) // started, paused, resumed
  await expect(timeline.getByRole('listitem').first()).toContainText(/^\d\d:\d\d\s+Started \(\d+ pictures\)/)

  // 4. cancel: the bar says so for a moment, and the run is now Cancelled under Finished
  await drawer.getByRole('button', { name: 'Cancel' }).click()
  await expect(page.getByTestId('activity-notice')).toContainText('cancelled')
  await expect(page.getByTestId('activity-notice')).toHaveAttribute('aria-live', 'polite')
  // for that moment the bar does not name a run, so it offers no buttons that would act on one
  await expect(bar.getByRole('button', { name: /^(Pause|Cancel|Resume|Try again)$/ })).toHaveCount(0)
  await expect(timeline).toContainText('Cancelled by you')
  await expect(drawer.locator('.title .state')).toContainText('Cancelled')
  await drawer.getByRole('button', { name: /All runs/ }).click()
  // the run ended while its details were open: the list is now on Finished, with the focus on its row
  await expect(drawer.getByRole('button', { name: /^Finished \(/ })).toHaveAttribute('aria-pressed', 'true')
  const cancelled = runs.getByRole('listitem').filter({ hasText: 'Cancelled' })
  await expect(cancelled).toHaveCount(1)
  await expect(page.getByRole('button', { name: /^Activity/ })).not.toContainText(/\d/) // nothing left to do
  // the notice goes after a few seconds
  await expect(page.getByTestId('activity-notice')).toBeEmpty({ timeout: 10_000 })

  // 5. an item of the run opens its picture
  await cancelled.getByRole('button').first().click()
  const items = drawer.getByRole('list', { name: 'Items' })
  await expect(items.getByText('Made').first()).toBeVisible()
  const open = items.getByRole('listitem').filter({ hasText: 'Made' }).getByRole('link', { name: /^Open / }).first()
  await open.click()
  await expect(page).toHaveURL(/#\/book\/[^/]+\/illustrations\?focus=illustration%2F/)
  await expect(page.getByRole('dialog', { name: 'Review pictures' })).toBeVisible()

  // the drawer is remembered: it was open, so it is open after a reload
  await page.keyboard.press('Escape')
  await expect(page.getByRole('dialog', { name: 'Review pictures' })).toBeHidden()
  await page.reload()
  await expect(page.getByRole('complementary', { name: 'Activity' })).toBeVisible()
  // (the address still names the picture, so the review opens again: leave it)
  await expect(page.getByRole('dialog', { name: 'Review pictures' })).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(page.getByRole('dialog', { name: 'Review pictures' })).toBeHidden()
  // in a narrow window the drawer covers the step, which is then out of reach of Tab (inert)
  const mainInert = () => page.locator('main.main').evaluate((el) => (el as unknown as { inert: boolean }).inert)
  expect(await mainInert()).toBe(false)
  await page.setViewportSize({ width: 1100, height: 800 })
  await expect.poll(mainInert).toBe(true)
  await page.setViewportSize({ width: 1400, height: 900 })
  await expect.poll(mainInert).toBe(false)
  await page.getByRole('complementary', { name: 'Activity' }).getByRole('button', { name: 'Close activity' }).click()
  await expect(page.getByRole('complementary', { name: 'Activity' })).toBeHidden()
})
