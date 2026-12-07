# Story model spike (local stories, Task 4), 2026-12-07

**Update after Tasks 4b–4c: see "Rerun after Tasks 4b–4c" at the end.** Qwen3.5 9B now finishes both books (28 of 28 first answers valid; 4.3 and 9.5 minutes). Bielik is withdrawn as the alternative because it cannot write the page plan without JSON mode.

**Result: no candidate passes all three criteria.** The pick is **Qwen3.5 9B** (`qwen3.5:9b`) as
the default. It passes two criteria on the 12-page Polish picture book: 15 of 15 first answers
valid over three runs, and the whole book in 2.6 to 3.5 minutes. It fails the third: its Polish
has obvious grammar errors in every run. The alternative is **Bielik 11B v3.1**, labelled
"better Polish, slower". It writes the only clean Polish, but it ran at 14 tokens/s, cannot use
the engine's JSON mode, and did not finish the book because it kept a character the book does
not declare. Qwen3 8B and Gemma 3 12B are not recommended (reasons below).

No model completed the 16-page English comic end to end. The cause is mostly the planner, not the
models: the comic outline's beat count is not enforced, and the page plan for a 64-beat comic is a
single request of about 21K tokens. See "Planner findings".

The script is `scripts/spike_story_models.py`. Run it by hand; the app and the tests do not import
it. The generated stories, every request and reply, and the per-run numbers are in the scratch
area `/tmp/claude-1000/s/169074202270/scratchpad/story-spike/<model>/<book>/` and are not
committed:

- `result.json`
- `calls.jsonl`
- `outline.json`
- `story.json`
- `plan.json`
- `story.txt`

## Set-up

- **Engine.** The app's own `LocalEngine` (Ollama 0.40.21), with `system_url=None` and its cache
  in `~/.cache/bookcreator-t6/`. Models are in `engine-models/` there (`OLLAMA_MODELS`). `HOME`
  is `engine/home`, so nothing was written to `~/.ollama`. The system Ollama and Docker were never
  used. Every call goes through `engine.local_http.client()`, so no proxy is used. The engine sets
  `OLLAMA_NO_CLOUD=1`. The only requests that left the computer were the four model pulls.
- **Backend.** `SpikeBackend` implements the planner's `TextBackend`
  (`complete(system, user) -> str`). It posts to `/api/chat` with `stream: false`,
  `format: "json"` (unless `--format none`), `think: false` and `options`:
  `{num_ctx, temperature, top_p[, top_k]}`. It records `prompt_eval_count`, `eval_count`,
  `eval_duration` and `done_reason` for every call. An engine answer of 500 counts as an unusable
  reply, so `ask_json` asks again as it would after bad JSON. A 400 stops the run.
- **Counting.** `planner.ask_json` is wrapped, so each JSON request is counted with its number of
  tries. A "valid first answer" is a request whose first reply parsed and passed the planner's
  checks. The length re-asks (`_length_feedback`) are counted separately.
- **Flow.** The real `generate_outline`, then `write_story_with_suggestions` (with a progress
  callback), then `plan_pages`, with no changes to planner.py.
- **GPU.** `nvidia-smi` was sampled every 0.5 s for the card's peak memory, and its compute
  processes every 5 s. Before each run the script waits if the card holds more than 1 GiB; it
  never had to wait. A Docker Ollama from another project (`loreforge-ollama-eval`) started at
  about 19:47. It held 344 MiB for the first qwen3:8b and qwen3.5:9b runs and was gone by 20:24.
  That is under the 1 GB limit, so nobody waited, and it was not touched. Token speeds with and
  without it were the same (38–43 tokens/s).
