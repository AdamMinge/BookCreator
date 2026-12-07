# Better story writing: richer stories, natural dialogue, tone by genre — design

Date: 2026-12-07. Requested by the author after the scene-stability work; built together with
sub-project 2 (local only), because the new prompts must work well on the local story model and
the story-model spike measures both. The author pre-approved decisions ("i approve your action so
no wait for me"); my calls are marked.

## Why (the author's words, summarised)

The generated stories and dialogue "weren't very good". Children's books should not be "that
naive and pure written": more complex stories, longer text. In comics, dialogue should be
bigger — a natural conversation, not one sentence per character. The climate depends on the type
of book: children's book, fantasy, drama, horror, …

## What the code does today (story/planner.py)

- One system role for every book: "a children's and comics story editor" / "a picture-book and
  comic author".
- Outline: "about one beat per page … a beginning, a middle with a problem or surprise, and a
  satisfying end" — the simplest arc, no stakes, arcs or subplots.
- Story: the whole book in one request; a picture book is told to "use `lines` sparingly"; a comic
  "keep narration to short caption lines"; no length target, no voice guidance.
- No genre field: only free-text `tone`, `themes`, `audience`, `age_range`.
- Comic panels get one bubble per line (`default_bubbles`), placed alternately.

## Goals

1. A **genre** per book that sets tone, pacing, vocabulary, dialogue density and what may happen
   (peril, loss, fear), within what the audience allows.
2. **Stories with structure**: stakes, a want and an obstacle, turns, setup and payoff, character
   change; for longer books a subplot. Children's books included — written with respect, not
   naively.
3. **Longer text that still fits**: each page or panel gets a word target derived from the space
   its template gives the text at the book's type size; the writer aims for it and the app checks it.
4. **Natural dialogue**: conversations with back-and-forth, interruptions, questions and answers,
   each character in their own voice (from personality); comics carry most of the story in
   dialogue, several lines per panel when the moment is a conversation.
5. Works on the local story model (8–9B, 4-bit): requests small enough to stay coherent.

## Non-goals

- A revision/critique pass (doubling time); may come later.
- Changing page templates or adding new ones (page text styling is sub-project 4).
- Character voice training or style transfer from sample texts.

## Anti-goals

- Text that overflows its box (the existing fit check would fail the page).
- Content beyond the audience: horror for a 5-year-old stays "spooky", never gory.
- Losing the existing safety of the planner: ids, cast, speakers-in-the-picture, retries.

## Design

### 1. Genre (model, UI)

- `StoryInputs.genre: str = ""` (free text, empty in old books — loads unchanged; not part of any
  picture fingerprint since story text is not).
- The New book and Book settings forms get a "Genre" `Select` with: Bedtime story, Fairy tale,
  Adventure, Fantasy, Mystery, Comedy, Friendship & everyday life, Science fiction, Drama,
  Horror / spooky, Romance, Myth & legend, and "Other…" (a text box). *My call.*
- A built-in guide per genre (`story/genres.py`): tone, pacing, typical structure, dialogue density
  (low / medium / high), what peril is allowed, vocabulary notes. Unknown or "Other" genres get a
  generic guide built from the text.
- An **audience guide** from `age_range`/`audience` (*my call* on the bands): 2–4, 5–7, 8–10,
  11–13, teen, adult — each with sentence length, vocabulary, how dark it may get, and how complex
  the plot may be. A children's band never means "naive": it means clear, vivid, with real
  feelings and stakes.

### 2. Outline with structure

- The outline asks for: the protagonist's want, the obstacle, the stakes, 3–5 turning points,
  setup→payoff pairs, how a character changes, and (for ≥ 16 content pages or a comic with ≥ 30
  beats) a subplot. These go into the outline JSON as `premise_line`, `arc` (list) and
  `setups` (list of {setup_beat, payoff_beat, what}) — optional fields, so old outlines load.
- Beats keep one-per-page/panel as today.

### 3. Length targets from the layout

- A function computes, per page template and per comic panel, the text capacity in words at the
  book's `body_pt` (from the template's text slot in `render/geometry.py`, line height and an
  average word width for the font; *my call*: average glyph width 0.5 em, average word 6
  characters incl. space). Target = 75% of capacity (min 15 words for a picture-book page with a
  text slot; 0 for a page without one).
- The story prompt gives each beat its target range (60–90% of capacity). After the answer, beats
  shorter than half their target or longer than capacity are sent back once with feedback
  ("beat b4 is 12 words; aim for 45–65"); a second miss is accepted (never block the author).
- For comics: per panel, a budget of bubbles (from panel size) and words per bubble (~25 words max
  per bubble); a conversation spreads over several bubbles.

### 4. Writing in chunks

- The story is written in chunks of about 4 beats (*my call*; 3 for comics with dense dialogue).
  Each request gets: the book block, genre and audience guides, characters (with personality and
  voice notes), the outline with arc and setups, a short summary of what was written so far, the
  full text of the previous chunk's last beat, and the beats to write. Chunks run one after the
  other; progress shows "Writing part 2 of 4".
- The final story is validated as today (ids, cast, speakers in the picture) per chunk, so a
  retry resends one chunk, not the book.

### 5. Dialogue

- Picture books: dialogue is encouraged where the moment is a conversation (drop "use `lines`
  sparingly"); narration carries description and inner life.
- Comics: narration is captions for time/place jumps and inner voice only; conversations use
  several lines per panel (typically 2–6, within the panel's bubble budget), turn-taking, short
  and long lines mixed, interruptions with "—", reactions. Each character's lines follow their
  personality (a "voice" line derived from personality and role in the characters block).
- `default_bubbles` places N bubbles per panel in reading order (top-left → bottom-right for ltr),
  alternating speakers' sides, shrinking with the count; the existing bubble overflow warning
  catches the rest.

### 6. Prompts on the local model

- English instructions, story text in the book's language, with a line asking for natural,
  idiomatic text in that language (not translated-sounding).
- JSON answers through Ollama's JSON format; the existing retry with feedback stays.
- The local-only spike (its Task 1) runs these prompts on each candidate model and judges the
  writing (Polish and English), the length hit rate and the valid-JSON rate.

## Left to the builder

- Exact guide texts per genre and audience band (reviewed in the task review).
- Exact bubble placement maths for N bubbles.

## Calls I made (for the author to check)

- The genre list above, with "Other…".
- Audience bands 2–4, 5–7, 8–10, 11–13, teen, adult.
- 75% of the text box as the target; one retry for length, then accept.
- Chunks of about 4 beats; no separate revision pass.
