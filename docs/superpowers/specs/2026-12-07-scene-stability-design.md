# Scene stability: the right cast, the right species, a checked picture — design

Date: 2026-12-07. Sub-project 1 of 5 from the author's list (then: local-only providers with a
local story model, a selectable local picture model, page text and fonts; the Triton warning is
fixed along the way).

## Why

The author's pictures are not stable from page to page:

- animals are drawn almost like people ("Ruby", a golden retriever, comes out as a dog-girl);
- a human turns into a dog or a dog into a human;
- extra characters appear that the scene does not have;
- the place, time and weather jump between pictures, so the story stops making sense;
- dialogue is given to a character who is not in the picture.

What they want: every picture shows exactly the characters the story puts there, each as what
it is, in a setting that follows from the page before, and nobody speaks who is not there.

## What we found (book "Wika i Ruby", read only)

- Ruby's description is "Dog Girl - Golden Retriever (it is dog not a human)". "Dog Girl" asks
  for a hybrid; "not a human" is a negation, which image models follow badly.
- Picture descriptions name characters only by id ("wika and ruby sit and slide down together on
  their bottoms, laughing expressions"). The picture prompt never says that ruby is a dog
  (`kind` is only "animal"), and the poses are human ones.
- Nothing in the picture prompt says "these characters and nobody else".
- Each picture is described on its own; nothing carries place, time of day, weather or light over.
- Wika's description is Polish and goes into the picture prompt as is; the picture model reads
  English far better.
- The local engine (FLUX.2 klein 4B) is guidance-distilled (guidance 1.0): the style's `avoid`
  text has no effect on it. Everything must be said as what we want, not what we do not.
- `validate.py` only checks that a speaker is a known character, not that they are in the
  panel's picture.

## Goals

1. Each character has a short English "drawn as" description that every picture prompt uses.
2. An animal is drawn as a real animal (four legs, animal head and body, no clothes) unless the
   author chose "storybook animal" for it.
3. Every scene and cover prompt says exactly who is in the picture, each with what it is, and
   that there are no other people.
4. The page planner writes descriptions that name each character with what it is, give poses
   that suit each body, and carry place, time of day, weather and light from picture to picture.
5. A character speaks only in a panel whose picture shows them.
6. Every new scene or cover version is checked automatically by a local vision model; a version
   that fails is remade, up to 2 more times; if all tries fail, the closest one is kept and
   marked with what is wrong.

## Non-goals

- Checking character designs and views (the author looks at and approves those one by one).
- Checking style, likeness of faces, or text in the picture.
- Removing paid providers (sub-project 2), a new picture model (sub-project 3).
- Re-making or re-checking existing pictures by itself. Existing pictures stay as they are and
  stay up to date; the author can remake them (and then they are checked).

## Anti-goals (a failure even if it works)

- Existing books read as out of date after the update.
- A check that fails good pictures often, so batches take three times as long for nothing.
- The checker and the picture model fighting over the 8 GB of the graphics card (out-of-memory
  failures in the middle of a batch).
- Anything sent off the computer for the check.

## Constraints

- Hardware: RTX 4060 Laptop, 8 GB. The picture model peaks near 7.6 GB with 6 references, so the
  checker and the picture model never hold the card at the same time.
- `tests/test_fingerprint_pins.py` unchanged; `PROMPT_VERSION` not bumped. New character fields
  enter a fingerprint only when they differ from their default, so old books keep their
  fingerprints byte for byte. Prompt wording improvements do not make pictures stale.
- Models and the engine are downloaded at a pinned version; nothing is downloaded without the
  author pressing a button.
- Tests use fake providers and a fake checker only; no model runs in the test suite.
- API keys never in files, logs or arguments.
- Pydantic models stay `extra="forbid"`; old `book.yaml` files load unchanged.

## Approaches considered

- **A. Better descriptions and prompts only.** No extra time per picture, but nothing catches
  the pictures that still go wrong.
- **B. A, plus an automatic check by a local vision model, remaking failures.** More reliable;
  a failing picture can take up to three times as long. **Chosen by the author**, because
  the characters in a picture must match the story.
- Failure handling: remake automatically up to 2 more times (**chosen**), or only mark failures
  and let the author decide.
- (Not offered: negative prompts — they do nothing on the guidance-distilled local engine.)

## Design

### 1. Characters: "drawn as" and the animal body

- `Character` gains `looks: str = ""` — one or two English sentences a picture model can draw
  from: what it is (species and breed for an animal), build, colours, hair or fur, distinctive
  features. Example: "A young golden retriever dog with a soft wavy golden coat, floppy ears,
  dark brown eyes and a red collar."
- `Character` gains `animal_body: Literal["real", "storybook"] = "real"`, used only when
  `kind == "animal"`. "real": a real animal on four legs, with an animal's head, body and paws,
  no clothes. "storybook": an animal that may stand upright and wear the outfit.
- The Characters step shows "Drawn as" (a text box) with a button "Write from description" that
  asks the book's text provider to write it from the name, kind, description and outfit, in
  English. Shown for every character. Animals also show "Body: Real animal / Storybook animal"
  (the in-page `Select`).
- If `looks` is empty when a picture is made, prompts fall back to the description, as today.
  The app does not write `looks` without the author asking (a text request is still a request
  while paid providers exist).
- Fingerprints: `looks` (when not empty) and `animal_body` (when the kind is animal and the value
  is not "real") enter the character's reference inputs and the illustration inputs. Defaults
  add nothing, so existing books keep their fingerprints.

### 2. Picture prompts (scenes and covers; `images/prompts.py`)

- Each character is introduced by name and what it is: "Ruby — a golden retriever dog: <looks>"
  instead of "ruby (Ruby, animal): <description>".
- The description's ids are shown to the picture model as names: the planner writes names (see 3);
  for older plans, whole-word ids of cast members are replaced by their names in the prompt.
- A cast line, said positively: "Exactly 2 characters in this picture: Wika (a woman) and Ruby
  (a dog). Wika is the only person in it." For a cast with no humans: "There are no people in
  this picture." For an empty cast: "There are no characters and no people in this picture."
- A real animal gets: "Ruby is a real dog: on four legs, with a dog's head, body and paws, and
  no clothes." A storybook animal keeps the outfit line.
- Reference labels use the name and what it is ("Reference image 1: Ruby, the dog — face").
- The design/view prompt for one character uses `looks` and the body line too.
- Places and things lines stay as they are.

### 3. The page planner and story (`story/planner.py`, `core/validate.py`)

- Story beats: the prompt says a line's speaker must be in the beat's cast; a voice from outside
  the scene (a phone, a shout from another room) is written as narration. Beats that break it are
  sent back (the existing feedback loop).
- Page plan: the picture `description` names characters by name with what they are on first
  mention ("Ruby the dog"), gives each visible character a pose that suits its body (a real
  animal moves like that animal), and states place, time of day, weather and light, kept the
  same as the previous picture unless the story moves on.
- A panel's picture cast always includes every speaker of the panel's lines: the planner adds a
  missing speaker (with their default outfit) instead of rejecting the plan.
- A new check `speaker_problems` finds "a speaker who is not in the panel's picture". It is kept
  out of `validate_plan`, so existing plans that break it are not refused, and edits and approval
  are not blocked; the Pages/Layout step shows the problem on that panel.
- Pages step: a line's speaker list offers the characters in that panel's picture, with the hint
  "To give a line to someone else, add them to the picture first."

### 4. The picture check

**Model and runtime.** A local vision-language model (first candidate Qwen3-VL-4B-Instruct,
Apache-2.0, about 3.5 GB in 4-bit) run by **the local AI engine**: Ollama, downloaded and run by
the app itself (see "The local AI engine" below). Task 1 of the plan is a measured spike that
confirms the model (see Evaluation). The check only runs when the engine and the checker model
are installed and the setting "Check pictures" is on (default on once installed).

*Amendment (2026-12-07, after approval, author pre-approved decisions):* the first draft ran the
checker through transformers in the GPU worker. It now runs in Ollama, because sub-project 2
needs a local story model anyway, and one engine for both gives 4-bit GGUF models (better than
NF4 at the same size), JSON-schema answers (`format`), image input, model download with
progress (`/api/pull`) and unloading on request (`keep_alive: 0`) without our own model code.

**What it is asked.** For one picture: list every person and animal visible, each with
`{type: "person" | "animal" | "other", species, on_four_legs, wears_clothes, human_face}`, as JSON.
The app compares the answer with the picture's cast by fixed rules (no judgment in the model):

- people: the count equals the number of human characters in the cast (storybook animals are not
  counted as people);
- each animal character: an animal of its species is present; for a real animal, that animal is
  on four legs, wears no clothes and has no human face;
- a second animal of the same species as an animal character: fail (a duplicate);
- other animals (a robin, deer in the background): allowed;
- "other" characters (a robot, a dragon): counted only, not judged;
- an unreadable answer: the check is "not sure", which counts as passed with a note (it never
  blocks a batch).

Each failure is a plain sentence: "Ruby looks like a person", "1 extra person", "Wika is missing".

**When it runs.** The card cannot hold both models, so checking is a phase of the batch:

1. The picture model makes all the batch's versions (as today).
2. The queue releases the picture model and loads the checker; it checks every new version.
3. If any failed, the checker is released, the picture model remakes the failed ones (new seed),
   and step 2 runs on those. At most 2 remakes per version (3 tries in all).
4. A version that failed all tries keeps the try with the fewest problems, marked with them.
   Replaced tries are deleted (they cost nothing to make again).

A single remade picture goes through the same steps. Pausing and cancelling work between
items as today; a cancelled batch leaves unchecked versions marked "Not checked".

**Where results live.** `Candidate.metadata["check"] = {"status": "passed" | "failed" |
"unsure" | "not_checked", "problems": [str], "tries": int}`. Metadata does not enter
fingerprints.

**What the author sees.**
- Each version shows "✓ Checked", "⚠ <problems>", or nothing (not checked).
- The Activity run shows the phases ("Making 12 pictures", "Checking 12 pictures", "Remaking 3,
  try 2 of 3"), with items for checks and remakes.
- Remakes count toward the run's request limit like any picture.
- "Check pictures" can be turned off in Settings (an app setting, not per book: it is about
  this computer); then batches behave as today.

### 4b. The local AI engine (shared with sub-project 2)

- The app downloads a pinned Ollama release for Linux x86-64 (`ollama-linux-amd64.tar.zst`
  from the GitHub release, version and SHA-256 pinned in code) into its cache folder, unpacks it
  there (no sudo, no system service), and starts `ollama serve` as a child process bound to
  127.0.0.1 on a free port, with `OLLAMA_MODELS` in the app's cache. It stops with the app.
- If an Ollama is already running on this computer (127.0.0.1:11434), the app may use that
  instead; Settings shows which one is used.
- Models are pulled through `/api/pull` with progress, only when the author presses a button.
  Each model the app uses has a fixed tag in code (no free text).
- GPU hand-off: before the picture worker loads, the app asks the engine to unload every loaded
  model (`keep_alive: 0`); before an engine request, an idle picture worker is released. During
  a batch's check phase the picture worker is released first (see "When it runs").
- Settings, "Local AI engine": state (not installed / installing / running / stopped, with the
  error in words), Install button with the download size, and per model: name, size, Install /
  Remove.

### 5. Silence the Triton warning

The GPU worker's environment (the picture engine) sets `TRITON_DEFAULT_FP_FUSION=1` (today's behaviour, kept on
purpose) unless already set.

## Evaluation (plan's Task 1, before building the check)

- A spike script loads the candidate checker in 4-bit and runs it on a copy of the scene
  pictures of "Wika i Ruby" (copied to a scratch folder; the book is never written to).
- The pictures are labelled by hand (who is there, is Ruby a dog) before the run.
- Pass: it finds every human-Ruby and extra person in the set, and fails no more than 1 in 10 good
  pictures; it takes at most about 15 s per picture including loading spread over a batch; it
  fits next to nothing else on the 8 GB card.
- If it misses, try the 8B in 4-bit if it fits, or a different prompt; the result and the choice
  go in the plan's ledger.

## Left to the builder

- The exact checker prompt and JSON parsing; the way species names are matched ("golden
  retriever dog" vs "dog"): the checker is also given each animal character's species from
  `looks`, and asked yes/no "Is there a <species>?" if the free list is unclear.
- How the queue models the check phase (new item kinds, or a step inside the run).
- The Settings copy and download size line.
- Fake checker for tests: scripted answers per picture.

## Calls I made (for the author to check)

- `looks` is written only when you press "Write from description"; empty falls back to today's
  description.
- New animal characters, and existing ones, default to "real animal".
- Missing speakers are added to the picture's cast automatically by the planner; a line in the
  Pages step can only be given to someone in the picture.
- Failed tries are deleted; only the best try of each version is kept.
- Existing pictures are not checked until they are remade.
- "Check pictures" is an app-wide setting, on by default once the checker is downloaded.
- Covers and back covers are checked like scenes; character designs are not.
