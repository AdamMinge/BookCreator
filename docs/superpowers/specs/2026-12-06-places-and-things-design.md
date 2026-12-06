# Places & things: reference images for settings and objects

Status: decided by the controller on 2026-12-06. The author asked for the feature and handed over
every decision ("do it all without my intervention; I approve all actions"). Every choice below
is therefore the controller's call and can be corrected after the fact.

## Intent

Today only characters have reference images. The author wants the same for places and objects.

- They photograph (or describe) a real place, such as the grandparents' garden, a kitchen or a
  park, or an object, such as a favourite teddy, a red bike or a toy boat.
- The app draws it in the book's style.
- The author picks the version they like.
- That place or thing then looks the same in every scene it appears in.

This matters most for personal books: the child should recognise *their* garden and *their* teddy
on every page.

Success means the author can:
1. add the "Garden", with a photo;
2. get three styled versions and choose one;
3. see it attached to the scenes set in the garden;
4. regenerate those scenes and recognise the garden.

Changing the garden's photo or description later marks exactly those scenes "Out of date", as
characters do today.

## Goals

- A new kind of book subject, the **place or thing**:
  - a name, a kind (`place` or `thing`) and a description;
  - optional photos;
  - a per-item OpenAI photo consent (default off), the same rule as for characters.
- **Looks:** generated versions in the book's style (the "design" candidates). The author chooses
  one and approves it as the item's reference (one image).
- **Scenes:** each story beat and each picture can list the places and things in it.
  - The story writer may tag beats with the declared items.
  - The page planner carries the tags to the pictures.
  - The author can change them on any picture.
- **Prompts:** a scene's request attaches the approved reference of each place and thing in it,
  after the characters' references, labelled in order, with one line per item saying what it is
  and that it must match its reference.
- **Staleness and going back:**
  - Changing an item's description, kind, photos (in use), or the book's style marks its look
    "Out of date".
  - Changing its approved look marks every picture that uses it "Out of date".
  - "Accept as is" works the same as for characters.
- **The reference budget is checked, never silently trimmed.** If a picture would need more
  reference images than the engine takes, the request is refused with a message naming the
  picture and what to remove. The picture's editor shows the budget before generating.

## Non-goals (v1)

- Several views per place or thing (front, side, ...). One approved image is enough for a
  setting or a prop, and it keeps within the local engine's reference budget.
- Outfits or variants of a thing (an open and a closed box). The scene description says how it
  appears.
- Export and import of places and things between books. Characters have this; it can come later
  by reusing the same packaging.
- Masks, inpainting or compositing the real photo into the scene. The item is redrawn in style.

## Anti-goals (a failure even if it "works")

- Existing books and pictures must not go out of date. A picture with no places or things must
  keep exactly the fingerprint it has today. Add the `places` input only when the list is
  non-empty.
- Photos must never leave the computer for OpenAI without the item's own consent. EXIF and GPS
  are stripped as for character photos.
- References are never dropped quietly to fit the engine.
- Character and place ids must never collide in shared state (`state.references`, `approvals`,
  `Target` keys).

## Constraints from the existing code

- `Target("design", id)`, `ReferenceSet`, `state.references`, `state.approvals`, the
  candidates/selection store and the accept-as-is machinery are keyed by subject id. Places reuse
  them, so ids must be unique across characters **and** places. A `BookSpec` validator enforces
  this, and `_free_id` checks both lists.
- Local engine (`images/local.py`):
  - `REFERENCE_LIMITS = ((512, 6), (768, 4))`;
  - a character sends `LOCAL_ROLES` (2 images);
  - a place or thing sends 1 (`canonical`).
  - Budget per picture: `2 × characters + places_and_things ≤ max_references(ref_size)`.
- OpenAI: each character sends `OPENAI_ROLES` (3) and each place or thing sends 1. The budget is
  the provider's capability limit (`Capabilities` of the OpenAI provider). The builder reads it
  from there and does not hard-code it.
- Local prompts are limited to `MAX_PROMPT_TOKENS`. The place lines must be short (name plus
  description); an over-long prompt is already refused with a clear message.
