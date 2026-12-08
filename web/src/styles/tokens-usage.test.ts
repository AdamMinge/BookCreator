/// <reference types="node" />
// Components use the Graphite tokens only: every variable they read exists (in tokens.css or set by the component
// itself), they hold no raw colours, and no status colour is used as a fill behind text (a text colour of the dark
// theme, such as the light green of "done", is not a background for white text).
import { readdirSync, readFileSync } from 'node:fs'
import { join, relative, resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

const SRC = resolve(process.cwd(), 'src')

function svelteFiles(dir: string): string[] {
  return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const path = join(dir, entry.name)
    if (entry.isDirectory()) return svelteFiles(path)
    return entry.name.endsWith('.svelte') ? [path] : []
  })
}

const tokens = readFileSync(join(SRC, 'styles/tokens.css'), 'utf8')
const defined = new Set([...tokens.matchAll(/(--[\w-]+)\s*:/g)].map((m) => m[1]))
const files = svelteFiles(SRC).map((path) => ({ name: relative(SRC, path), text: readFileSync(path, 'utf8') }))
const styleOf = (text: string) => [...text.matchAll(/<style[^>]*>([\s\S]*?)<\/style>/g)].map((m) => m[1]).join('\n')

describe('components on the Graphite tokens', () => {
  it.each(files.map((f) => [f.name, f.text]))('%s reads only variables that exist', (_name, text) => {
    const local = new Set([
      ...[...text.matchAll(/(--[\w-]+)\s*:/g)].map((m) => m[1]),
      ...[...text.matchAll(/setProperty\(\s*'(--[\w-]+)'/g)].map((m) => m[1]),
      ...[...text.matchAll(/style:(--[\w-]+)/g)].map((m) => m[1]),
    ])
    // a variable read with a fallback is set at run time by another component (StepFooter sets --footer-h)
    const used = [...text.matchAll(/var\((--[\w-]+)\s*\)/g)].map((m) => m[1])
    const unknown = [...new Set(used)].filter((name) => !defined.has(name) && !local.has(name))
    expect(unknown).toEqual([])
  })

  it.each(files.map((f) => [f.name, f.text]))('%s keeps raw colours out of its styles', (_name, text) => {
    const style = styleOf(text).replace(/\/\*[\s\S]*?\*\//g, '')
    expect(style).not.toMatch(/#[0-9a-fA-F]{3,8}\b|rgba?\(|hsla?\(/)
  })

  it.each(files.map((f) => [f.name, f.text]))('%s uses no status text colour as a fill (dots excepted)', (_name, text) => {
    const fills = styleOf(text)
      .split('\n')
      .filter((line) => /background(-color)?:\s*var\(--(tone-[a-z]+-fg|accent|text|text-muted)\)/.test(line))
      .filter((line) => !line.includes('/* dot */'))
    expect(fills).toEqual([])
  })
})
