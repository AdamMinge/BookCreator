/// <reference types="node" />
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

// vitest runs from the web folder. jsdom lays nothing out, so the stylesheets are read as text.
const read = (path: string) => readFileSync(resolve(process.cwd(), 'src', path), 'utf8')
const theme = read('styles/app.css')
const tokens = read('styles/tokens.css')
const rule = (css: string, selector: string) =>
  new RegExp(`${selector.replace(/[.]/g, '\\.')}\\s*\\{([^}]*)\\}`).exec(css)?.[1] ?? ''

describe('page widths', () => {
  it('has a wide column of 110rem and a narrow one of 56rem', () => {
    expect(tokens).toMatch(/--page-wide:\s*110rem\s*;/)
    expect(tokens).toMatch(/--page-narrow:\s*56rem\s*;/)
  })

  it('centres the one shared column, narrow by default and wide with .wide', () => {
    const column = rule(theme, '.step-column')
    expect(column).toMatch(/margin-inline:\s*auto/)
    expect(column).toMatch(/width:\s*100%/)
    expect(column).toMatch(/max-width:\s*var\(--page-narrow\)/)
    expect(rule(theme, '.step-column.wide')).toMatch(/max-width:\s*var\(--page-wide\)/)
  })

  it.each([
    'routes/steps/Story.svelte',
    'routes/steps/Pages.svelte',
    'routes/steps/Export.svelte',
    'routes/steps/BookSettings.svelte',
    'routes/steps/Characters.svelte',
    'routes/steps/Places.svelte',
    'routes/steps/Illustrations.svelte',
    'routes/steps/Layout.svelte',
    'routes/NewBook.svelte',
    'routes/Settings.svelte',
    'routes/PresetEditor.svelte',
    'routes/Library.svelte',
  ])('%s does not keep its own copy of a page width', (path) => {
    expect(read(path)).not.toMatch(/max-width:\s*var\(--page-/)
  })

  it.each(['routes/NewBook.svelte', 'routes/Settings.svelte', 'routes/PresetEditor.svelte'])(
    '%s sits in the narrow column',
    (path) => {
      expect(read(path)).toMatch(/<section class="[a-z ]*step-column[a-z ]*"/)
      expect(read(path)).not.toMatch(/<section class="[a-z ]*step-column wide/)
    },
  )

  it.each(['routes/Library.svelte', 'routes/NewBook.svelte', 'routes/PresetEditor.svelte', 'routes/Settings.svelte'])(
    '%s leaves the centring to .step-column',
    (path) => {
      expect(read(path)).not.toMatch(/margin-inline:\s*auto/)
    },
  )

  it('puts the library in the wide column', () => {
    expect(read('routes/Library.svelte')).toMatch(/<section class="library step-column wide"/)
  })
})
