// Ported from FlowForge (web/src/components/icons/icons.ts), with BookCreator's glyphs added. The icon set: line glyphs on a 24 × 24 grid, drawn with the current text colour (see Icon.svelte). Each icon is a
// list of paths; a path marked `fill` is filled instead of stroked (dots).

export type IconPath = { d: string; fill?: boolean }

export type IconName =
  | 'check'
  | 'dot'
  | 'clock'
  | 'pause'
  | 'play'
  | 'x'
  | 'alert'
  | 'branch'
  | 'file'
  | 'diff'
  | 'terminal'
  | 'build'
  | 'test'
  | 'review'
  | 'deliver'
  | 'story'
  | 'spec'
  | 'plan'
  | 'chevron-right'
  | 'chevron-down'
  | 'chevron-left'
  | 'search'
  | 'external'
  | 'copy'
  | 'sun'
  | 'moon'
  | 'more'
  | 'refresh'
  | 'settings'
  | 'contrast'
  | 'plus'
  | 'lock'
  | 'library'
  | 'palette'
  | 'image'
  | 'users'
  | 'map-pin'
  | 'pen'
  | 'pages'
  | 'layout'
  | 'export'
  | 'activity'
  | 'folder'
  | 'book'
  | 'trash'

/** A circle as a path, so that every glyph is made of paths only. */
const circle = (cx: number, cy: number, r: number): string =>
  `M${cx - r} ${cy}a${r} ${r} 0 1 0 ${2 * r} 0a${r} ${r} 0 1 0 ${-2 * r} 0z`

const FILE_OUTLINE = 'M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z'
const FILE_FOLD = 'M14 3v5h5'

