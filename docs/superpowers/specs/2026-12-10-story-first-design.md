# Story first, more text on a page: design and tasks

## What the author asked for

- More than two short sentences under a picture, and a choice of how much text a page has and how
  often a picture appears.
- The story first, split into pages. Then the characters and places that matter are taken from the
  story, as information only, so the author can read and change them. Pictures are the last step.
- The author may name the main characters before the story is written, or leave that empty.

Agreed way: short outline, each page written as real prose to the set length (a short page is asked
for more of its scene), then the app reads the finished story and lists who and what matters.
Not chosen: one long text cut into pages (pages end mid-scene); only raising the numbers in the old
prompts (the model already wrote half of what was asked).

## Decisions

**Settings on the book** (`BookSpec`): `page_text: short|medium|long` and `pictures_every: 1|2|3`. A book
without them reads as `short` and `1`, which is what it was. Preferences `default_page_text: medium`,
`default_pictures_every: 1` seed new books. Comics ignore both.

**Templates** (always available in a picture book, whatever its format lists: `book_templates(spec)`):
`half_image_text` (picture 52% of the height), `small_image_text` (40%), `text_only` (no picture).
`Panel.illustration_id` is None on a `text_only` page and only there.

**Length of a page.** short: the format's first template; medium: `half_image_text`; long: `small_image_text`;
60-90% of the room as today. A text-only page is asked for 1.5 times that, never over 90% of its room.
With `pictures_every` n, pages 1, 1+n, ... have a picture; a page without words always has one.
The template of a medium or long page is picked in code: the largest picture whose text box holds the words.

**Writing.** Picture-book text is prose: dialogue is inside `narration`, in paragraphs. Comics keep
`lines`. Parts: 4 pages (short), 2 (medium), 1 (long). A page under its low target is sent back alone
to be made longer, at most twice; the longest usable answer is kept. Length never fails the story.
The story may bring in people who are not declared.

**Finding who and what matters** (`story/cast.py`), after writing and the language pass, same job, and on
a button: 1) list characters and places/things with their beats; 2) write their cards a few at a time.
Kept in code: on two beats or more, or speaking in a comic; at most 6 characters and 5 places or things.
The author's own cards: only empty fields are filled, and nothing on a card with photos or pictures.
If it fails, the story is still saved and the Story step says so.

**Cards the app made** are remembered in the draft (`found_characters`, `found_places`). When the story is
written again, those the author did not touch (same card, no pictures) and nothing uses are dropped.

**Pages** edits: text-only to picture and back; the picture that was there comes back with its versions.
**Removing** a character or place can take it out of beats and pictures too, unless it speaks a line.

**Steps:** Book settings, Story, Pages, Characters, Places & things, Illustrations, Layout, Export.

## Must not change

Fingerprint pins; loading of old books; text and plans of old books until the author acts;
photos never leave the computer.

## Tasks

1. Models, settings, templates, geometry, renderer, validation, plan edits, stable ids.
2. Planner: lengths, prose, longer pages, pages without pictures.
3. Finding the cast: module, job, commit, clean-up, route.
4. Remove everywhere.
5. Interface: steps, settings, main characters, story, pages, layout, cards.
6. Fake writer, end-to-end tests, README, real run with the local model, review, merge, remove this file.
