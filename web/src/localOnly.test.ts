import { describe, expect, it } from 'vitest'

// BookCreator is local only: stories and pictures are made on this computer. No screen, no
// test and no fixture names a paid provider, asks for an API key, or talks about money.
const SOURCES = import.meta.glob(['./**/*.{ts,svelte}', '../e2e/**/*.ts', '!./localOnly.test.ts'], {
  query: '?raw',
  import: 'default',
  eager: true,
}) as Record<string, string>

const FORBIDDEN: [string, RegExp][] = [
  ['a paid provider', /open\s*ai|anthropic|codex/i],
  ['an API key', /api[\s_-]*keys?\b/i],
  ['money', /\bcharged\b|\bpaid\b|\bcosts?\b/i],
]

describe('local only', () => {
  it('reads the sources', () => {
    expect(Object.keys(SOURCES).length).toBeGreaterThan(50)
  })

  for (const [what, pattern] of FORBIDDEN) {
    it(`no source mentions ${what}`, () => {
      const hits = Object.entries(SOURCES).flatMap(([path, text]) =>
        text.split('\n').flatMap((line, i) => (pattern.test(line) ? [`${path}:${i + 1}: ${line.trim()}`] : [])),
      )
      expect(hits).toEqual([])
    })
  }
})
