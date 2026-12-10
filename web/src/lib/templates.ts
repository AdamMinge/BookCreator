import type { BookSpec } from './types'

/** What the author calls each page template. */
export const TEMPLATE_NAMES: Record<string, string> = {
  image_above_text: 'Image above text',
  image_beside_text: 'Image beside text',
  full_page_caption: 'Full page with caption',
  half_image_text: 'Half picture, half text',
  small_image_text: 'Small picture, more text',
  text_only: 'Text only',
  spread: 'Two-page spread',
  comic_1: '1 panel',
  comic_2: '2 panels',
  comic_3: '3 panels',
  comic_4: '4 panels',
}

/** The templates with more text, which every picture book has, whatever its format lists. */
const TEXT_TEMPLATES = ['half_image_text', 'small_image_text', 'text_only']

/** The templates a page of this book can have. */
export function templatesOf(spec: BookSpec): string[] {
  const own = spec.format.templates ?? []
  return spec.format.kind === 'comic' ? own : [...own, ...TEXT_TEMPLATES.filter((t) => !own.includes(t))]
}