- Fingerprints:
  - `_illustration_inputs` gains `"places": [...]` only when the picture has any;
  - `illustration_input_parts` gains `place:<id>` parts;
  - `references_status`/`references_stale_reason` work for places through the generalised
    reference inputs.
- `Beat.places` and `Illustration.places` default to `[]`, so old story and plan revisions load
  unchanged. `BookSpec.places` defaults to `[]`, and `schema_version` stays 1.

## Approaches considered

1. **A parallel copy.** Add `Place` and `services/places.py` and `routes/places.py` that copy the
   character code: photo intake, designs, approval and staleness.
   - Fast to write.
   - Duplicates about 400 lines that must then stay in step, against the author's explicit "DRY"
     request.
2. **Generalise the character pipeline into "subjects" (chosen).** Extract the shared part into
   one subject-reference module. It covers:
   - photo intake with EXIF/GPS stripping and format checks;
   - design candidate generation;
   - selection;
   - approval into a `ReferenceSet`;
   - reference inputs and staleness;
   - the photo consent rule (`photo_paths_used`);
   - the "used by a beat or picture, so it cannot be removed" check.

   Characters keep what is theirs on top of it: outfits, views, cast and export/import. Places
   and things are a thin layer.
   - More work up front.
   - One pipeline to test and fix.
   - It answers the review's DRY concern directly.
3. **Make a place a kind of `Character`** (`kind: "place"`).
   - The fewest model changes.
   - Characters carry outfits, personality and views, and they sit in `cast` with an outfit.
     Every place would need those ignored or faked, every cast-related rule (speakers,
     suggested characters, the 3-character limit) would need exceptions, and the UI would show
     outfits for a kitchen. It is wrong at the model level.

Approach 2 is chosen because it is the only one that keeps one tested pipeline without bending the
character model. The exact seams follow the whole-branch review's generalisation recommendation:
see the plan.

## The design

### Model (`core/models.py`)

```python
class Place(_Model):
    id: Id
    name: str
    kind: Literal["place", "thing"] = "place"
    description: str = ""
    photos: list[str] = Field(default_factory=list)
    use_photos_with_openai: bool = False

BookSpec.places: list[Place] = []          # ids unique across characters + places
Beat.places: list[Id] = []                 # declared place/thing ids, in order
Illustration.places: list[Id] = []
```

### Looks (designs)

- Target: `design/<place_id>`, the same store as character designs.
- The number of versions is `generation.design_versions`.
- Prompt (in English), built in `images/prompts.py` as `place_design_request`:
  - **place:** "An establishing view of <name>: <description>. Drawn in the book's style. No
    people or animals, no text or signs with writing." With photos: "Keep the layout,
    landmarks, shapes and colours of the place in the photos; redraw it in the style; leave out
    any people." Aspect 3:2.
  - **thing:** "<name>: <description>. The object alone, centred, whole, on a plain light
    background; no people, no text." With photos: "It must be this exact object: shape,
    colours, markings." Aspect 1:1.
- Fingerprint: the generalised reference inputs (description, kind, the photos really used, the
  style fields).

### Approval

- The author chooses one design and approves it. This produces
  `ReferenceSet(files={"canonical": <path>}, ...)` in `state.references[place_id]` and
  `state.approvals[place_id]`.
- The same statuses as characters: missing, stale with a reason, or OK, plus "Accept as is".

### Scenes

- **Story writer** (`story/planner.py`):
  - The prompt lists the declared places and things (id, name, kind, short description).
  - Each beat may carry `"places": [<declared id>, ...]`.
  - An unknown id goes back as validation feedback, as cast ids do today. The writer never
    invents new places. Suggested places are a non-goal.
- **Page planner:**
  - A panel's picture defaults to the union of its beats' places, in order of first appearance.
  - The planner's LLM may override the list per picture, as with `cast`.
  - The cover may list places too.
- **Author edits:**
  - `edit_illustration(..., places=[...])` changes the list through the plan's own validated
    save, so only that picture goes stale.
  - If the Story step lets the author edit a beat's cast, it lets them edit the beat's places the
    same way. Otherwise beat places come only from the writer, and the picture-level edit is the
    author's tool.
- **Validation:** the plan and story validators refuse ids that are not declared places or things.
  Removing a place or thing that a beat or picture uses is refused, naming where it is used, as
  for characters.

