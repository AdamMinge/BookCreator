import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { defineConfig } from '@playwright/test'
import { DATA_DIR, PORT, TOKEN } from './e2e/settings.ts'

const WEB = import.meta.dirname

// The end-to-end suite drives the real backend with fake providers (`bookcreator.testing.serve`):
// no GPU, nothing downloaded. Run it with `npx --prefix web playwright test` (it is not part of
// `npm test`, which is vitest only).
export default defineConfig({
  testDir: join(WEB, 'e2e'),
  testMatch: '**/*.spec.ts',
  // Both flows share one server and one data folder, one after the other.
  workers: 1,
  fullyParallel: false,
  retries: 0,
  timeout: 240_000,
  expect: { timeout: 20_000 },
  reporter: [['list']],
  use: {
    baseURL: `http://127.0.0.1:${PORT}`,
    viewport: { width: 1400, height: 900 },
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
  },
  outputDir: join(tmpdir(), 'bookcreator-e2e-results'),
  webServer: {
    // from the repository root, so that `uv` finds the project
    command: `uv run python -m bookcreator.testing.serve --port ${PORT} --token ${TOKEN} --data-dir "${DATA_DIR}" --fresh`,
    cwd: join(WEB, '..'),
    url: `http://127.0.0.1:${PORT}/?token=${TOKEN}`,
    reuseExistingServer: false,
    timeout: 60_000,
    stdout: 'pipe',
    stderr: 'pipe',
  },
  projects: [{ name: 'chromium', use: { browserName: 'chromium' } }],
})
