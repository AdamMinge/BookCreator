import { expect, test, type Page } from '@playwright/test'
import { createBook, openApp, step } from './helpers.ts'

// Settings and Book settings open and show their controls with no error: the app is local only,
// so neither has a provider to choose or a key to type (Book settings once broke unnoticed).

/** Fails the test on any script error or failed API call while the page is used. */
function watchErrors(page: Page): string[] {
  const errors: string[] = []
  page.on('pageerror', (error) => errors.push(`page error: ${error.message}`))
  page.on('response', (response) => {
    if (response.url().includes('/api/') && response.status() >= 400) errors.push(`${response.status()} ${response.url()}`)
  })
  return errors
}

async function noProviderOrKey(page: Page): Promise<void> {
  await expect(page.getByRole('alert')).toHaveCount(0)
  // (the test-mode banner names the fake providers this server runs on; the app itself has none)
  await expect(page.getByText(/provider/i).filter({ hasNotText: 'Test mode: fake providers' })).toHaveCount(0)
  await expect(page.getByText(/\bAPI\b|\bkeys?\b/)).toHaveCount(0)
}

test('Settings opens with every section and no error', async ({ page }) => {
  const errors = watchErrors(page)
  await openApp(page)
  await page.getByRole('link', { name: 'Settings', exact: true }).click()
  await expect(page.getByRole('heading', { level: 1, name: 'Settings' })).toBeVisible()
  for (const name of ['Stories', 'Pictures', 'Local AI engine', 'Defaults for new books', 'Storage']) {
    await expect(page.getByRole('heading', { level: 2, name })).toBeVisible()
  }
  await expect(page.getByRole('region', { name: 'Stories' })).toContainText('written on this computer')
  await expect(page.getByRole('combobox', { name: 'Local quality' })).toBeVisible()
  await noProviderOrKey(page)
  expect(errors).toEqual([])
})

test('Book settings opens, Advanced included, with no error', async ({ page }) => {
  const errors = watchErrors(page)
  await openApp(page)
  await createBook(page, { title: 'Ustawienia', pages: 2, format: /^Square picture book/ })
  await step(page, 'Book settings')
  await expect(page.getByLabel('Title', { exact: true })).toHaveValue('Ustawienia')
  await page.getByText('Advanced', { exact: true }).click()
  await expect(page.getByRole('heading', { level: 2, name: 'AI for this book' })).toBeVisible()
  await expect(page.getByRole('combobox', { name: 'Story model' })).toContainText('The one chosen in Settings')
  await expect(page.getByRole('combobox', { name: 'Local quality' })).toBeVisible()
  await noProviderOrKey(page)
  expect(errors).toEqual([])
})