### Prompts for scenes (`scene_request`)

The characters' lines and references come first, unchanged. Then, when the picture has places or
things:

```
Places and things in this picture:
- garden (Grandma's garden, place): <description>. The setting must match Reference image 7: same layout, landmarks and colours, seen from whatever angle the scene needs.
- teddy (Teddy, thing): <description>. It must look exactly like Reference image 8.
```

- Reference numbering continues after the characters' references.
- An item with no approved look raises `BookError`: "<name> has no approved look yet. Approve it
  in Places & things before making pictures with it." A stale look raises a similar error. This
  mirrors `_approved_references`.
- Budget: when `needed > limit`, raise `BookError` naming the picture, the count and the limit:
  "Take a character, place or thing out of this picture". The picture list exposes `needed` and
  `limit`, so the UI can warn before a batch.
- The batch estimate and precheck count it, so a batch is refused before any request is made.

### Staleness

- **Reference inputs:** generalised per subject. A character keeps exactly its current inputs; its
  fingerprint must not change. A place uses
  `{description, kind, photos_used, photos, style}`.
- **Illustration inputs:**
  ```python
  if illustration.places:
      inputs["places"] = [{"place": id, "description": ..., "kind": ...,
                           "photos": [...], "references": hashes or None} for id in places]
  ```
  `illustration_input_parts` adds `place:<id>` parts and a `places` order part, so the stale
  reason can say "Grandma's garden changed".
- **Existing pictures:** a picture with `places == []` produces byte-identical inputs to today. A
  test pins this, using a fixed fingerprint from before the change.

### API

- These routes mirror the character routes under `/api/books/{id}/places`:
  - create, update and delete;
  - add a photo;
  - make looks (`POST .../designs`, a run with target `place:<id>`);
  - list candidates, select, undo and approve.
- The design candidate listing and selection reuse the generic candidate routes where they
  already exist. The builder decides by following the shared helpers.
- The picture edit route accepts `places`.
- The illustration list returns each picture's `places`, `needed` and `limit`.

### UI

- **A new step, "Places & things"**, after Characters and before Story. It is optional: a book
  with none of them is complete. The sidebar shows it with its status.
  - It reuses the Characters patterns: a card per item, `PhotoInput` with the consent switch,
    and the look panel. One design grid with choose and approve; there are no views.
  - Empty state: "Add the places and things that should look the same on every page, such as
    your garden or a favourite toy. A photo helps; a description is enough."
- **Illustrations, picture detail:**
  - A "Places & things" chip list (toggle declared items), next to the cast.
  - A small "Uses N of M reference images" line, which turns into a warning when over the limit.
  - Stale reasons name the place or thing.
- **Story step:** if beat cast is editable, beat places are editable in the same way.
- The final placement and look follow the GUI review's recommendation (see the plan).

## Decisions after the builder check (controller, 2026-12-06)

1. **Attaching an item to existing scenes: "Use in scenes".**
   - Each place or thing card has a "Use in scenes" panel. It lists every picture of the current
     plan with a checkbox, and the pictures that already use the item are ticked.
   - Pictures whose beat `location`, or whose own description, mentions the item's name
     (case-insensitive, whole words) are shown first and marked "mentions <name>". They are
     suggestions only and are never ticked automatically.
   - Saving applies the changed ticks as **one** plan revision through the plan's validated save
     (`set_item_scenes(book, place_id, illustration_ids)`). Only the pictures whose list changed go
     stale.
   - Beat-level places come only from the story writer in v1. `Story.svelte` has no beat cast
     editing, so beat places have none either.
   - The e2e flow adds the place after the story and plan exist, and attaches it with this panel.
2. **A stale look blocks scenes, as for characters.**
   - Changing an item's description or photos makes its look stale. `scene_request` refuses until
     the author makes and approves a new look, or uses "Accept as is".
   - The stale-picture hint says which look to redo or accept, and links to it.
