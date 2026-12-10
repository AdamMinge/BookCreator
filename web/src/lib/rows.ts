/** How many rows a text box needs to show `text` whole, at about `width` characters a row, within
 *  `least` and `most`. */
export const rowsFor = (text: string, width: number, least = 3, most = 14): number =>
  Math.min(most, Math.max(least, text.split('\n').reduce((n, p) => n + Math.ceil((p.length + 1) / width), 0) + 1))
