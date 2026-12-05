import { readable } from 'svelte/store'
import type { Step } from './types'

export const STEPS: { id: Step; label: string }[] = [
  { id: 'settings', label: 'Book settings' },
  { id: 'characters', label: 'Characters' },
  { id: 'story', label: 'Story' },
  { id: 'pages', label: 'Pages' },
  { id: 'illustrations', label: 'Illustrations' },
  { id: 'layout', label: 'Layout' },
  { id: 'export', label: 'Export' },
]

export type Route =
  | { name: 'library' }
  | { name: 'settings' }
  | { name: 'new' }
  | { name: 'book'; id: string; step: Step | null }

const STEP_IDS = new Set<string>(STEPS.map((s) => s.id))

export function parseRoute(hash: string): Route {
  const parts = hash.replace(/^#\/?/, '').split('/').filter(Boolean)
  if (parts[0] === 'settings' && parts.length === 1) return { name: 'settings' }
  if (parts[0] === 'new' && parts.length === 1) return { name: 'new' }
  if (parts[0] === 'book' && parts[1]) {
    const id = decodeURIComponent(parts[1])
    return { name: 'book', id, step: STEP_IDS.has(parts[2]) ? (parts[2] as Step) : null }
  }
  return { name: 'library' }
}

export function hrefFor(route: Route): string {
  switch (route.name) {
    case 'library':
      return '#/'
    case 'settings':
      return '#/settings'
    case 'new':
      return '#/new'
    case 'book':
      return `#/book/${encodeURIComponent(route.id)}${route.step ? `/${route.step}` : ''}`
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
