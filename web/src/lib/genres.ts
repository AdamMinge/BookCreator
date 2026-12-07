// The genres a book may have, as `story.genres.GENRES` on the server lists them. A book may also
// hold the author's own words for a genre ("Other…").

export const GENRES = [
  { id: 'bedtime', label: 'Bedtime story' },
  { id: 'fairy-tale', label: 'Fairy tale' },
  { id: 'adventure', label: 'Adventure' },
  { id: 'fantasy', label: 'Fantasy' },
  { id: 'mystery', label: 'Mystery' },
  { id: 'comedy', label: 'Comedy' },
  { id: 'everyday', label: 'Friendship & everyday life' },
  { id: 'sci-fi', label: 'Science fiction' },
  { id: 'drama', label: 'Drama' },
  { id: 'horror', label: 'Horror / spooky' },
  { id: 'romance', label: 'Romance' },
  { id: 'myth', label: 'Myth & legend' },
]

/** True when `genre` is one of the listed genres' ids. */
export const isListedGenre = (genre: string): boolean => GENRES.some((g) => g.id === genre)