- **The books** (`polish_picture_book`, `english_comic` in the script, built with `new_book_spec`):
  - "Ola i Pestka": `square-picture-book`, 12 pages, `pl`, ages 5–7, genre `adventure`.
    - Characters: Ola, a woman ("ciekawa świata, uparta, czasem zbyt pewna siebie; żartuje, gdy się
      boi"), and Pestka, a real-animal dog ("ostrożna, węszy niebezpieczeństwo, szczeka krótko i
      rzeczowo").
    - Premise: grandpa's map to a mountain lake, and the weather turns.
  - "The Lighthouse Signal": `a4-comic`, 16 pages, 1–4 panels a page, `en`, ages 13–16, genre
    `mystery`.
    - Characters: Maya ("sharp, impatient, sarcastic"), Leo ("calm, cautious, dry humour; speaks
      little") and Mr Harlow ("gruff, guarded, old-fashioned turns of phrase").
    - Premise: a decommissioned lighthouse flashing at night.

## Candidates (tags checked on ollama.com on 2026-12-07)

| Model | Tag | Quant | Download (bytes) | Loaded at num_ctx 8192 | Note |
|---|---|---|---|---|---|
| Qwen3 8B | `qwen3:8b` (= `8b-q4_K_M`) | Q4_K_M | 5,225,388,164 | 6.19 GB, all on GPU | thinking model; `think: false` |
| Qwen3.5 9B | `qwen3.5:9b` (= `9b-q4_K_M`, the `latest` 9B) | Q4_K_M | 6,550,825,550 | 5.74 GB, all on GPU (6.02 GB at 16K, 6.97 GB at 24K with 0.8 GB on CPU) | published; hybrid attention, small KV cache; `think: false` |
| Bielik 11B v3.1 | `SpeakLeash/bielik-11b-v3.1-instruct:Q4_K_M` | Q4_K_M | 6,724,115,425 | 8.59 GB, 6.95 GB on GPU (1.6 GB on CPU) | Apache-2.0; newest SpeakLeash build (v3.0 also on the hub); default temperature 0.1 in its Modelfile |
| Gemma 3 12B | `gemma3:12b` (= `12b-it-q4_K_M`) | Q4_K_M | 8,164,039,732 | 8.14 GB, 5.74 GB on GPU (2.4 GB on CPU) | not a thinking model; Modelfile: temperature 1, top_k 64, top_p 0.95 |

All four models are left in `~/.cache/bookcreator-t6/engine-models/`. With the checker
(`qwen3-vl:4b-instruct`, 3,337,225,651 bytes), the folder holds 28 GB.

The card is an RTX 4060 Laptop GPU with 8 GB (8188 MiB).

## Results

Options in all runs: `num_ctx` 8192 unless stated, and `think: false`.

- Qwen runs: temperature 0.7, top_p 0.9.
- Bielik: the same, with `--format none`.
- Gemma: temperature 1.0, top_p 0.95, top_k 64 (its own defaults), with `format: "json"`.

A first Gemma try at 0.7/0.9 looped in JSON mode on the first request (it is under `failed-starts/`).

### The 12-page Polish picture book

| Model, run | Finished | Valid first answers | Retries | Length re-asks | Beats in target (low–high: 44–67 words) | Total time | Tokens/s | Story words/s | Peak card memory | Largest prompt (prompt + output) |
|---|---|---|---|---|---|---|---|---|---|---|
| qwen3:8b run 1 | no: plan failed 3 times (2 panels on a `spread`, then 13 pages) | 4/5 | 3 | 2 | – (the run crashed before counting) | 332 s | 38.0 | – | – (not recorded) | 3255 (5.2K) |
| qwen3:8b run 2 | yes | 5/5 | 0 | 2 | 0/12 (all under, ~32 words) | 193 s | 39.5 | 2.0 | 6418 MiB | 3231 (5.1K) |
| **qwen3.5:9b run 1** | yes | 5/5 | 0 | 0 | 5/12 | 209 s | 38.2 | 2.5 | 6856 MiB | 3453 (5.7K) |
| **qwen3.5:9b run 2** | yes | 5/5 | 0 | 0 | 3/12 | 158 s | 41.6 | 2.6 | 6535 MiB | 3283 (5.1K) |
| **qwen3.5:9b run 3** | yes | 5/5 | 0 | 0 | 1/12 | 164 s | 41.6 | 2.4 | 6536 MiB | 3217 (5.3K) |
| Bielik 11B v3.1 (no JSON mode) | no: story part 3 rejected 3 times (an undeclared speaker, `dziadek`) | 2/4 | 3 | 2 | – | 599 s (stopped at story 3/3) | 13.7 | – | 6780 MiB | 4541 (5.5K) |
| gemma3:12b | no: plan failed 3 times (13 pages, then 2 panels on a `spread`) | 3/5 | 4 (2 were engine 500s: "token repeat limit reached") | 0 | 0/12 (all under, ~33 words) | 1020 s | 12.4 | 0.4 | 6838 MiB | 3211 (5.6K) |

### The 16-page English comic

| Model, run | Beats in the outline (asked: 16–64) | Story | Page plan | Valid first answers (story) | Beats in target | Time | Tokens/s | Peak card | Largest prompt |
|---|---|---|---|---|---|---|---|---|---|
| qwen3:8b run 1 | 14 | written (5 parts) | failed 3 times: 7 pages, not 16 | 5/6 (+ plan 0/1) | 3/14 (54–81) | 295 s | 38.9 | 6418 MiB | 3511 (5.6K) |
| qwen3:8b run 2 | 14 | written (5 parts) | failed 3 times: 7 pages | 5/6 (+ plan 0/1) | 3/14 | 264 s | 42.8 | 6098 MiB | 3559 (5.4K) |
| qwen3.5:9b, num_ctx 8192 | 64 | written (22 parts, 64 beats, 201 lines) | engine 400: the plan prompt (11.9K tokens) is longer than num_ctx | 22/23 (outline + story) | 8/64 (40–59) | 849 s for outline + story | 40.3 | 6856 MiB | story 5312 (6.2K); plan 11.9K |
| same story, plan at num_ctx 16384 | – | – | failed 3 times: the answer was cut at 16384 (`done_reason: length`: 11.9K prompt + 4.5K output) | – | – | 357 s | 39.0 | 6797 MiB | 11925 (16.4K) |
| same story, plan at num_ctx 24576 | – | – | failed 3 times: 39, then 59 pages, then beats b51–b62 left out (8.2–8.8K tokens of output, about 4 min per try) | – | – | 690 s | 34.6 | 6939 MiB | 11961 (20.8K) |

Bielik's English comic was not run. It is a Polish model, it runs at 14 tokens/s, and its English
comic would have run past 30 minutes. The run was stopped about 12 s after it started, before its
first answer. Gemma's comic was not run, for the time budget: at 12 tokens/s it would take 25
minutes or more.

### Against the Evaluation criteria (12-page Polish book)

| Model | ≥ 90% valid first answers | Whole book ≤ 15 min | Polish without obvious grammar errors | Verdict |
|---|---|---|---|---|
| qwen3.5:9b | **pass** (15/15 = 100% over 3 runs; 22/23 = 96% for the comic's outline and story) | **pass** (2.6–3.5 min) | **fail** | default, with the gap stated |
| qwen3:8b | fail (9/10 Polish; 10/14 comic; 19/24 = 79% overall) | pass (3.2–5.5 min) | **fail** (worst) | not recommended |
| Bielik 11B v3.1 | fail (2/4) | at risk: 10 min for ¾ of the story, no plan yet; about 14–17 min projected | **pass** (one small agreement slip) | alternative for Polish |
| gemma3:12b | fail (3/5) | **fail** (17 min) | fail (fewer errors than Qwen) | not recommended on an 8 GB card |

## Read-through

**Qwen3 8B, Polish: fails.** The story is naive. The narration often copies the outline
summary word for word. Morals are spelled out ("Wiedzą, że przyjaźń i zaufanie są najważniejsze").
Many forms are not Polish words, or are wrong:

- "Wiatr dmuchi w ich włosy, a słońce świeci z tylu, jakby chciło ich dotknąć"
- "Wiatr dalej szumia, jakby szepczał"
- "bo wiedzi, że są blisko"
- "Sąśmy blisko"
- "schować się w kłącze"
- "nowy wspólne wspomnienie"

The dog talks in sentences: "pestka: Nie ma powodu się obawiać. Sąśmy blisko."

**Qwen3 8B, English comic: competent but generic.** The lines are a real back-and-forth (2–4
lines a beat). The narration repeats the outline ("Leo finds a strange note in the lighthouse that
mentions a 'last message.'"). Maya pushes ("No, it's the light—something's going on.") and Leo
holds back ("It's late. We should go back."). By the end both speak in the same reflective voice:
"And maybe… that's the real message. Not to forget. But to hold on." Its outline had 14 beats for
16 pages in both runs, so the page plan could not succeed.

**Qwen3.5 9B, Polish: fails, but with a better story.** The structure is better than Qwen3's:
a real low point, a setup that pays off, Ola's overconfidence against Pestka's caution, and
concrete scenes. In run 1 the wind blows Ola's backpack down the slope and Pestka grabs the
straps. The Polish has obvious errors in every run:

- Calques from English: "Smelluje... nie tak łatwo", "szarpiąc Ola's zieloną kurtkę"
- Agreement errors: "Moje plecak!", "nasze cel", "Żółte słońce znikają"
- Non-words: "marszy", "jak ciężka woł", "założać"
- Wrong case: "Oly" for "Oli"
- Nonsense: "Ola zajrzę do swojego plecak", "wydmuchuje Oli plecak z plecaka", "ślady kopyt Pestki"

The real-animal dog speaks words, sometimes as a cat: "pestka: Miau? Nie, nie miauw. Smród
wilgoci jest silny."

**Qwen3.5 9B, English comic: the best comic writing in the spike.** The lines are short, overlap
and push back, and the scenes are real interrogations:

> mr-harlow: Step back! I've not been near this tower since ninety-eight.
> maya: But someone used the keys recently, Mr. Harlow.
> mr-harlow: This is trespassing! Do not even think about climbing those stairs!

> maya: Your hands are shaking too hard to lie.

The three voices stay apart:

- Maya: clipped and accusatory ("Haunted? No. Sabotaged.").
- Leo: factual and dry ("The wood is warm. Even in this storm.").
- Harlow: old-fashioned ("I've not been…").

It has faults:

- A stage direction is spoken as a line ("mr-harlow: My face goes pale. You know more?").
- The discovery of the transmitter is told twice (b17 and b20).
- Harlow briefly drops his voice ("Follow me to the safe haven.").
- Beats run about 28 words against a target of 40–59.

The story is not naive: a smuggler, a keeper who stayed silent, and a second distress signal.

**Bielik 11B v3.1, Polish: the only clean Polish, but a flat story.** The Polish is natural and
grammatical:

- "Ola i Pestka wyruszają w drogę, pełne entuzjazmu i ciekawości świata."
- "Stałyśmy się jeszcze bliższe."
- "Jestem z was bardzo dumny, dziewczyny! Spełniłyście moje marzenie."

There is one agreement slip: "zmęczeni" for two females. The story is the most naive in the
spike. It is preachy and repetitive: Pestka says "Bezpieczeństwo przede wszystkim" three times and
"Przyjaźń to najlepsza nagroda za każdą wędrówkę". The dog speaks full sentences. Its own outline
put grandpa ("dziadek", not a declared character) into the last beat. The story step then gave him
a line three times, despite the rejection message, and failed.

**Gemma 3 12B, Polish: the most literary, with errors and slow.** The narration is good:
"Rozpędziła się burza. Wiatr hulał, targając gałęziami drzew, a deszcz biczował twarze." It was
the only model that kept the real-animal dog silent. It has grammar and agreement errors:

- "Pestka zatrzymał się" next to "Pestka ruszyła": the dog's gender switches.
- "wcisnęli się" (should be "wcisnęły"), "merdziała", "drapa się", "z dziadka mapy".

Its tense switches between beats. It translated the arc labels ("Chce:", "Zatrzyma (b4):"). It
puts the dialogue in the narration and again in `lines`. In JSON mode it looped twice ("token
repeat limit reached").

## Voices (Task 2 review: the `voice` line is boilerplate)

- **English comic.** Qwen3.5 kept three distinct voices through 64 beats, helped by the concrete
  personalities in the cast. It still drifted in places (Harlow "Follow me to the safe haven").
  Qwen3 8B merged Maya and Leo by the end.
- **Polish book.** The voices are weak in every model. Ola sounds the same in every model. The
  dog's voice is not defined: it barks, meows, growls or speaks full sentences, sometimes all in
  one story.
- **Conclusion.** The generic line "voice: their own way of talking, from who they are
  (personality…): word choice, sentence length and rhythm" is not enough over many chunks. Two
  changes look needed (planner.py was not changed here):
  - A concrete voice note per character, written once by the outline step and repeated in every
    chunk. For example: "Maya: short, sarcastic, asks questions; Leo: few words, dry, facts;
    Harlow: old-fashioned idioms, deflects".
  - A rule for real animals: no spoken words, only sounds, or no `lines` at all.

## Context size (`num_ctx`)

| | Largest prompt | With its answer | 8192 enough? |
|---|---|---|---|
| Polish picture book, Qwen tokenizer (outline / story chunk / plan) | 1.3K / 2.9K / 3.5K | 5.7K | yes |
| Polish picture book, Bielik tokenizer (about 1.9× Qwen's tokens on these prompts) | 2.5K / 4.5K / – | 5.5K | yes |
| Comic with 14 beats (plan) | 3.6K | 5.6K | yes |
| Comic with 64 beats, story chunk 22 of 22 (grows ~45 tokens a part) | 5.3K | 6.2K | yes |
| Comic with 64 beats, page plan | 11.9K | 20.8K | **no**: 400 at 8192, cut off at 16384; 24576 holds it |

Recommendation for Task 5:

- Keep `num_ctx` 8192 for the outline and the story chunks.
- For `plan_pages`, size `num_ctx` from the request: about 190 prompt tokens and up to 140 output
  tokens per beat, plus about 1.5K, rounded up to 8K, 16K or 24K. A 64-beat comic needs 24K.
- With Qwen3.5 at 24K, 0.8 GB of the model goes to the CPU (34.6 instead of 40 tokens/s).
- The engine **refuses** a prompt longer than `num_ctx` with a 400; it does not truncate. A
  too-small `num_ctx` for the answer ends it with `done_reason: "length"`. The client should treat
  both as errors with a clear message.

## Planner findings (for Task 5 or a follow-up; planner.py was not changed)

1. **The comic outline's beat count is not checked.** The prompt asks for "between 16 and 64
   beats". Qwen3 8B gave 14 in both runs, and Qwen3.5 gave 64 (the maximum). With 14, no model
   managed to spread the beats over 16 pages. With 64, every page must be `comic_4` with one beat
   per panel; Qwen3.5 made 39 or 59 pages instead. Suggestions:
   - ask for a target, e.g. about 2.5 beats a page (40 for 16 pages);
   - reject an outline outside the range, as other rule breaks are rejected.
2. **The comic page plan is one big request.** A 64-beat comic takes 12K tokens in and 8–9K out:
   about 4 minutes a try at 35–40 tokens/s, so three tries take 12 minutes. Planning the pages in
   chunks, or grouping beats into pages in code and asking the model only for picture
   descriptions, would make it fit an 8K context and a 15-minute book.
3. **Every model misses the word targets on the short side.** In-target rates:
   - Polish book: 0–42% of beats in target.
   - Comic: 12–21%.
   - Over the target: none in any run.

   The re-ask fires only below half the low target, so most beats sit between low/2 and low. The
   comic target (40–59 or 54–81 words a beat) looks high for comic dialogue: the models write
   about 28 words a beat, and those lines read well.
4. **Real-animal characters talk.** In the Qwen and Bielik stories the real-animal dog speaks
   full sentences. Add the rule from "Voices".
5. **Gemma translated the arc labels**, so `Turn (bN)` became `Zatrzyma (b4)`. The prompt could
   say that the labels stay in English, or the parser could accept translated labels.
6. **JSON mode depends on the model.**
   - Bielik with `format: "json"` gets a 400 from the engine ("Failed to initialize samplers:
     std::exception"), even for a tiny prompt.
   - Gemma 3 in JSON mode sometimes loops until the engine stops it (500 "prediction aborted,
     token repeat limit reached").
   - For Task 5: a per-model `json_mode` flag (off for Bielik, where `_extract_json` copes; its
     replies were bare JSON), and treat a 500 as a retryable bad answer, not a failure.

## The pick

| Role | Label | Tag | Download | Options |
|---|---|---|---|---|
| **Default** | "Qwen3.5 9B — recommended" | `qwen3.5:9b` | 6,550,825,550 B (6.6 GB) | `think: false`, `format: "json"`, temperature 0.7, top_p 0.9, `num_ctx` 8192 (more for a long comic plan, see above). Qwen's published non-thinking settings (0.7 / 0.8 / top_k 20) were not tried. |
| **Alternative** | "Bielik 11B — better Polish, slower" | `SpeakLeash/bielik-11b-v3.1-instruct:Q4_K_M` | 6,724,115,425 B (6.7 GB) | `think: false`, **no `format`**, temperature 0.7, top_p 0.9, `num_ctx` 8192. It runs partly on the CPU on an 8 GB card (14 tokens/s, about 3× slower). |

Not recommended:

- **Qwen3 8B.** It is a little smaller than Qwen3.5 9B (5.2 GB download, 6.1–6.4 GB on the card)
  at the same speed. It has worse Polish, lower validity (79%), and its comic outlines are too
  short. It could stay listed as "smaller", but it is not worth it.
- **Gemma 3 12B.** It runs partly on the CPU (12 tokens/s), took 17 minutes for the Polish book,
  and its JSON mode is unreliable.

Why Qwen3.5 is the default despite its Polish: it is the only candidate that produced every
picture book end to end, every time (3 of 3), with 100% valid first answers, in under 4 minutes,
fully on the GPU. Its English comic dialogue is the best in the spike. Bielik is the Polish
fallback; it passes the grammar criterion but fails validity and is close to the time limit.

**The gap, plainly:** no candidate writes clean Polish fast enough to be the default. A Polish book
from the default will need a human read-through.

## Not tried (time budget)

- Thinking on (`think: true`) for Qwen3/Qwen3.5. It would add many tokens per request; the
  JSON-only answers were already valid without it.
- Bielik v3.0, Qwen's own sampling defaults, a Polish book with a declared grandpa, and Bielik at
  a lower temperature (its Modelfile says 0.1). A lower temperature might fix the invented speaker
  and the repetition.
- A second Polish book read by a native speaker. The grammar notes above are one read-through.

## Running it again

```sh
uv run python scripts/spike_story_models.py pull qwen3.5:9b     # once; the engine's /api/pull
uv run python scripts/spike_story_models.py run --model qwen3.5:9b --book pl
uv run python scripts/spike_story_models.py run --model qwen3.5:9b --book en
uv run python scripts/spike_story_models.py run --model SpeakLeash/bielik-11b-v3.1-instruct:Q4_K_M --book pl --format none
uv run python scripts/spike_story_models.py run --model gemma3:12b --book pl --temperature 1.0 --top-p 0.95 --top-k 64
uv run python scripts/spike_story_models.py run --model qwen3.5:9b --book en --num-ctx 24576 \
    --from-story <dir>/story.json --suffix=-plan24k        # the page plan only
```

`--suffix` needs `=` when its value starts with `-`. The script starts the engine itself (from
`--cache`, default `~/.cache/bookcreator-t6`) and stops it at the end of each run.

## Rerun after Tasks 4b–4c (2026-12-07, HEAD 5818729)

The rerun used the fixed planner:

- comic outlines of about 2.5 beats a page, with the count checked;
- `group_beats` and the page plan in parts of 4 pages, then the covers;
- voice notes from the outline;
- real animals make sounds only;
- arc labels stay in English;
- undeclared speakers are dropped on the last try;
- targets are given in sentences, with a re-ask below 70% of the low target;
- comic beats are 40–80% of the panel ceiling.

The engine, cache and options are the same as above. Qwen3.5 9B ran with `num_ctx` 8192,
`think: false`, JSON mode, temperature 0.7 and top_p 0.9. Bielik ran with `--format none`. The GPU
was free for every run (41 MiB; no other program on it).

Script changes:

- the `ask_json` wrapper passes `rescue` through and records whether it was used;
- the plan parts get a progress callback, so each `plan n/N` request is counted;
- `story.txt` lists the outline's voice notes.

Results are in `/tmp/claude-1000/s/169074202270/scratchpad/story-spike/rerun/`.

| Run | End to end | Valid first answers (plan parts) | Retries | Length re-asks | Beats in target | Total time | Tokens/s | Peak card | Largest prompt, story / plan part (with answer) |
|---|---|---|---|---|---|---|---|---|---|
| qwen3.5:9b, Polish book | **yes** | **8/8** (plan 4/4) | 0 | 3 | 0/12 (all under; 401 words, about 33 a beat against 44–67) | **258 s** | 41.9 | 6535 MiB | 3408 (4.4K) / 1809 (2.8K) |
| qwen3.5:9b, English comic | **yes**: 40 beats, 16 pages of `comic_2`/`comic_3`, 5 plan parts | **20/20** (plan 5/5) | 1 (inside a length re-ask) | 8 | 10/40 (30 under, 0 over; 26–53 words) | **572 s** (outline 52 s, story 362 s, plan 159 s) | 41.8 | 6535 MiB | 3818 (4.4K) / 2345 (4.0K) |
| Bielik v3.1, Polish, temperature 0.7 | **no**: plan part 2 failed 3 times | 4/6 (plan 0/2) | 4 | 2 | 1/12 | 468 s when it failed | 15.6 | 6809 MiB | 4586 (5.3K) / 3202 (3.7K) |
| Bielik v3.1, Polish, temperature 0.3 | **no**: plan part 3 failed 3 times | 5/7 (plan 1/3) | 5 | 3 | 0/12 | 646 s when it failed | 15.3 | 6811 MiB | 4704 (5.5K) / 3027 (3.7K) |

**Context.** 8192 is now enough everywhere. The largest request with its answer was 5.5K tokens
(a Bielik story part). With Qwen3.5 it was 4.4K. A comic plan part was 2.3K in and 1.7K out, about
4.0K in all, close to the 4.25K estimated for a 64-beat plan part.

**Qwen3.5 9B, English comic: finishes now, in 9.5 minutes.**

- The voice notes are concrete:
  - maya: "Short, punchy sentences; uses rhetorical questions; avoids admitting uncertainty…"
  - leo: "Longer, measured sentences; uses technical terms quietly…"
  - mr-harlow: "Formal, slightly archaic phrasing; uses nautical metaphors…"
- The voices follow the notes:
  - Maya: "Third flash already? This is ridiculous." / "Is this just a broken machine acting up?"
  - Leo: "It's not random noise, Maya. The timing is exact."
  - Harlow: "I must reach the apex now." / "I've held the beam steady in worse gales."
- The comic is thinner than in the first spike. Most beats carry 2 lines of about 20 words, and
  several late beats have a single line and no caption (b28–b30). There are 86 lines over 40
  beats, against 201 over 64 before.
- The plot has holes. The flashes "spell 'Leo'!" and nothing comes of it. Leo asks "That's my
  name? Not a prank?"
- It is still not naive: a lost diver's family code, a red herring, and a keeper who guides a
  ship in.

**Qwen3.5 9B, Polish book: finishes, but the Polish is no better.**

- The dog keeps to sounds almost everywhere ("Woof! Woof! Grrr!", "Hau... hau..."). There are
  two slips: "Hau! W dół! Tam!" has words, and "Hrrrff... grumble..." is English.
- Pestka has no voice note, by design: no notes for real animals. Ola's note is concrete: "Mówi
  krótko i pewnie, używa słów takich jak 'już', 'teraz' i 'musimy'…". Her lines follow it:
  "Teraz! Patrz Pestka – tam jest ono! Musimy iść dalej!"
- Errors as before:
  - "ze swoim psiem Pestką", "chmury zagrzążają", "szlak stawa się"
  - "niebo robi się ciemne jak obszar", "Jest tu nikogo!", "ucha mi się duszą"
  - "chwyci", "liznie"
  - the dog wears boots: "Buty Pestki"
- A planning word leaked into the text: "zapach wilgoci, który czuł pies w beatcie b3".
- The narration repeats the (now longer) outline summaries almost word for word.
- The story is concrete and has a setup that pays off (a stone from grandpa as a waymark), but
  it is thinner than in run 1.

**Length targets.** All misses are still short, even after the re-ask at 70%: 3 of 3 Polish parts
and 8 of 14 comic parts were sent back. The second answers were barely longer, and the planner
keeps them. Polish beats run about 33 words against 44–67. Comic beats run about 21 words against
26–53.

**Bielik v3.1.** Its story and Polish:

| | Temperature 0.7 | Temperature 0.3 |
|---|---|---|
| Story validity | 4 of 4 first answers valid | 4 of 4 first answers valid (one length re-ask failed and its first answer was kept) |
| Undeclared speakers | none | none |
| Polish | clean and natural ("Ola czuje, jak strach zaczyna ją ogarniać, gdy stoją w ciemnej jaskini") | clean, except that Pestka's gender drifts ("Pestka drepcze obok, gotowy", "jakby chciał powiedzieć") |
| The dog's lines | stage directions written as lines ("pestka: Ostrzegawcze szczeknięcie i warczenie"): they would become speech bubbles of description | sounds only ("pestka: Hau! Hau!") |
| Story | flat and preachy; out of order: they reach the lake in b8, then decide to follow Pestka in b9 | flat and moralising ("Nie warto ryzykować", "współpraca i wzajemne zaufanie pozwoliły im…") |
| Ending | they reach the lake | the lake is never found: an honest but limp ending |

It is still slow: 15 tokens/s, and 8–11 minutes before the plan.

**Without JSON mode Bielik cannot write the multi-page plan parts.** It answers with one page
where four are asked. Or it closes the `pages` list too early (`…}]}}, {"page": 10, …`), and the
parser then finds a one-page object or no list. This happened in 5 of 5 failed plan answers, at
both temperatures.

### The pick, after the rerun

**Confirmed: Qwen3.5 9B (`qwen3.5:9b`) is the default.**

- It now produces both books end to end.
- It got 28 of 28 first answers valid, plan parts included.
- The Polish picture book takes 4.3 minutes and the 16-page comic 9.5 minutes. Both are under the
  15-minute limit.
- It stays fully on the GPU at `num_ctx` 8192 (6.5 GB on the card).
- Polish grammar still **fails**.

**Changed: Bielik 11B v3.1 is withdrawn as the alternative.** Its Polish is still the best. But
with JSON mode impossible in this engine, it cannot produce the page plan, so no Bielik book
finishes. It could come back if its JSON mode works, for example with a later engine or a JSON
schema as `format`; that was not tried. The fixed planner was not rerun on Qwen3 8B or Gemma 3
12B. For now there is no tested alternative. Task 5 can ship one story model, or list Qwen3 8B as
"smaller download", untested on the new planner.

### Still open

- Polish quality from the default. The gap is the same as before.
- Beats stay short of their targets, and the length re-ask does not fix it.
- The narration copies the outline summaries.
- The Qwen3.5 comic is thinner now (fewer lines a beat).

## Follow-up experiments (2026-12-07, after the rerun)

**Script.** `scripts/spike_story_followup.py`, run by hand. It reuses `spike_story_models`
(engine, recording backend, books). Its variants monkeypatch planner prompt functions inside the
script; `src/` is not changed.

**Set-up.** The engine, cache and GPU rules are the same as above. The GPU was free (41 MiB), and
the engine was stopped after every run.

**Inputs.**
- A works on the rerun's Qwen3.5 Polish `story.json`.
- C reuses the rerun's outlines for both books, so only the story step changes.

Results are in `/tmp/claude-1000/s/169074202270/scratchpad/story-spike/followup/`.

### A. A Polish language-fix pass

**Set-up.**
- The rerun's Qwen3.5 Polish story was sent in parts of 4 beats.
- The prompt is in English. It asks for fixes to grammar, spelling, case and gender agreement,
  non-words, calques and unnatural phrasing, and for any mention of beats or the outline to be
  removed.
- It must keep the meaning, names, speakers and line counts, the length within ±15%, the dog's
  sound-only lines, and the tone (no morals added).
- The answer has the same shape: `{"beats":[{"id","narration","lines":[{"speaker","text"}]}]}`.

**Results.**

| Model | Valid answers (same ids, speakers and line counts) | Length after / before | Time |
|---|---|---|---|
| Bielik v3.1, temperature 0.2, no `format`, whole book (3 parts) | 3/3 first try | 0.97–1.00 | 95 s, or about 8 s a beat, plus a model swap |
| Qwen3.5 9B, temperature 0.2, JSON mode, part 1 only (b1–b4) | 1/1 first try | 0.91–1.02 | 16 s, or about 4 s a beat (about 50 s a book) |

Neither model added morals or changed the story.

**Bielik's fixes: correct, but timid.** It changed little and fixed 6 of the 17 errors in the
story text. The premise and arc errors ("psiem", "zagrzążają", "stawa się") are in the outline,
which the fix pass does not see and which no reader sees.

| Before | After Bielik | |
|---|---|---|
| "Jest tu nikogo!" | "Nikogo tu nie ma!" | fixed |
| "ciemne jak obszar" | "ciemne jak smoła" | fixed |
| "ucha mi się duszą" | "uszy mi się duszą" | half fixed; still an odd idiom |
| "zanim buty nam pękną" | "zanim buty nam przemokną" | fixed |
| "pestka: Hrrrff... grumble..." | "Hrrrff..." | fixed |
| "Nie mogę tego lubić" | "Nie mogę tego polubić" | still odd |
| "który czuł pies w beatcie b3" | unchanged | **missed**, even though the prompt asked |
| "chwyci Pestkę", "Pestka liznie" | unchanged | missed (should be "chwyta", "liże") |
| "mruczy niezadowolony", "a on drży" (Pestka is a female dog) | unchanged | missed |
| "Buty Pestki" (a dog in boots), "szybciej niż nigdy", "wskazuje dół", "siada na korycie" | unchanged | missed |
| "Woof! Woof!" (not a Polish sound), "Hau! W dół! Tam!" (words) | unchanged | missed |

**Qwen3.5 fixing its own text (b1–b4): bolder.**

- "mruczy niezadowolony" → "mruczy niezadowolona" (agreement fixed).
- "Woof! Woof!" → "Hau! Hau!".
- "Nie mogę tego lubić" → "Nie lubię tego!".
- "Jest tu nikogo!" → "Tu nikogo nie ma!".
- "grumble" removed.
- "ciemne jak obszar" was fixed by dropping the simile ("niebo robi się ciemne").

That is 6 of 6 errors in the part. b5–b12 (the meta leak, "chwyci", "liznie") were not tried.

### B. Bielik with a JSON schema as `format`

The engine refused both requests: a tiny two-field schema, and a page-plan part schema (4 pages,
each with panels of description and cast). Both got 400 "Failed to initialize samplers:
std::exception", the same error as `format: "json"`. The engine (Ollama 0.40.21's llama-server)
cannot build any grammar sampler for this GGUF, so Bielik never got to write. **Bielik cannot come
back through a schema with this engine.** It took 2 minutes.

### C. Length and copying prompt variants on Qwen3.5 (same outlines)

The variants:

- **C1.** "at least N sentences (at least L words; the most H)", with N the top of the range. For
  a comic: "at least N lines".
- **C2.** C1, plus each summary shown under "what happens (do not copy these words; write the
  scene: what they see, do, say and feel)", plus "Never mention beats, beat ids or the outline in
  the story text."
- **C3.** C2 in parts of 2 beats. For comics, also "When two or more characters who can speak are
  in the beat, write at least 3 lines."
- **C0.** Today's prompt, rerun as a control.

"Copied" counts the beats whose narration repeats 8 or more words in a row from their outline
summary.

| Book (beats) | Variant | In target | Words a beat | Lines a beat | Copied | Valid first | Retries / length re-asks | Story time |
|---|---|---|---|---|---|---|---|---|
| Polish (12), target 44–67 | rerun | 0/12 | 33.4 | 1.5 | 9 | 3/3 | 0 / 3 | 146 s |
| | C0 | 0/12 | 24.8 | 1.33 | 8 | 3/3 | 0 / 3 | 136 s |
| | C1 | 0/12 | 30.6 | 1.58 | 10 | 3/3 | 0 / 3 | 142 s |
| | C2 | 0/12 | 28.1 | 1.25 | **5** | 3/3 | 0 / 3 | 136 s |
| | C3 | 0/12 | 30.4 | 1.75 | 9 | 6/6 | 1 / 5 | 151 s |
| English comic (first 12 of 40), target 26–53 | rerun | 4/12 | 24.1 | 2.0 | 2 | 4/4 | 0 / 2 | 95 s |
| | C0 | 4/12 | 23.9 | 2.0 | 3 | 4/4 | 0 / 3 | 111 s |
| | C1 | 7/12 | 28.5 | 3.08 | 0 | 4/4 | 0 / 0 | 79 s |
| | C2 | 6/12 | 26.8 | 2.92 | 1 | 3/4 | 1 / 1 | 106 s |
| | **C3** | **10/12** | 28.8 | 2.67 | **0** | 6/6 | 0 / 1 | 93 s |

**Polish: no variant reached the word target.** The reason is visible in the text. Qwen does write
the sentences it is asked for: 4.6 to 5.9 sentences a beat in C1–C3. But its Polish sentences,
dialogue included, average 5–6 words, not the 13 words a sentence that `SENTENCE_WORDS` assumes.
So "5 sentences" yields about 30 words.

- C2 halved the copying (5 beats against 8–10), but the narration still opens with a paraphrase of
  the summary. The summaries are themselves two Polish narration sentences, so copying them is
  the easy way.
- C2 is not richer. It adds similes ("Deszcz uderza w zieloną kurtkę jak tysiąc małych kamieni")
  and new errors ("oślepia Ola"). It pads by giving Ola two lines in a row instead of a reply:
  "ola: To tylko huk, prawda? Nie boimy się!" / "ola: Musimy być silni jak góry!".
- C3 costs 15 s more for no gain on the Polish book.
- No variant mentioned beats or ids in the text. The rerun's one leak ("w beatcie b3") did not
  recur, but C0 had none either, so one sample proves little.

**Comic: C3 is clearly better.** It hit the target 10/12 against 4/12, with no copying and 2.7
lines a beat. It was also faster than C0 (93 s against 111 s), because fewer beats were sent back.
The text is richer, not padded. The voices are sharper:

> leo: Statistically improbable, Maya. But possible.
> mr-harlow: Old debts don't rot, boy. Not in this town.
> leo: Wait. He wasn't angry. He was scared.

C1 got more lines but padded them into clipped one-liners: "maya: Third time tonight!" / "leo:
It's not random." / "maya: It's a glitch." / "leo: Or someone inside."

### Recommendations

**(a) A Polish fix pass: yes, with the story model itself (Qwen3.5), not Bielik.**

- Qwen's pass in JSON mode fixed every error in the part tested.
- It keeps lines and speakers, and costs about 4 s a beat (about 50 s for a 12-page book) with no
  model swap.
- Bielik's pass is valid and safe but timid: it fixed 6 of 17 errors, missed the meta leak and the
  gender agreement, and costs 95 s plus a swap of a model that runs partly on the CPU.
- Use the same check as here: same ids, speakers and line counts, and length within ±15%. Fall
  back to the original part if the check fails.
- The pass does not make the Polish clean. A human read-through is still needed.
- Add a cheap code check, whatever the pass: text that mentions "beat"/"b\d+" or an English sound
  word in a Polish book is sent back.

**(b) Bielik cannot come back through a schema with this engine.** Every grammar (`"json"` or a
schema) gets 400 "Failed to initialize samplers". Revisit only with a newer engine release.

**(c) Prompt variant:**

- **Comics:** adopt **C3**: parts of 2 beats, the "what happens (do not copy…)" label, the
  "never mention beats" rule, and "at least 3 lines when two or more speakers are in the beat".
- **Picture books:** adopt the **C2** label and rule, and keep parts of 4. They halve the copying
  and cost nothing.
- **Do not** adopt "at least N sentences" as the fix for Polish length. The model already writes
  N sentences; they are short.

Also for the Polish book:

- Count sentences of narration only, or set `SENTENCE_WORDS` per language (about 6 for Qwen's
  Polish with dialogue), or lower the picture-book targets.
- Consider writing the outline's beat summaries in English, as planning notes the writer cannot
  paste into the Polish text. That was not tried.
