// The fixed choices the settings screens offer.

// The local picture engine's quality setting: longer takes more time for more detail. No times
// are promised (they depend on the GPU), only the trade.
export const LOCAL_QUALITIES = [
  { id: 'fast', label: 'Fast: quicker, less detail' },
  { id: 'balanced', label: 'Balanced' },
  { id: 'best', label: 'Best: slower, more detail' },
  { id: 'custom', label: 'Custom (advanced)' },
]

export const STORY_WRITERS = [
  { id: 'local', label: 'This computer (free, private)' },
  { id: 'openai', label: 'OpenAI (paid, online)' },
]

// Picture books only. The words on a page depend on its size, its type and the language.
export const PAGE_TEXTS = [
  { id: 'short', label: 'Short: a few sentences, large picture' },
  { id: 'medium', label: 'Medium: a paragraph or two' },
  { id: 'long', label: 'Long: a short scene, small picture' },
]

export const PICTURES_EVERY = [
  { id: '1', label: 'On every page' },
  { id: '2', label: 'On every second page' },
  { id: '3', label: 'On every third page' },
]

export const PAGE_TEXT_HINT = 'How much the story tells on each page.'
export const PICTURES_EVERY_HINT = 'Pages without a picture have more text.'

export const FONTS = [
  { id: 'serif', label: 'Serif' },
  { id: 'sans', label: 'Sans serif' },
  { id: 'comic', label: 'Comic lettering' },
]
