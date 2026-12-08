import { expect, test } from '@playwright/test'
import { openApp } from './helpers.ts'

// A list that is open while the page scrolls (a touchpad that is still gliding after the click)
// stays open and follows its button, instead of closing at once.
test('an open dropdown follows its button when the page scrolls', async ({ page }) => {
  await page.setViewportSize({ width: 1400, height: 760 })
  await openApp(page)
  await page.getByRole('link', { name: 'New book', exact: true }).click()
  const trigger = page.getByRole('combobox', { name: 'Language', exact: true })
  await trigger.scrollIntoViewIfNeeded()
  await trigger.click()
  const list = page.locator(`[id="${await trigger.getAttribute('aria-controls')}"]`)
  await expect(list).toBeVisible()
  const gap = async () => (await list.boundingBox())!.y - (await trigger.boundingBox())!.y

  const before = await trigger.boundingBox()
  const gapBefore = await gap()
  await page.mouse.move(700, 300)
  await page.mouse.wheel(0, 120) // outside the list: the page scrolls
  await expect.poll(async () => (await trigger.boundingBox())!.y).toBeLessThan(before!.y)
  await expect(list).toBeVisible()
  await expect(trigger).toHaveAttribute('aria-expanded', 'true')
  expect(Math.abs((await gap()) - gapBefore)).toBeLessThan(2) // it moved with the button
  await page.keyboard.press('Escape')
  await expect(list).toBeHidden()
})
