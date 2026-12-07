import { readable } from 'svelte/store'
import type { Step } from './types'

export const STEPS: { id: Step; label: string }[] = [
  { id: 'settings', label: 'Book settings' },
  { id: 'characters', label: 'Characters' },
  { id: 'places', label: 'Places & things' },
  { id: 'story', label: 'Story' },
  { id: 'pages', label: 'Pages' },
  { id: 'illustrations', label: 'Illustrations' },
  { id: 'layout', label: 'Layout' },
  { id: 'export', label: 'Export' },
]

export type Route =
  | { name: 'library' }
  | { name: 'settings'; section?: string }
  | { name: 'new' }
  | { name: 'presets' }
  | { name: 'book'; id: string; step: Step | null; focus?: string }

const STEP_IDS = new Set<string>(STEPS.map((s) => s.id))

/**
 * `#/book/<id>/<step>?focus=<target>`: a step may be asked to focus something ("illustration/ill-2",
 * "page/page-3"), which is how an issue in Export leads to what it is about.
 */
export function parseRoute(hash: string): Route {
  const [path, query = ''] = hash.replace(/^#\/?/, '').split('?', 2)
  const parts = path.split('/').filter(Boolean)
  if (parts[0] === 'settings' && parts.length === 1) {
    // `#/settings?section=local-ai`: Settings opens at that section (the Story step leads there)
    const section = new URLSearchParams(query).get('section')
    return section ? { name: 'settings', section } : { name: 'settings' }
  }
  if (parts[0] === 'new' && parts.length === 1) return { name: 'new' }
  if (parts[0] === 'presets' && parts.length === 1) return { name: 'presets' }
  if (parts[0] === 'book' && parts[1]) {
    const id = decodeURIComponent(parts[1])
    const step = STEP_IDS.has(parts[2]) ? (parts[2] as Step) : null
    const focus = step ? new URLSearchParams(query).get('focus') : null
    return focus ? { name: 'book', id, step, focus } : { name: 'book', id, step }
  }
  return { name: 'library' }
}

export function hrefFor(route: Route): string {
  switch (route.name) {
    case 'library':
      return '#/'
    case 'settings':
      return route.section ? `#/settings?section=${encodeURIComponent(route.section)}` : '#/settings'
    case 'new':
      return '#/new'
    case 'presets':
      return '#/presets'
    case 'book':
      return (
        `#/book/${encodeURIComponent(route.id)}${route.step ? `/${route.step}` : ''}` +
        (route.step && route.focus ? `?focus=${encodeURIComponent(route.focus)}` : '')
      )
  }
}

export function navigate(route: Route, replace = false): void {
  const href = hrefFor(route)
  if (replace) window.location.replace(href)
  else window.location.hash = href
}

export const route = readable<Route>(parseRoute(window.location.hash), (set) => {
  const update = () => set(parseRoute(window.location.hash))
  window.addEventListener('hashchange', update)
  update()
  return () => window.removeEventListener('hashchange', update)
})