export const ICONS: Record<IconName, readonly IconPath[]> = {
  check: [{ d: 'M20 6 9 17l-5-5' }],
  dot: [{ d: circle(12, 12, 4), fill: true }],
  clock: [{ d: circle(12, 12, 9) }, { d: 'M12 7v5l3 2' }],
  pause: [{ d: 'M9 5v14' }, { d: 'M15 5v14' }],
  play: [{ d: 'M7 4.5v15l12-7.5z' }],
  x: [{ d: 'M6 6l12 12' }, { d: 'M18 6 6 18' }],
  alert: [{ d: 'M10.3 4.2 2.6 17.5A2 2 0 0 0 4.3 20.5h15.4a2 2 0 0 0 1.7-3L13.7 4.2a2 2 0 0 0-3.4 0z' }, { d: 'M12 9.5v4' }, { d: 'M12 17h.01' }],
  branch: [{ d: 'M6 3v12' }, { d: circle(6, 18, 3) }, { d: circle(18, 6, 3) }, { d: 'M18 9a9 9 0 0 1-9 9' }],
  file: [{ d: FILE_OUTLINE }, { d: FILE_FOLD }],
  diff: [{ d: 'M12 4v8' }, { d: 'M8 8h8' }, { d: 'M8 17h8' }, { d: 'M4 21h16' }],
  terminal: [{ d: 'M4 17l6-5-6-5' }, { d: 'M12 19h8' }],
  build: [{ d: 'M21 7.5 12 3 3 7.5v9L12 21l9-4.5z' }, { d: 'M3 7.5l9 4.5 9-4.5' }, { d: 'M12 12v9' }],
  test: [
    { d: 'M9 3h6' },
    { d: 'M10 3v6.5L4.6 18.4A1.7 1.7 0 0 0 6 21h12a1.7 1.7 0 0 0 1.4-2.6L14 9.5V3' },
    { d: 'M7.5 15h9' },
  ],
  review: [{ d: 'M21 15a2 2 0 0 1-2 2H8l-5 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z' }, { d: 'M8 9h8' }, { d: 'M8 13h5' }],
  deliver: [{ d: 'M22 2 11 13' }, { d: 'M22 2l-7 20-4-9-9-4z' }],
  story: [{ d: 'M7 3h10a2 2 0 0 1 2 2v16l-7-4-7 4V5a2 2 0 0 1 2-2z' }],
  spec: [{ d: FILE_OUTLINE }, { d: FILE_FOLD }, { d: 'M9 13h6' }, { d: 'M9 17h6' }],
  plan: [
    { d: 'M3.5 6l1.5 1.5L8 4.5' },
    { d: 'M3.5 12l1.5 1.5L8 10.5' },
    { d: 'M3.5 18l1.5 1.5L8 16.5' },
    { d: 'M12 6h9' },
    { d: 'M12 12h9' },
    { d: 'M12 18h9' },
  ],
  'chevron-right': [{ d: 'M9 6l6 6-6 6' }],
  'chevron-down': [{ d: 'M6 9l6 6 6-6' }],
  'chevron-left': [{ d: 'M15 6l-6 6 6 6' }],
  search: [{ d: circle(11, 11, 7) }, { d: 'M20 20l-4-4' }],
  external: [{ d: 'M14 4h6v6' }, { d: 'M20 4 10 14' }, { d: 'M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5' }],
  copy: [
    { d: 'M10 9h9a1 1 0 0 1 1 1v10a1 1 0 0 1-1 1h-9a1 1 0 0 1-1-1V10a1 1 0 0 1 1-1z' },
    { d: 'M6 15H5a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1h9a1 1 0 0 1 1 1v1' },
  ],
  sun: [
    { d: circle(12, 12, 4) },
    { d: 'M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4' },
  ],
  moon: [{ d: 'M20 14.5A8 8 0 1 1 9.5 4a6.5 6.5 0 0 0 10.5 10.5z' }],
  more: [{ d: circle(5, 12, 1.6), fill: true }, { d: circle(12, 12, 1.6), fill: true }, { d: circle(19, 12, 1.6), fill: true }],
  refresh: [{ d: 'M20 11a8 8 0 0 0-14.6-4.5' }, { d: 'M4 3v4h4' }, { d: 'M4 13a8 8 0 0 0 14.6 4.5' }, { d: 'M20 21v-4h-4' }],
  settings: [
    { d: 'M4 7h9' },
    { d: 'M17 7h3' },
    { d: circle(15, 7, 2) },
    { d: 'M4 17h3' },
    { d: 'M11 17h9' },
    { d: circle(9, 17, 2) },
  ],
  contrast: [{ d: circle(12, 12, 9) }, { d: 'M12 3a9 9 0 0 1 0 18z', fill: true }],
  plus: [{ d: 'M12 5v14' }, { d: 'M5 12h14' }],
  lock: [{ d: 'M6 11h12a1 1 0 0 1 1 1v8a1 1 0 0 1-1 1H6a1 1 0 0 1-1-1v-8a1 1 0 0 1 1-1z' }, { d: 'M8 11V8a4 4 0 0 1 8 0v3' }],
  library: [{ d: 'M4 4h3v16H4z' }, { d: 'M9 4h3v16H9z' }, { d: 'M14.2 5.1l2.9-.8 3.7 14.6-2.9.8z' }],
  palette: [
    { d: 'M12 3a9 9 0 1 0 0 18c1.1 0 1.7-.9 1.4-1.8-.4-1 .3-2.2 1.4-2.2H17a4 4 0 0 0 4-4c0-5.5-4-10-9-10z' },
    { d: circle(7.5, 11, 1.3), fill: true },
    { d: circle(10.5, 7, 1.3), fill: true },
    { d: circle(15, 7.5, 1.3), fill: true },
  ],
  image: [
    { d: 'M5 4h14a1 1 0 0 1 1 1v14a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V5a1 1 0 0 1 1-1z' },
    { d: circle(9, 9, 1.8) },
    { d: 'M20 15l-5-5L5 20' },
  ],
  users: [
    { d: circle(9, 8, 3.5) },
    { d: 'M2.5 20a6.5 6.5 0 0 1 13 0' },
    { d: 'M16 4.6a3.5 3.5 0 0 1 0 6.8' },
    { d: 'M18 14.2a6.5 6.5 0 0 1 3.5 5.8' },
  ],
  'map-pin': [{ d: 'M12 21s-7-6.1-7-11.5a7 7 0 0 1 14 0C19 14.9 12 21 12 21z' }, { d: circle(12, 9.5, 2.5) }],
  pen: [{ d: 'M16.5 3.5a2.1 2.1 0 0 1 3 3L8 18l-4 1 1-4z' }, { d: 'M14.5 5.5l3 3' }],
  pages: [
    { d: 'M8 3h9a2 2 0 0 1 2 2v12' },
    { d: 'M6 7h9a1 1 0 0 1 1 1v12a1 1 0 0 1-1 1H6a1 1 0 0 1-1-1V8a1 1 0 0 1 1-1z' },
  ],
  layout: [
    { d: 'M5 4h14a1 1 0 0 1 1 1v14a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V5a1 1 0 0 1 1-1z' },
    { d: 'M4 10h16' },
    { d: 'M10 10v10' },
  ],
  export: [{ d: 'M12 3v12' }, { d: 'M7 10l5 5 5-5' }, { d: 'M4 17v2a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-2' }],
  activity: [{ d: 'M3 12h4l3-8 4 16 3-8h4' }],
  folder: [{ d: 'M3 6a1 1 0 0 1 1-1h5l2 2h9a1 1 0 0 1 1 1v10a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1z' }],
  book: [{ d: 'M4 5a2 2 0 0 1 2-2h13v15H6a2 2 0 0 0-2 2z' }, { d: 'M4 20a2 2 0 0 0 2 2h13v-4' }, { d: 'M8 7h7' }],
  trash: [{ d: 'M4 7h16' }, { d: 'M9 7V4h6v3' }, { d: 'M6 7l1 13h10l1-13' }],
}

export const ICON_NAMES = Object.keys(ICONS) as IconName[]
