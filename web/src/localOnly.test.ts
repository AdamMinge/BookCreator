import { describe, expect, it } from 'vitest'

// Pictures are always made on this computer, and stories are too unless the author chooses OpenAI
// to write them. Only the files of that choice name a paid provider, ask for an API key or talk
// about money; no other screen, test or fixture does.
const STORY_WRITER = [
  './components/OpenAIKeyField',
  './components/StoryModelMissing',
  './lib/bookForm',
  './lib/choices',
  './lib/prefsForm',
  './lib/types',
  './routes/Settings',
  './routes/steps/BookSettings',
  './routes/steps/Story.test',
  './test-fixtures',
]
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

const elsewhere = (path: string) => !STORY_WRITER.some((file) => path.startsWith(`${file}.`))

describe('local unless OpenAI is chosen for stories', () => {
  it('reads the sources', () => {
    expect(Object.keys(SOURCES).length).toBeGreaterThan(50)
  })

  for (const [what, pattern] of FORBIDDEN) {
    it(`no other source mentions ${what}`, () => {
      const hits = Object.entries(SOURCES).filter(([path]) => elsewhere(path)).flatMap(([path, text]) =>
        text.split('\n').flatMap((line, i) => (pattern.test(line) ? [`${path}:${i + 1}: ${line.trim()}`] : [])),
      )
      expect(hits).toEqual([])
    })
  }
})
