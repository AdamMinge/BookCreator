/// <reference types="node" />
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

// vitest runs from the web folder
const css = readFileSync(resolve(process.cwd(), 'src/styles/theme.css'), 'utf8')

/** The colour tokens in the :root block, by name without the dashes. */
function tokens(): Record<string, string> {
  const root = /:root\s*\{([^}]*)\}/.exec(css)?.[1] ?? ''
  const found: Record<string, string> = {}
  for (const [, name, value] of root.matchAll(/--([\w-]+):\s*(#[0-9a-fA-F]{6})\s*;/g)) found[name] = value.toLowerCase()
  return found
}

const channel = (hex: string, at: number) => {
  const c = parseInt(hex.slice(at, at + 2), 16) / 255
  return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4
}
const luminance = (hex: string) => 0.2126 * channel(hex, 1) + 0.7152 * channel(hex, 3) + 0.0722 * channel(hex, 5)
export function ratio(a: string, b: string): number {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x)
  return (hi + 0.05) / (lo + 0.05)
}

const t = tokens()

describe('theme.css contrast (WCAG)', () => {
  it('reads the tokens it checks', () => {
    for (const name of ['bg', 'surface', 'ink', 'ink-2', 'ink-3', 'accent', 'done', 'attention', 'danger', 'input-border']) {
      expect(t[name], name).toBeDefined()
    }
  })

  it('uses the agreed colours for the tokens that failed before', () => {
    expect(t['ink-3']).toBe('#636b7e')
    expect(t.attention).toBe('#8a5200')
    expect(t.done).toBe('#1f6e4d')
  })

  it('has the spacing and page-width tokens', () => {
    for (const name of ['--space-1', '--space-2', '--space-3', '--space-4', '--space-5', '--space-6', '--page-narrow', '--page-wide']) {
      expect(css, name).toContain(`${name}:`)
    }
  })

  const grounds = ['bg', 'surface'] as const
  for (const text of ['ink', 'ink-2', 'ink-3', 'accent', 'done', 'attention', 'danger'] as const) {
    for (const ground of grounds) {
      it(`${text} text on ${ground} is at least 4.5:1`, () => {
        expect(ratio(t[text], t[ground])).toBeGreaterThanOrEqual(4.5)
      })
    }
  }

  const softs: [string, string][] = [
    ['accent', 'accent-soft'],
    ['done', 'done-soft'],
    ['attention', 'attention-soft'],
    ['danger', 'danger-soft'],
    ['ink-2', 'surface-2'],
    ['ink-3', 'surface-2'],
  ]
  for (const [text, ground] of softs) {
    it(`${text} text on ${ground} is at least 4.5:1`, () => {
      expect(ratio(t[text], t[ground])).toBeGreaterThanOrEqual(4.5)
    })
  }

  it('white text on the accent, done and attention fills is at least 4.5:1', () => {
    for (const fill of ['accent', 'done', 'attention'])
      expect(ratio('#ffffff', t[fill]), fill).toBeGreaterThanOrEqual(4.5)
  })

  it('the input border is at least 3:1 on the page, the cards and the quiet fill', () => {
    for (const ground of ['bg', 'surface', 'surface-2'])
      expect(ratio(t['input-border'], t[ground]), ground).toBeGreaterThanOrEqual(3)
  })

  it('a disabled button is grey with readable text, not faded', () => {
    expect(css).not.toMatch(/\.btn:disabled\s*\{[^}]*opacity/)
    expect(ratio(t['ink-3'], t['disabled-bg'])).toBeGreaterThanOrEqual(4.5)
  })

  /** The colour token used as the border of the rule `selector { ... }`. */
  const borderToken = (selector: string): string => {
    const block = new RegExp(`${selector.replace(/[.]/g, '\\.')}\\s*\\{([^}]*)\\}`).exec(css)?.[1] ?? ''
    const named = /border(?:-color)?:[^;]*var\(--([\w-]+)\)/.exec(block)?.[1]
    expect(named, `${selector} border`).toBeDefined()
    return named as string
  }

  it('the border of an enabled button is at least 3:1 on the page and on cards', () => {
    const token = borderToken('.btn')
    expect(token).toBe('input-border')
    for (const ground of ['bg', 'surface']) expect(ratio(t[token], t[ground]), ground).toBeGreaterThanOrEqual(3)
  })

  it('the primary and danger buttons keep a border of at least 3:1 too', () => {
    for (const selector of ['.btn.primary', '.btn.danger']) {
      const token = borderToken(selector)
      for (const ground of ['bg', 'surface']) expect(ratio(t[token], t[ground]), `${selector} on ${ground}`).toBeGreaterThanOrEqual(3)
    }
  })

  it('the picture check badges have readable text on their fills (at least 4.5:1)', () => {
    const pairs: Record<string, [string, string]> = {
      '.badge.check-passed': ['done', 'done-soft'],
      '.badge.check-failed': ['danger', 'danger-soft'],
      '.badge.check-unsure': ['ink-2', 'surface-2'],
    }
    for (const [selector, [text, ground]] of Object.entries(pairs)) {
      const block = new RegExp(`${selector.replace(/[.]/g, '\\.')}\\s*\\{([^}]*)\\}`).exec(css)?.[1] ?? ''
      expect(/(?<![-\w])color:\s*var\(--([\w-]+)\)/.exec(block)?.[1], `${selector} text`).toBe(text)
      expect(/background:\s*var\(--([\w-]+)\)/.exec(block)?.[1], `${selector} background`).toBe(ground)
      expect(ratio(t[text], t[ground]), selector).toBeGreaterThanOrEqual(4.5)
    }
  })
})
