/** The URL of a picture in a book (`GET /api/books/{id}/files/...`); `width` asks for a thumbnail. */
export function fileUrl(bookId: string, path: string, width?: number): string {
  const rel = path.split('/').map(encodeURIComponent).join('/')
  return `/api/books/${encodeURIComponent(bookId)}/files/${rel}${width ? `?w=${width}` : ''}`
}
