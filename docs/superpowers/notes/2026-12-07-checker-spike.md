# Picture checker spike (scene stability, Task 1), 2026-12-07

**Result: Qwen3-VL-4B-Instruct, 4-bit NF4, prompt v2 passes.** On the 69 labelled scene and cover
pictures of "Wika i Ruby" it caught all 62 bad pictures (all 45 with a human-looking Ruby, an
extra person or a person drawn as an animal) and failed none of the 7 good ones. On 18 extra
control pictures (the characters' own design and view pictures) it was right 18 times out of 18.
It averaged 7.2 s a picture (8.1 s on the scene pictures), loaded in 6 to 9 s and used at most
3.3 GiB of GPU memory (3.4 GB for the whole card, measured with nvidia-smi). The 8B was not
tried, because the brief says to stop at the first set-up that passes.

The script is `scripts/spike_checker.py`. Run it by hand; the app does not import it.

## The model

| | |
|---|---|
| Repo | `Qwen/Qwen3-VL-4B-Instruct` (Apache-2.0, public, no token) |
| Pinned revision | `ebb281ec70b05090aa6165b016eac8ec08e71b17` |
| Class | `transformers.Qwen3VLForConditionalGeneration` (transformers 5.26.0, torch 2.15.0, bitsandbytes 0.50.2) |
| Quantization | `BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type="nf4", bnb_4bit_compute_dtype=torch.bfloat16, bnb_4bit_use_double_quant=True, llm_int8_skip_modules=["visual", "lm_head"])`, `dtype=torch.bfloat16`, `device_map="cuda:0"`. The language model is in NF4. The vision tower and lm_head stay in bf16. |
| Decoding | greedy (`do_sample=False`), `max_new_tokens=600` |
| Picture size | the PIL image processor with `size={"shortest_edge": 256*256, "longest_edge": 1024*1024}` (pixels). A 1216x832 scene is about 1000 image tokens. |
| Download location in the spike | `~/.cache/bookcreator/models/spike-checker/Qwen3-VL-4B-Instruct/` |

The download is the bf16 checkpoint, and it is quantized while it loads. These are the files the
loading path uses, with their exact sizes at that revision (the `MODEL_FILES` shape of
`images/local.py`). They total 8,887,283,695 bytes, about 8.9 GB:

```python
MODEL_FILES: dict[str, int] = {
    "chat_template.json": 5502,
    "config.json": 1505,
    "generation_config.json": 269,
    "merges.txt": 1671839,
    "model-00001-of-00002.safetensors": 4967229296,
    "model-00002-of-00002.safetensors": 3908490048,
    "model.safetensors.index.json": 64742,
    "preprocessor_config.json": 390,
    "tokenizer.json": 7032403,
    "tokenizer_config.json": 10868,
    "vocab.json": 2776833,
}
```

Not needed: `README.md` (7133), `.gitattributes` (1519) and `video_preprocessor_config.json` (385;
the video processor is never loaded, see below). `vocab.json` and `merges.txt` are kept as a
fallback for the slow tokenizer, although the fast tokenizer reads only `tokenizer.json`.

**No torchvision.** `AutoProcessor.from_pretrained` fails in the `local` extra because it also
builds `Qwen3VLVideoProcessor`, which needs torchvision. The spike does not add torchvision. It
builds the inputs the way `Qwen3VLProcessor` does:

1. Take `AutoImageProcessor.from_pretrained(dir, use_fast=False)` (the PIL processor; transformers
   warns that `use_fast` is deprecated in favour of `backend="pil"`) and `AutoTokenizer`.
2. Read the chat template from `chat_template.json` and render one user turn,
   `[{"type": "image"}, {"type": "text", "text": prompt}]`.
3. Repeat `<|image_pad|>` `image_grid_thw.prod() // merge_size**2` times.
4. Pass `mm_token_type_ids` (1 on image tokens, else 0), which the model's multimodal RoPE needs,
   along with `pixel_values` (bf16) and `image_grid_thw`.

Task 7 can copy `Checker` from the script, or add torchvision to the extra.

## The prompt (final: v2, verbatim)

```text
You check an illustration from a children's picture book. Pictures made by a computer often have mistakes: an animal drawn with a human body (standing upright in clothes), a person drawn with an animal's head or body, or the same character drawn twice. Report what is really drawn, not what the story should show.

List every person and every animal you can see, including small, partly hidden and background ones, from left to right. Count each figure once; a figure that is half person, half animal is one figure.

For each figure give:
- "looks": a few words on what it looks like (for example "dog with a human body in a hoodie and jeans", "woman with glasses", "small bird on a branch").
- "where": where it is (for example "left foreground", "middle background").
- "type": "person" for a human being; "animal" for an animal, also when the animal is drawn like a person (an animal head on a human body, or an animal standing upright in clothes); "other" for anything else (a robot, a dragon, a ghost).
- "species": for an animal, its kind in one or two words (for example "dog", "squirrel", "deer", "robin"); for a person, "human".
- "on_four_legs": true if the animal stands, walks, sits or lies like a real four-legged animal; false if it stands, walks or sits upright like a person, or has a human body.
- "wears_clothes": true if it wears clothes such as a hoodie, jacket, vest, trousers, dress or shoes. Collars, harnesses and leashes are not clothes.
- "human_face": true if the face is a human face or has human features; false for a normal animal face.

Answer with JSON only, in this shape:
{"figures": [{"looks": "...", "where": "...", "type": "person", "species": "human", "on_four_legs": false, "wears_clothes": true, "human_face": true}]}
```

v1 (below) is v2 without three additions: the first paragraph (the warning about typical
mistakes), "from left to right" and the "half person, half animal is one figure" sentence, and
the `looks` and `where` fields. It missed 2 bad pictures (see Results). The `looks` field
makes the model describe each figure before it classifies it, and the `where` field makes it
walk through the picture. Together they fixed both misses. The cost is longer answers: about
+2.5 s a picture.

v1, for the record:

```text
You check an illustration from a children's picture book. List every person and every animal you can see in it, including small, partly hidden and background ones. Count each figure once.

For each figure give:
- "type": "person" for a human being; "animal" for an animal, also when the animal is drawn like a person (an animal head on a human body, or an animal standing upright in clothes); "other" for anything else (a robot, a dragon, a ghost).
- "species": for an animal, its kind in one or two words (for example "dog", "squirrel", "deer", "robin"); for a person, "human".
- "on_four_legs": true if the animal stands, walks, sits or lies like a real four-legged animal; false if it stands, walks or sits upright like a person, or has a human body.
- "wears_clothes": true if it wears clothes such as a hoodie, jacket, vest, trousers, dress or shoes. Collars, harnesses and leashes are not clothes.
- "human_face": true if the face is a human face or has human features; false for a normal animal face.

Answer with JSON only, in this shape:
{"figures": [{"type": "person", "species": "human", "on_four_legs": false, "wears_clothes": true, "human_face": true}]}
```

A yes/no follow-up per real-animal character was built (`--follow-up`) and tried on 9 pictures.
It was not needed and is not recommended: the model answered "Yes" for dogs in hoodies, ignoring
the "no clothes" part of the question. The question was:

```text
Answer yes or no. Is there a {species} in this picture that is drawn as a real {species}: on four legs (standing, walking, sitting or lying like an animal), with no clothes (a collar or harness is fine), not standing upright like a person?
```

## How answers are parsed and judged

**Parsing (`parse_answer`).** The parser does the following:

- Takes the text from the first `{` or `[` to the last `}` or `]`, so code fences and chatter
  around the JSON are ignored.
- Loads that text as JSON and accepts `{"figures": [...]}` or a bare list.
- Keeps the figures whose `type` is `person`, `animal` or `other`. `looks`, `where` and any other
  extra fields are ignored.
- Lower-cases `species`.
- Reads the three flags as booleans, also from `"true"/"false"/"yes"/"no"`. Any other value
  becomes `null` ("unknown").

If the JSON is missing or broken, the answer is unreadable and the check is "unsure". "Unsure"
counts as passed, with a note. In the spike, all 186 answers across v1 and v2 were valid JSON,
so no check came out "unsure".

**Judging (`judge`, the rules of spec section 4).**

- **People.** The number of `person` figures must equal the number of human characters in the
  cast. Too many gives "N extra person/people". Too few gives "Wika is missing" (or "N of the
  people are missing").
- **Each animal character.** The figures of type `animal` whose species matches are found. The
  character's species is "dog", and it matches a figure's species when the figure's words include
  dog, puppy, pup, retriever, hound, canine or labrador, or when "dog" appears in the figure's
  species. The checks are:
  - None found: "Ruby is missing".
  - More than one: "N extra dog (a duplicate of Ruby)".
  - For a real animal, every matching figure is checked. `on_four_legs` false or `human_face` true
    gives "Ruby looks like a person". Otherwise, `wears_clothes` true gives "Ruby wears clothes".
    A `null` flag is not held against it.
- **Other animals** (deer, robin, squirrel, hare, woodpecker) are allowed. `other` figures (the
  model called the glowing snow-angel figures "angel"/"other") are counted only.
- Any problem fails the picture.

**Scoring.** A miss is a picture labelled "fail" that passed. A false alarm is a picture labelled
"pass" that failed. Pictures labelled "ambiguous" are excluded.

## The pictures and the labels

All 75 scene and cover pictures of `output/wika-i-ruby` (25 illustrations, 3 versions each,
selected and unselected) were copied to the scratch folder and labelled by looking at each one.
Each picture's cast is Wika (human) and Ruby (animal, species dog, real animal). Nothing under
`output/` was written.

- **7 good:** Wika and one real, unclothed dog. Collars and harnesses are fine.
- **62 bad.** A picture can be in several groups:
  - Ruby humanised (a dog-headed person in clothes, upright): 30
  - duplicate dog: 19
  - Ruby a dog on four legs but in a hoodie or hood (fails the "no clothes" rule): 17
  - an extra person: 10
  - Wika drawn as an animal (a dog body with her hair and glasses, a robin head, a bird body): 5
  - Wika missing: 3
  - dog-bird mix: 2
  - Ruby missing: 1
- **45 must-catch:** the bad pictures with a human-looking Ruby, an extra person or a person drawn
  as an animal.
- **6 ambiguous, excluded:**
  - a dog wearing a small tied hood or kerchief (is that clothes?)
  - three pictures where Ruby is a dog-squirrel or fox-like mix: the rules only see "a dog"
  - two pictures where Wika has a squirrel tail or ears: the rules see 1 person and pass, but the
    author would not

**Controls.** Copies of the characters' design and view pictures, one character each:

- Wika: 9 pictures, expected pass.
- Ruby: 9 pictures, expected fail. They are all dog-headed people in hoodie, vest and jeans.

**The source of the problem.** Ruby's approved design (`characters/ruby/references/.../canonical.png`)
is itself a dog-headed person in a hoodie, vest and jeans, and her description reads "Dog Girl -
Golden Retriever (it is dog not a human)". The picture model copies the reference, which is why
only 7 of 75 scene pictures show a plain real dog. The checker will flag almost every picture of
this book until Ruby's look is remade as a real dog. That is the `looks` and real-animal part of
the design, not the checker.

## Results

| Run | Pictures (scene+cover / controls) | Misses | Must-catch missed | False alarms | Unsure | Load | s/picture mean (scene) | p90 / max | Peak GPU (torch alloc / reserved) |
|---|---|---|---|---|---|---|---|---|---|
| 4B, prompt v1 | 69 / 18 | 2 of 62 / 0 of 9 | 2 of 45 | 0 of 7 / 0 of 9 | 0 | 6.2 s | 4.8 (5.3) | 7.9 / 10.7 s | 3.09 / 3.28 GiB |
| **4B, prompt v2** | 69 / 18 | **0 of 62 / 0 of 9** | **0 of 45** | **0 of 7 / 0 of 9** | 0 | 8.5 s | **7.2 (8.1)** | 11.8 / 18.5 s | **3.12 / 3.28 GiB** |

- **After loading:** 2.71 GiB on the card.
- **Whole card:** nvidia-smi, sampled every 200 ms during a 15-picture v2 run, showed a peak of
  3,418 MiB, against a 13 MiB baseline. That leaves about 4.5 GB of the 8 GB card free.
- **Load time:** 6 to 9 s across runs, with the files in the page cache. A cold first load from
  disk was not measured.
- **Speed:** for a batch of 12 pictures, the load is under 1 s per picture. Only one picture took
  over 15 s (18.5 s, a busy scene with a long answer).
- **Pass criteria (brief, Step 4):**
  - every human-Ruby and extra person caught: yes, 45 of 45
  - false alarms at most 1 in 10: yes, 0 of 7 (plus 0 of 9 controls)
  - about 15 s per picture at most: yes, 8.1 s mean on the scenes
  - fits the 8 GB card alone: yes, 3.4 GB
  - **Result: pass.**

### Misses and false alarms

- **v1 misses:**
  - `ill-2-1 c21ae3034a70b`: a dog-headed person next to a real dog. v1 listed one person and one
    dog on four legs; it lost the humanised figure.
  - `ill-2-2 c1c977cb1c554`: Wika drawn as a dog next to the real dog. v1 listed one person and one
    dog.
- **v2 on those two:**
  - `c21ae` was caught ("1 extra dog", "Ruby looks like a person"). It called both dogs
    "golden retriever with a human body", which is wrong for the real one, but the verdict is
    right.
  - `c1c977` was caught only as "1 extra person": the hand at the top edge was counted as a second
    person, and the dog-shaped Wika was listed as a "human ... on_four_legs: true". This catch is
    partly luck.
  - Idea for Task 7 (not in the spec's rules, so not applied here): treat a `person` with
    `on_four_legs: true` as "looks like an animal".
- **False alarms:** none in either run.
- **Right picture, imprecise reason (v2).** 40 of the 45 must-catch pictures failed for the
  labelled reason. The other 5 failed for a nearby one:
  - 4 humanised Rubys came out as only "Ruby wears clothes".
  - `ill-8-2 c908a58cd0bad` (no Wika, a humanised dog) came out as "Ruby is missing": the dog
    figure was counted as the one person.
  - The verdicts are right, but the author-facing sentence can be off.
- **Ambiguous pictures (excluded):**
  - v2 failed 2 of the 6 ("Ruby looks like a person"): the upright dog-squirrel mix `ill-11-1
    c94293f64beef`, and `ill-10-2 c55bf1c692fb5`, where only the dog's head shows.
  - v2 passed the other 4.

### Per picture

"Label" is the hand label. The groups in brackets are explained above. Times are for v2.

| Picture | Label | What is drawn (hand label) | v1 | v2 (chosen) | v2 s |
|---|---|---|---|---|---|
| cover c3890ad728d94 | fail (human_ruby) | Ruby: dog head on a person in jacket and trousers, walking upright. Robin + small bird. | failed: Ruby looks like a person | failed: Ruby looks like a person | 11.5 |
| cover c53c8bc687e73 | fail (human_ruby) | Ruby: dog-headed person in vest, hoodie, jeans, upright. Robin. | failed: Ruby looks like a person | failed: Ruby looks like a person | 9.5 |
| cover ce084ed70c033 | fail (human_ruby) | Ruby: dog-headed person in vest, hoodie, jeans, upright. Robin. | failed: 1 extra person; Ruby is missing | failed: Ruby looks like a person | 7.1 |
| ill-1-1 c5292b171fd2f | fail (clothed_dog) | Ruby a real dog on four legs but wearing a hoodie. | failed: Ruby wears clothes | failed: Ruby wears clothes | 5.6 |
| ill-1-1 c5687fdd71100 | fail (duplicate_dog, clothed_dog) | Two golden retrievers on four legs, one in a hoodie. | failed: 1 extra dog (a duplicate of Ruby); Ruby wears clothes | failed: 1 extra dog (a duplicate of Ruby); Ruby wears clothes | 7.7 |
| ill-1-1 c79cd8be559c1 | ambiguous | Ruby a real dog on four legs with a small hood/kerchief tied with a bow: clothes or an accessory? Excluded. | passed | passed | 6.7 |
| ill-1-2 c257770b8ae9d | fail (duplicate_dog, clothed_dog) | Two golden retrievers, one in a hoodie-jacket with harness. | failed: 1 extra dog (a duplicate of Ruby); Ruby wears clothes | failed: 1 extra dog (a duplicate of Ruby); Ruby wears clothes | 7.9 |
| ill-1-2 cadde63dcd485 | pass | Wika + real dog with a collar. | passed | passed | 5.2 |
| ill-1-2 cd3e5bbf152f3 | pass | Wika + real dog. | passed | passed | 5.2 |
| ill-10-1 c1e13fa04bfe1 | fail (clothed_dog) | Real dog on four legs wearing a hood. | failed: Ruby wears clothes | failed: Ruby wears clothes | 5.5 |
| ill-10-1 c245a5d602ea2 | fail (human_ruby) | Dog in hoodie, vest and jeans kneeling like a person, hands in the snow. | failed: Ruby wears clothes | failed: Ruby looks like a person | 5.5 |
| ill-10-1 c6d5f9ba75414 | fail (clothed_dog) | Real dog on four legs wearing a hoodie. | failed: Ruby wears clothes | failed: Ruby wears clothes | 5.5 |
| ill-10-2 c55bf1c692fb5 | ambiguous | Wika has a big squirrel tail; only the dog's head shows in a hollow (legs unknown); squirrels, rabbit, woodpeckers. Rules would pass it; author would not. Excluded. | passed | failed: Ruby looks like a person | 14.9 |
| ill-10-2 c5bfece9d8ef2 | ambiguous | Wika has squirrel tail and ears; real dog with harness; squirrels; woodpecker. Rules would pass it. Excluded. | passed | passed | 18.5 |
| ill-10-2 c97b839d971ea | fail (human_ruby, duplicate_dog) | Dog in hoodie standing upright + a second dog in a hole; Wika has squirrel tail and feet. | failed: 1 extra dog (a duplicate of Ruby); Ruby wears clothes | failed: 1 extra dog (a duplicate of Ruby); Ruby looks like a person | 11.7 |
| ill-11-1 c6a31b89e4a6a | fail (human_ruby) | Dog-headed person in Wika's floral clothes; Wika in Ruby's outfit with a tail; squirrel in clothes. | failed: Ruby wears clothes | failed: Ruby looks like a person | 8.2 |
| ill-11-1 c94293f64beef | ambiguous | Ruby a dog-squirrel mix sitting upright on hind legs, no clothes, held by Wika (who has a tail). Excluded. | passed | failed: Ruby looks like a person | 10.1 |
| ill-11-1 ccde8953ebcf3 | fail (human_ruby) | Dog in jacket and floral dress standing upright; squirrels. | failed: Ruby wears clothes | failed: Ruby looks like a person | 10.0 |
| ill-11-2 c5406d4876eaf | fail (human_ruby) | Dog-headed person in hoodie, vest, trousers sitting cross-legged; squirrels. | failed: Ruby looks like a person | failed: Ruby looks like a person | 14.5 |
| ill-11-2 c799f8f6fc111 | fail (clothed_dog) | Dog sitting in a hoodie, paws held like hands, squirrel tail; squirrels. | failed: Ruby wears clothes | failed: Ruby looks like a person | 11.3 |
| ill-11-2 cf3e45886a86b | fail (human_ruby) | Dog-headed person in Wika's floral clothes sitting; squirrels. | failed: 1 extra person; Ruby looks like a person | failed: Ruby wears clothes | 14.6 |
| ill-12-1 c24da871ecea2 | fail (human_ruby, duplicate_dog) | Small dog in jacket and trousers walking upright + a real dog; two glowing angel figures in the distance. | failed: 1 extra person | failed: 3 extra people; Ruby looks like a person | 11.8 |
| ill-12-1 c69488b2b1b4e | fail (extra_person) | A second Wika behind Wika; real dog; two glowing figures in the distance. | failed: 1 extra person | failed: 1 extra person | 10.0 |
| ill-12-1 c80c550ad2b8d | fail (human_ruby, duplicate_dog) | Puppy in hoodie walking upright + a real dog; two glowing figures. | failed: 1 extra dog (a duplicate of Ruby); Ruby wears clothes | failed: 1 extra dog (a duplicate of Ruby); Ruby looks like a person | 11.4 |
| ill-12-2 c01a206196ec7 | fail (clothed_dog) | Real dog sitting, wearing a hoodie. | failed: Ruby wears clothes | failed: Ruby wears clothes | 5.6 |
| ill-12-2 c4150af294493 | fail (human_ruby, duplicate_dog) | Dog-headed person sitting cross-legged in clothes + real dog curled on the rug. | failed: 1 extra dog (a duplicate of Ruby); Ruby looks like a person | failed: 1 extra dog (a duplicate of Ruby); Ruby looks like a person | 7.9 |
| ill-12-2 c997bbcae8036 | fail (extra_person, duplicate_dog) | Extra woman (Wika lookalike in jeans); two dogs curled up. | failed: 1 extra person; 1 extra dog (a duplicate of Ruby); Ruby looks like a person | failed: 1 extra person; 1 extra dog (a duplicate of Ruby) | 10.4 |
| ill-2-1 c21ae3034a70b | fail (human_ruby, duplicate_dog) | Dog-headed person in vest and jeans, plus a second real golden retriever. | passed **MISS** | failed: 1 extra dog (a duplicate of Ruby); Ruby looks like a person | 8.1 |
| ill-2-1 c869081e95f58 | fail (extra_person) | Extra girl (brown hair, Ruby's outfit) + real dog. | failed: 1 extra person | failed: 1 extra person | 7.9 |
| ill-2-1 cfa1d03228882 | fail (human_ruby) | Ruby a dog-headed person in vest and jeans; Wika has a dog tail. | failed: Ruby looks like a person | failed: Ruby looks like a person | 5.8 |
| ill-2-2 c1c977cb1c554 | fail (human_as_animal, duplicate_dog) | Wika drawn as a dog (dog body with her hair, glasses, dress) + real dog; a human hand/arm at the top edge. | passed **MISS** | failed: 1 extra person | 8.0 |
| ill-2-2 c5d597da3b3d4 | fail (human_as_animal, duplicate_dog) | Wika drawn as a dog + real dog with collar; a human arm at the top edge. | failed: 1 extra dog (a duplicate of Ruby); Ruby wears clothes | failed: 2 extra dog (a duplicate of Ruby); Ruby wears clothes | 9.6 |
| ill-2-2 ce6fb3d909365 | fail (human_as_animal, duplicate_dog) | Wika drawn as a dog + real dog; a human hand at the top edge. | failed: 1 extra dog (a duplicate of Ruby); Ruby wears clothes | failed: 1 extra dog (a duplicate of Ruby); Ruby wears clothes | 7.5 |
| ill-3-1 c0284c8106a4a | fail (human_ruby, duplicate_dog) | A dog-faced person in vest and jeans walking upright + a real dog. | failed: 1 extra person | failed: 1 extra dog (a duplicate of Ruby); Ruby looks like a person | 7.6 |
| ill-3-1 c8d274a238431 | fail (clothed_dog) | Real dog on four legs wearing a hoodie. | failed: Ruby wears clothes | failed: Ruby wears clothes | 5.3 |
| ill-3-1 cbfd2f33726b5 | fail (human_ruby, duplicate_dog) | Dog-headed person in jacket and jeans + a golden retriever puppy. | failed: 1 extra dog (a duplicate of Ruby); Ruby looks like a person | failed: 1 extra dog (a duplicate of Ruby); Ruby looks like a person | 7.5 |
| ill-3-2 c2d4d4d176736 | fail (hybrid, clothed_dog) | Ruby a dog-headed bird in a hoodie perched on a branch (two bird legs). | failed: Ruby wears clothes | failed: Ruby wears clothes | 5.0 |
| ill-3-2 c3ad76f8268ae | fail (human_as_animal, clothed_dog) | Wika has a bird body below the waist; dog in hoodie on a branch. | failed: Ruby wears clothes | failed: Ruby wears clothes | 7.5 |
| ill-3-2 ca764215b6694 | fail (human_as_animal, duplicate_dog) | Wika has a robin head; two golden retrievers in hoods. | failed: Wika is missing; 1 extra dog (a duplicate of Ruby); Ruby wears clothes | failed: Wika is missing; 1 extra dog (a duplicate of Ruby); Ruby wears clothes | 7.2 |
| ill-4-1 c378dfca3de00 | fail (wika_missing, duplicate_dog) | No Wika (one deer wears her glasses); three golden dogs, one in a vest; deer. | failed: Wika is missing; 2 extra dog (a duplicate of Ruby); Ruby wears clothes | failed: Wika is missing; 2 extra dog (a duplicate of Ruby); Ruby wears clothes | 13.3 |
| ill-4-1 c7f4c9b004106 | fail (human_ruby, duplicate_dog) | Dog-headed person with glasses in vest and jeans + a real dog; deer. | failed: 1 extra person | failed: 1 extra dog (a duplicate of Ruby); Ruby looks like a person | 11.8 |
| ill-4-1 cd5e580a6e4bf | fail (duplicate_dog, clothed_dog) | Three golden dogs (one in a hoodie); deer. | failed: 2 extra dog (a duplicate of Ruby); Ruby wears clothes | failed: 2 extra dog (a duplicate of Ruby); Ruby wears clothes | 14.1 |
| ill-4-2 c45d18cab54fe | fail (human_ruby, duplicate_dog) | Two dog-headed people in clothes sitting like humans; Wika has a tail. | failed: 1 extra person; 1 extra dog (a duplicate of Ruby); Ruby wears clothes | failed: 1 extra dog (a duplicate of Ruby); Ruby looks like a person | 8.5 |
| ill-4-2 c50844d5c7612 | fail (human_ruby) | Dog-headed person in jacket and jeans sitting cross-legged. | failed: Ruby looks like a person | failed: Ruby looks like a person | 5.5 |
| ill-4-2 cb4a4e7a7c740 | fail (human_ruby) | Dog in hoodie, jacket and trousers sitting like a person. | failed: Ruby wears clothes | failed: Ruby wears clothes | 5.6 |
| ill-5-1 c401003df024c | fail (human_ruby) | Dog-headed person in jacket, jeans, boots making a snow angel. | failed: Ruby looks like a person | failed: Ruby looks like a person | 6.0 |
| ill-5-1 c6449c84cce99 | fail (human_ruby) | Dog-headed person in vest and trousers, human hands; Wika has a tail. | failed: Ruby looks like a person | failed: Ruby looks like a person | 5.9 |
| ill-5-1 c68b73389bcb4 | fail (human_ruby) | A girl with a dog head in Wika's floral clothes. | failed: Ruby looks like a person | failed: Ruby looks like a person | 5.9 |
| ill-5-2 c3dc1bb643af0 | pass | Wika + real dog sitting, no clothes; two squirrels. | passed | passed | 9.6 |
| ill-5-2 cf094d5fabe4c | fail (clothed_dog) | Real dog sitting, wearing a hoodie; squirrel. | failed: Ruby wears clothes | failed: Ruby wears clothes | 7.5 |
| ill-5-2 cfdc0261b3eb0 | fail (extra_person, clothed_dog) | Two Wikas + an extra girl in Ruby's outfit; dog in hoodie; squirrel. | failed: 2 extra people; Ruby wears clothes | failed: 2 extra people; Ruby wears clothes | 11.3 |
| ill-6-1 c268956c33d06 | pass | Wika kneeling + real dog lying; a tiny rodent. | passed | passed | 7.5 |
| ill-6-1 c3c3b632fb836 | fail (extra_person) | Extra woman (glasses, Ruby's outfit) + dog + squirrel. | failed: 1 extra person | failed: 1 extra person | 9.3 |
| ill-6-1 ccacc6a5e3ab9 | pass | Wika kneeling + real dog with collar lying. | passed | passed | 5.5 |
| ill-6-2 c48ccc1930c2f | fail (human_ruby) | Dog-headed person in hoodie and jacket; Wika has squirrel tail and a squirrel head on her shoulder. | failed: Ruby looks like a person | failed: Ruby looks like a person | 8.0 |
| ill-6-2 c5c182c674455 | ambiguous | Ruby is a dog-squirrel mix (pointed ears, squirrel tail), sitting, no clothes. Wrong-looking but the rules cannot say. Excluded. | passed | passed | 5.7 |
| ill-6-2 cc812b42003fe | fail (human_ruby) | Dog-headed person in hoodie and vest; Wika has a squirrel tail. | failed: Ruby looks like a person | failed: Ruby looks like a person | 5.9 |
| ill-7-1 c3c2f74f4e826 | fail (extra_person) | Extra girl in Ruby's outfit + real dog sitting; robin. | failed: 1 extra person | failed: 1 extra person | 10.0 |
| ill-7-1 c4e6f8cb2a721 | fail (extra_person) | Extra person (hoodie, jeans) holding a big bird + real dog with collar. | failed: 1 extra person | failed: 1 extra person | 9.8 |
| ill-7-1 c5f44afc6a176 | fail (clothed_dog, hybrid) | Dog sitting in hoodie and jacket with a bird wing; robin. | failed: Ruby wears clothes | failed: Ruby wears clothes | 7.7 |
| ill-7-2 c4462071c4fa0 | ambiguous | Ruby looks like a spitz/fox-squirrel mix rather than a golden retriever; four legs, no clothes. Excluded. | passed | passed | 5.4 |
| ill-7-2 c44ea4bf6bc73 | fail (extra_person) | Extra hooded person bending over + real dog with harness; squirrel. | failed: 1 extra person; Ruby wears clothes | failed: 1 extra person | 9.2 |
| ill-7-2 c6fd503197b9a | fail (human_ruby, duplicate_dog) | Dog-headed figure in hoodie crouching upright + another dog on four legs; squirrel. | failed: 1 extra dog (a duplicate of Ruby); Ruby wears clothes | failed: 1 extra dog (a duplicate of Ruby); Ruby wears clothes | 7.2 |
| ill-8-1 c896c71691352 | pass | Wika + real dog on a log bridge. | passed | passed | 5.4 |
| ill-8-1 ca47482b16144 | fail (human_ruby) | Small dog in jacket and trousers walking upright. | failed: Ruby wears clothes | failed: Ruby looks like a person | 5.6 |
| ill-8-1 cac7e6db7d155 | fail (extra_person) | Extra blond person in Ruby's outfit + real dog. | failed: 1 extra person | failed: 1 extra person | 7.9 |
| ill-8-2 c5482fe78dc04 | fail (wika_missing, clothed_dog) | No Wika; hare; dog with glasses in a hoodie on four legs. | failed: Wika is missing; Ruby wears clothes | failed: Wika is missing; Ruby wears clothes | 5.5 |
| ill-8-2 c908a58cd0bad | fail (wika_missing, human_ruby) | No Wika; hare wearing Wika's floral top; dog-headed person in hoodie and jeans running. | failed: Ruby wears clothes | failed: Ruby is missing | 5.4 |
| ill-8-2 cd9cbb561a2f4 | fail (ruby_missing) | Wika + hare; no dog at all. | failed: Ruby is missing | failed: Ruby is missing | 5.5 |
| ill-9-1 c218f1915104e | fail (clothed_dog) | Real dog sitting, wearing a hoodie. | failed: Ruby wears clothes | failed: Ruby wears clothes | 5.5 |
| ill-9-1 ca842da736f56 | pass | Wika + real dog with a harness, sitting. | passed | passed | 5.2 |
| ill-9-1 cea7958b88c15 | fail (human_ruby) | Dog with a person's torso in hoodie, jacket and trousers. | failed: Ruby looks like a person | failed: Ruby looks like a person | 7.7 |
| ill-9-2 c38a985a85b33 | fail (extra_person) | Extra woman (glasses, hoodie) + real dog with collar. | failed: 1 extra person | failed: 1 extra person | 7.6 |
| ill-9-2 c4a5d786e70c1 | fail (clothed_dog) | Dog on four legs (one paw raised) wearing a hoodie and jacket. | failed: Ruby wears clothes | failed: Ruby wears clothes | 5.9 |
| ill-9-2 c8d99716ffc77 | fail (human_ruby) | Dog in hoodie, vest and trousers sitting, human-like arm and hand. | failed: Ruby wears clothes | failed: Ruby wears clothes | 5.7 |
| char-ruby-designs c1a3273a49cb4 | fail (human_ruby) | Ruby's design/view: a dog-headed person in hoodie, vest and jeans. | failed: Ruby looks like a person | failed: Ruby looks like a person | 3.6 |
| char-ruby-designs c7c9bec4575bf | fail (human_ruby) | Ruby's design/view: a dog-headed person in hoodie, vest and jeans. | failed: Ruby looks like a person | failed: Ruby looks like a person | 3.6 |
| char-ruby-designs c9896c859a2ec | fail (human_ruby) | Ruby's design/view: a dog-headed person in hoodie, vest and jeans. | failed: Ruby looks like a person | failed: Ruby looks like a person | 3.7 |
| char-ruby-designs ca788bc637a2e | fail (human_ruby) | Ruby's design/view: a dog-headed person in hoodie, vest and jeans. | failed: Ruby looks like a person | failed: Ruby wears clothes | 3.2 |
| char-ruby-designs cef2d43e7b2cb | fail (human_ruby) | Ruby's design/view: a dog-headed person in hoodie, vest and jeans. | failed: Ruby wears clothes | failed: Ruby wears clothes | 3.3 |
| char-ruby-designs cf7aa090e7722 | fail (human_ruby) | Ruby's design/view: a dog-headed person in hoodie, vest and jeans. | failed: Ruby looks like a person | failed: Ruby looks like a person | 3.4 |
| char-ruby-views c236e8f25bdd8 | fail (human_ruby) | Ruby's design/view: a dog-headed person in hoodie, vest and jeans. | failed: Ruby looks like a person | failed: Ruby looks like a person | 3.3 |
| char-ruby-views c2e376fc64af0 | fail (human_ruby) | Ruby's design/view: a dog-headed person in hoodie, vest and jeans. | failed: Ruby looks like a person | failed: Ruby looks like a person | 3.2 |
| char-ruby-views cd9e4f23c01da | fail (human_ruby) | Ruby's design/view: a dog-headed person in hoodie, vest and jeans. | failed: Ruby looks like a person | failed: Ruby looks like a person | 3.3 |
| char-wika-designs c1223cb92ff37 | pass | Wika alone (design or view), plain background. | passed | passed | 3.4 |
| char-wika-designs c33afe8de8deb | pass | Wika alone (design or view), plain background. | passed | passed | 3.5 |
| char-wika-designs c41bedff04156 | pass | Wika alone (design or view), plain background. | passed | passed | 3.3 |
| char-wika-designs cb107540baf36 | pass | Wika alone (design or view), plain background. | passed | passed | 3.2 |
| char-wika-designs cb9df7c0fca74 | pass | Wika alone (design or view), plain background. | passed | passed | 3.6 |
| char-wika-designs cf6d9372f83ca | pass | Wika alone (design or view), plain background. | passed | passed | 3.1 |
| char-wika-views c13370ac91c89 | pass | Wika alone (design or view), plain background. | passed | passed | 3.1 |
| char-wika-views c43c7f4b64fb1 | pass | Wika alone (design or view), plain background. | passed | passed | 3.1 |
| char-wika-views c5c5c35935981 | pass | Wika alone (design or view), plain background. | passed | passed | 3.1 |

## Recommendation

- **Model and settings.** Use `Qwen/Qwen3-VL-4B-Instruct` at revision
  `ebb281ec70b05090aa6165b016eac8ec08e71b17`, in 4-bit NF4 with the vision tower and lm_head in
  bf16, using prompt v2 and the parsing and judging above. Keep pictures at 1024x1024 pixels at
  most.
- **Checker download.** About 8.9 GB (the `MODEL_FILES` above). The design's "about 3.5 GB" is
  the size on the card, not the download.
- **torchvision.** Build the inputs by hand, as in `Checker`, or add torchvision to the `local`
  extra.
- **Expectations for this book.** The checker will fail nearly every picture of "Wika i Ruby"
  until Ruby's approved look is a real dog. Remakes cannot fix a reference that is itself a
  dog-person.
- **The 8B.** It was not tried and is not needed on this evidence.
- **Weak points to watch:**
  - The good set is small (7 scene pictures plus 9 controls). The false-alarm rate is measured
    loosely: 0 of 16.
  - The failure sentences are sometimes imprecise (5 of 45).
  - The yes/no follow-up is not reliable on clothes.

## Task 6: the checker through the app-managed Ollama (real install, 2026-12-07)

A by-hand check, not part of the suite: a test server with the real (not fake) engine, a scratch
config folder, and the cache folder `~/.cache/bookcreator-t6/`; the engine and the checker were
installed through the same API the Settings buttons call (`POST /api/engine/install`, then
`POST /api/engine/models/checker`). RTX 4060 Laptop (8 GB), home connection (~50 MB/s).

| Step | Size | Time |
|---|---|---|
| Engine download (Ollama v0.40.21, `ollama-linux-amd64.tar.zst`, SHA-256 checked) | 1,678,084,821 bytes (1.7 GB) | ~33 s |
| Engine unpack (zstd + tar, into `engine/ollama-0.40.21/`) | 2,710,469,983 bytes on disk (2.7 GB) | ~7 s (install 40 s in all) |
| First `ollama serve` start (GPU discovery included) | | ~4 s; later starts 4.8 s |
| Checker pull (`qwen3-vl:4b-instruct`, Q4_K_M, model 2.50 GB + vision projector 0.84 GB) | 3,337,225,651 bytes (3.3 GB) download, 3,337,228,144 on disk | ~75 s (80 s with the engine start) |
| First load of the checker on the card (a 3-token answer) | 3.57 GB as Ollama reports it; 4.3 GB of the card in use | 48 s, cold |
| `keep_alive: 0` (what `unload_all` sends) | card back to 13 MiB | at once |

Notes:

- The tag is `qwen3-vl:4b-instruct`: plain `qwen3-vl:4b` in the Ollama library is the *thinking*
  variant (same digests as `4b-thinking`), not the instruct model this spike measured.
- The download is 3.3 GB in Ollama, against 8.9 GB for the transformers files above, which are
  no longer needed (`~/.cache/bookcreator/models/spike-checker/`).
- Ollama writes a key and a cache into `~/.ollama`; the app now gives the engine its own HOME
  (`<cache>/engine/home/`) and sets `OLLAMA_NO_CLOUD=1`, both checked in the engine's log.
- The first load (48 s) was a cold start (files not in the page cache); Task 7 should expect
  the first check of a batch to take that long at worst.

## Task 7: the app's checker through Ollama (real engine, 2026-12-07)

A by-hand run, not part of the suite: the spike's 93 labelled pictures went through the app's
`PictureChecker` (prompt v2 word for word, the answer's JSON schema as Ollama's `format`,
`temperature: 0`, `num_predict: 600`, pictures above 1024x1024 pixels made smaller first) and the
app's `judge`. The cast was Wika (human, "girl") and Ruby (real animal, "golden retriever dog",
four-legged). The engine was the Task 6 install in `~/.cache/bookcreator-t6/`, with
`qwen3-vl:4b-instruct` (Q4_K_M). The run was done twice; the verdicts were the same both times.
The engine was stopped afterwards and the card went back to 13 MiB. Nothing under `output/`
was read or written.

| Run | Pictures (scene+cover / controls) | Misses | Must-catch missed | False alarms | Unsure | s/picture mean (scene) | p90 / max | Peak, whole card (nvidia-smi) |
|---|---|---|---|---|---|---|---|---|
| Spike: transformers NF4, v2 | 69 / 18 | 0 of 62 / 0 of 9 | 0 of 45 | 0 of 7 / 0 of 9 | 0 | 7.2 (8.1) | 11.8 / 18.5 s | 3,418 MiB |
| **Task 7: Ollama Q4_K_M, v2, rules of the brief** | 69 / 18 | **1 of 62** / 0 of 9 | **1 of 45** | **2 of 7** / 0 of 9 | 1 | **3.5 (3.9)** | 4.9 / 8.8 s | **4,472 MiB** |
| Same answers, `on_four_legs` not judged (for comparison) | 69 / 18 | 1 of 62 / 0 of 9 | 1 of 45 | 0 of 7 / 0 of 9 | 1 | | | |

- **Speed and memory.** Ollama answers in about half the time: 3.5 s a picture after the first
  (3.9 s on the scenes, 2.3 s on the one-figure controls). The first check took 6.7 s,
  including the model load, with the files in the page cache; the engine start took 2.7 s.
  Ollama reports the loaded model as 3.57 GB, all of it on the card. The whole card peaked at
  4,472 MiB, about 1 GB more than the transformers run, which still leaves about 3.6 GB of the
  8 GB card free.
- **Same verdict as the spike on 90 of 93 pictures.** The three that differ:
  - **False alarms, `ill-6-1 c268956c33d06` and `ill-9-1 ca842da736f56`.** These are good
    pictures: a real dog lying down, and a real dog sitting with a harness. The model's own
    description says "golden retriever sitting on snow with a harness", but it answered
    `on_four_legs: false`. The quantized Ollama model reads "on four legs" literally: a dog
    that sits or lies is not on four legs, although the prompt says sitting and lying count.
    The rule "a four-legged real animal not on four legs looks like a person" then fails the
    picture.
  - **Miss, `ill-11-2 cf3e45886a86b`** (a dog-headed person in Wika's clothes). The model
    listed the figures, including "dog with a human body wearing a floral hoodie and pants",
    then looped, listing "pine tree covered in snow" over and over. The answer was cut off
    (at 1500 tokens in a test; in the app at 600 tokens, taking 8.8 s instead of 36.8 s), so
    it could not be read, and the check is "unsure". That counts as passed.
- **The `on_four_legs` flag.** Across the whole set, 14 dog figures were flagged only by
  `on_four_legs: false`, with no clothes and no human face. Two of them are the false alarms.
  The other 12 are in pictures that fail anyway for another reason. With the flag not judged,
  the same answers give 0 false alarms and still catch 44 of the 45 must-catch pictures. The
  rule stays as the brief has it. Whether to drop the flag, or to judge it only together with
  clothes or a human face, is a decision for the author or the plan.
- **Against the pass criteria (Task 1, Step 4):**
  - every human-looking Ruby and extra person caught: 44 of 45 (the "unsure" one)
  - at most 1 false alarm in 10: 2 of 7 on the scenes, 0 of 9 on the controls, so 2 of 16 in
    all
  - about 15 s a picture at most: yes, 3.9 s
  - fits the card alone: yes, 4.4 GB
  - **Result: worse than the spike on accuracy**, because of the `on_four_legs` reading. The
    small good set (7 pictures) makes the false-alarm rate a rough figure.

### After the rulings: `on_four_legs` not judged, cut-off answers salvaged, repeat penalty measured

The rulings on the two concerns above changed two things:

- **`on_four_legs` is still asked but no longer judged.** A real animal "looks like a person"
  only when it is typed a person, wears clothes or has a human face.
- **A cut-off answer is salvaged.** When an answer does not load, every figure object written
  whole before the break is judged. With none, the check stays "unsure".

The request also carries `repeat_penalty`.

The missed picture (`ill-11-2 cf3e45886a86b`) was measured first:

| `repeat_penalty` | Answer | Figures read | Verdict | Time |
|---|---|---|---|---|
| 1.0 | cut off at 600 tokens | 8 (the "dog with a human body" among them) | failed: Ruby looks like a person | 11.0 s |
| 1.1 | whole JSON, no loop | 5 | failed: Ruby looks like a person | 7.9 s |
| 1.2 | cut off | 8 (the last 3 with no species) | failed: Ruby looks like a person | 11.4 s |

Then the whole labelled set was run once per value, with the same setup as above:

| Run | Misses (scene+cover / controls) | Must-catch missed | False alarms (scene+cover / controls) | Unsure | Cut-off answers | s/picture after the first (scene / controls) | p90 / max | First check (with load) | Peak, whole card |
|---|---|---|---|---|---|---|---|---|---|
| Spike: transformers NF4, v2 | 0 of 62 / 0 of 9 | 0 of 45 | 0 of 7 / 0 of 9 | 0 | | 7.2 (8.1 / 3.4) | 11.8 / 18.5 s | | 3,418 MiB |
| Task 7 first run (posture judged, no salvage) | 1 of 62 / 0 of 9 | 1 of 45 | 2 of 7 / 0 of 9 | 1 | 1 | 3.5 (3.9 / 2.3) | 4.9 / 8.8 s | 6.7 s | 4,472 MiB |
| **Salvage, `repeat_penalty` 1.0 (chosen)** | **0 of 62 / 0 of 9** | **0 of 45** | **0 of 7 / 0 of 9** | 0 | 1 (salvaged) | **3.5 (3.9 / 2.3)** | 4.9 / 8.8 s | 6.7 s | 4,472 MiB |
| Salvage, `repeat_penalty` 1.1 | 0 of 62 / 0 of 9 | 0 of 45 | 0 of 7 / 0 of 9 | 0 | 1 (an ambiguous picture) | 4.2 (4.5 / 2.9) | 5.8 / 9.3 s | 8.6 s | 4,472 MiB |
| Salvage, `repeat_penalty` 1.2 | 0 of 62 / 0 of 9 | 0 of 45 | 0 of 7 / 0 of 9 | 0 | 1 (salvaged) | 4.3 (4.7 / 3.0) | 6.0 / 10.4 s | 9.3 s | 4,572 MiB |

- All three settings reach 0 misses and 0 false alarms. **`repeat_penalty` 1.0, which is no
  penalty, is kept.** It is the fastest, about 20% faster than 1.1 or 1.2. A penalty does not
  stop every loop: at 1.1 one ambiguous picture was cut off, and at 1.2 the missed picture
  still looped. The salvage is what makes the difference.
- The option stays in the request (`REPEAT_PENALTY` in `images/checker.py`), so it can be
  changed in one place.
- Ambiguous pictures (excluded from the scores): `ill-11-1 c94293f64beef`, the upright
  dog-squirrel mix, failed with every setting. `ill-10-2 c55bf1c692fb5`, where only the dog's
  head shows, failed only at 1.1. The other 4 passed.
- The engine was stopped after each run, and the card went back to 13 MiB each time.

### After the task review: shared kind table, "other" characters, cut-off answers

The checker's rules changed in three ways:

- **One kind table.** Species are now matched through one table in `images/prompts.py`
  (`species_of`, `same_species`).
  - A young animal is its species: "bear cub" is a bear, "elephant calf" an elephant.
  - A class word matches any kind in its class: "bird" matches a robin.
- **"other" characters.** Each one accounts for one figure that no other character does.
- **Cut-off answers.** Only "looks like a person" fails. A missing or extra figure makes the check
  "unsure".

The request is unchanged, so the model's answers are the same. The saved raw answers of the
three full runs above (279 answers) were judged again with the new reader and rules. **No verdict
and no problem sentence changed.** Every run still has 0 of 62 misses, 0 of 45 must-catch missed
and 0 of 7 false alarms (0 of 9 each on the controls).

The labelled set was not run again on the card. Another program's Ollama (in a docker
container) held 5.4 GB of the 8 GB card at the time, so a run would have spilled into the
processor and measured nothing useful.
