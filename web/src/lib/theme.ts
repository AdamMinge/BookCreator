// Ported from FlowForge (web/src/lib/theme.ts). The colour theme: Graphite dark (the default), light, or automatic (follows the system). A UI preference, kept in
// localStorage; the stylesheet does the rest from `data-theme` on the root element (see styles/tokens.css).
import { get, type Writable, writable } from 'svelte/store'

export type ThemeChoice = 'auto' | 'light' | 'dark'

export const THEME_KEY = 'bookcreator.theme'
export const DEFAULT_THEME: ThemeChoice = 'dark'

const isChoice = (value: unknown): value is ThemeChoice => value === 'auto' || value === 'light' || value === 'dark'

/** The stored choice, or the default when there is none (or storage is not available). */
export function storedTheme(): ThemeChoice {
  try {
    const value = localStorage.getItem(THEME_KEY)
    return isChoice(value) ? value : DEFAULT_THEME
  } catch {
    return DEFAULT_THEME
  }
}

/** Shows the page in the theme. */
export function applyTheme(choice: ThemeChoice, root: HTMLElement = document.documentElement): void {
  root.dataset.theme = choice
}

function createTheme(): Writable<ThemeChoice> {
  const store = writable<ThemeChoice>(storedTheme())
  const set = (choice: ThemeChoice) => {
    try {
      localStorage.setItem(THEME_KEY, choice)
    } catch {
      // not stored: the choice still holds until the window closes
    }
    applyTheme(choice)
    store.set(choice)
  }
  return {
    subscribe: store.subscribe,
    set,
    update: (fn) => set(fn(get(store))),
  }
}

/** The chosen theme. Setting it stores the choice and applies it; main.ts applies the starting one before mounting. */
export const theme = createTheme()