3. **Reference budget: an opt-in lighter mode per picture.**
   - `Illustration.reference_detail: Literal["full", "light"] = "full"`.
   - "light" sends one image per character: `canonical` for the local engine, `body` for OpenAI.
   - It enters the illustration fingerprint **only when it is "light"**, so old pictures keep their
     fingerprint.
   - `list_view` returns `needed` for each picture, computed from the model without building
     requests, and the engine's `limit` when the queue's capabilities can be read. When they
     cannot, `limit` is `null` and the UI shows only "Needs N reference images".
   - When `needed > limit`, the picture detail shows a warning with a one-click "Use one image per
     character for this picture".
   - `batch_estimate` returns `over_budget: [ids]` when the limit is known, and the batch confirm
     dialog lists them.
   - The submit-time check (`Capabilities.check`) stays the hard refusal. Its message counts
     places and things too.
4. **Prompt length.**
   - The API caps `Place.name` at 80 characters and `Place.description` at 600.
   - The local engine's too-long message says "Shorten the scene, character or place
     descriptions".
   - There is no tokenizer precheck in v1 (deferred).
5. **The UI** follows the GUI review's placement and patterns. Without them, the step is
   `Characters.svelte` minus outfits and views, using `PhotoInput` and a one-image look panel.
6. **Pilot.** `pilot_ids` first covers every character, as it does now. It then prefers scenes
   that use a place or thing that no pilot scene covers yet.

## Decisions from the whole-branch review (controller, 2026-12-06)

The review text is in `.superpowers/sdd/2026-12-05-bookcreator/phase2-code-review.md`.

- **Order.** Release fixes (I1–I4, M2, M3, M6) and the shared seams come before this feature:
  - D1: one lock and one way to write;
  - D2: typed accessors;
  - D3: scene reference roles and the budget live in `Capabilities`, not in prompts;
  - D5: photo intake split out;
  - D6: one subject check.
- **Shared code with characters.**
  - The places step uses the shared Svelte helpers (D8). Places reuse the generic subject seams
    the review lists: `find_subject`, `intake_photo`, `photo_paths_used(spec, subject,
    provider)`, `approve`, `reference_inputs` per kind, `usages`, `reference_budget`, and the
    generic `DesignPanel` with "Accept as is".
- **Folder layout.** v1 keeps `characters/<id>/` as the shared subject folder: no store change.
  This is internal and invisible to the author.
- **Ids.**
  - Ids are unique across characters and places.
  - Deleting a subject clears its state entries: `references`, `approvals`, `selections` of its
    targets, and the `accepted_stale` keys for them.
  - `_free_id` also refuses an id that still has state or folder leftovers. A new subject never
    inherits an old look.
- **Photo consent.** The rule is judged under the provider the item was made with (I1 fix), for
  places too.
- **Prompt wording.** The photo label is per kind: "photo of the real place/object", not
  "person".
- **Request metadata.**
  - `options["kinds"]` lists character kinds only.
  - `Reference.character_id` stays as it is, holding the subject id for places. If it is ever
    renamed, `from_dict` accepts the old key.
- **Local GPU check (required before the feature is called done).**
  - Measure "2 characters + 1 place" and "1 character + 2 things" on the RTX 4060.
  - Check composition: the place reference must not take over the scene or copy itself in.
  - Check VRAM at 512 and 768.
  - If a place reference dominates, adjust its prompt line, or send places at a smaller reference
    size. Record the result in the task report.

## Left to the builder

- The exact module names and seams of the generalisation, following the whole-branch review.
- Whether candidate routes are shared or mirrored. Shared is preferred.
- Exact copy text, apart from the prompts' rules above, which are requirements.
- The aspect ratios and test fixtures.

## Testing

- **Unit tests:**
  - model defaults and old-book loading;
  - the id uniqueness validator;
  - the place design prompt (photos used versus not, per consent and provider);
  - approval;
  - staleness (each input, plus the anti-goal pin that pictures without places keep their
    fingerprint);
  - scene prompt numbering and lines;
  - the budget refusal;
  - planner tagging and defaulting;
  - unknown-id feedback;
  - the delete refusal.
- **API tests** for every route, including EXIF stripping on a place photo.
- **Vitest** for the new step, the picture detail chips, the budget line and the out-of-order
  load rules (latest load wins; edits win over loads).
- **e2e (fake providers):** add a place with a photo, make looks, approve, see it on a scene,
  generate, change its description, see the scene go "Out of date", regenerate.
