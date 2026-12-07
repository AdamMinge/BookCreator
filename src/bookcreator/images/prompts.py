"""Turn a book's characters, style and page plan into image requests.

Character consistency is the top priority: a scene request carries every present character's
approved reference images, labeled by character and role in the prompt, and raises `BookError`
instead of leaving any of them out. Every prompt names each character with what it is (a person,
a golden retriever dog, ...), and a scene or cover says exactly who is in it. Everything is said
as what we want, never as what we do not: the local engine ignores negative wording.
"""

from __future__ import annotations

import math
import re
from collections.abc import Sequence

from bookcreator.core.models import BookSpec, Character, Place
from bookcreator.core.staleness import photo_paths_used, reference_inputs_fingerprint
from bookcreator.core.staleness_view import StalenessView
from bookcreator.core.store import BookError, BookStore, sha256_file
from bookcreator.core.subjects import Subject, find_character, find_place, find_subject
from bookcreator.images.base import Capabilities, ImageRequest, Reference
from bookcreator.images.engine_options import engine_options

NO_TEXT = "Render no text, letters, captions or speech bubbles."

_ROLE_LABELS = {
    "face": "face",
    "body": "full body",
    "three_quarter": "three-quarter view",
    "canonical": "approved design",
    "photo": "photo of the real person",
}
_VIEW_BRIEFS = {
    "face": (
        "a close-up head-and-shoulders portrait, face fills most of the frame, facing the viewer"
    ),
    "body": "the whole body standing, seen from the front, head to toe",
    "three_quarter": "the whole body standing, turned three quarters to the side, head to toe",
}
_FIGURE_RULES = (
    "Draw ONE single figure only, with the full outfit visible, on a plain light grey "
    "background, no scenery. No character sheet, no multiple poses, no turnaround, no extra "
    "views, no props."
)
# A real animal wears nothing, so it has no outfit to show.
_ANIMAL_FIGURE_RULES = _FIGURE_RULES.replace(", with the full outfit visible,", ",")


def aspect_size(aspect: float, provider: str, edge: int = 1024) -> tuple[int, int]:
    """The (width, height) to ask `provider` for a picture of width/height `aspect`.

    A local engine gets about `edge`² pixels (its quality setting decides `edge`)."""
    if provider == "openai":
        if aspect >= 1.2:
            return (1536, 1024)
        if aspect <= 1 / 1.2:
            return (1024, 1536)
        return (1024, 1024)
    # Local engines: about edge x edge pixels, multiples of 64, never extreme.
    aspect = min(max(aspect, 0.5), 2.0)
    width = round(math.sqrt(edge * edge * aspect) / 64) * 64
    height = round(width / aspect / 64) * 64
    return (min(max(width, 512), 2048), min(max(height, 512), 2048))


def _size(spec: BookSpec, aspect: float) -> tuple[int, int]:
    edge = engine_options(spec).get("local", {}).get("size")  # a local engine's quality sets it
    return aspect_size(aspect, _provider(spec), *([edge] if edge else []))


# ------------------------------------------------------- what a character is

_KIND_NOUNS = {"human": "a person", "animal": "an animal"}
# The kinds of animal the app knows, by how a real one's body is drawn: on four legs with paws
# or hooves, a bird, a fish or sea animal, or legless. Each kind lists its other names: breeds,
# young ones, other words ("_" joins a two-word name, which is a name of its own and wins over
# its last word: "golden retriever", "guinea pig"). The picture prompts read the body from it
# (`_BODIES`); the picture checker reads the kind (`species_of`, `same_species`).
_KINDS: dict[str, dict[str, str]] = {
    "paws": {
        "dog": "puppy pup hound retriever terrier poodle labrador spaniel collie shepherd beagle "
        "dachshund husky pug corgi bulldog dalmatian golden_retriever labrador_retriever "
        "german_shepherd border_collie",
        "cat": "kitten kitty",
        "bear": "cub polar_bear grizzly_bear",
        "rabbit": "bunny",
        "rhino": "rhinoceros",
        "hippo": "hippopotamus",
        **dict.fromkeys(
            "fox wolf hare mouse rat hamster squirrel hedgehog chipmunk raccoon badger otter beaver "
            "mole skunk ferret weasel lion tiger leopard cheetah panther elephant panda koala "
            "guinea_pig".split(),
            "",
        ),
    },
    "hooves": {
        "horse": "pony foal",
        "cow": "calf bull ox",
        "sheep": "lamb ram",
        "pig": "piglet",
        "deer": "fawn",
        **dict.fromkeys(
            "donkey mule zebra goat reindeer moose elk camel llama alpaca giraffe unicorn antelope "
            "gazelle buffalo bison".split(),
            "",
        ),
    },
    "bird": {
        "chicken": "chick hen rooster",
        "duck": "duckling",
        "goose": "gosling",
        "gull": "seagull",
        **dict.fromkeys(
            "bird parrot owl robin eagle penguin swan pigeon dove sparrow crow raven magpie "
            "flamingo peacock stork heron hawk falcon budgie canary toucan woodpecker starling "
            "turkey ostrich".split(),
            "",
        ),
    },
    "fish": dict.fromkeys(
        "fish goldfish shark dolphin whale seahorse salmon trout carp koi clownfish".split(), ""
    ),
    "legless": {"snake": "serpent", "worm": "earthworm", "slug": "", "snail": ""},
}
# Every name of a kind -> (its kind, how its body is drawn).
_NAMES: dict[str, tuple[str, str]] = {
    name.replace("_", " "): (kind.replace("_", " "), body)
    for body, kinds in _KINDS.items()
    for kind, others in kinds.items()
    for name in (kind, *others.split())
}
# How a real animal's body is drawn, by a word of what it is. Any other animal gets a line
# without a leg count.
_BODIES: dict[str, str] = {name: body for name, (_, body) in _NAMES.items()}
# Words for a young one: "a bear cub" is a bear. Alone, a young one is its kind in `_KINDS`.
_YOUNG = frozenset("puppy pup kitten cub calf foal lamb piglet chick duckling gosling fawn".split())
# Words for a whole class: a robin is a bird, a goldfish a fish.
_CLASSES = frozenset({"bird", "fish"})
_IRREGULAR = {"mice": "mouse", "geese": "goose", "wolves": "wolf", "calves": "calf", "oxen": "ox"}
# Words that name a person (or a person-like figure), which end a "what it is" phrase well.
_PERSONS = frozenset(
    "person people girl boy woman man child kid baby toddler teenager teen lady gentleman "
    "grandma grandpa grandmother grandfather granny grandad mother mum mom father dad aunt uncle "
    "sister brother daughter son princess prince queen king knight wizard witch pirate fairy "
    "elf student teacher".split()
)
# Colour and pattern words: "black and white", "ginger or tabby" do not end the phrase.
_COLOURS = frozenset(
    "black white brown grey gray golden gold red orange yellow green blue purple pink tan cream "
    "ginger silver beige chestnut tawny tabby spotted striped speckled dappled dark light pale "
    "sandy fawn".split()
)
# Where the "what it is" part of `looks` ends: a punctuation mark, or a word that starts the
# details ("A golden retriever dog | with a soft golden coat"). "and"/"or" (unless between
# colours), a word with a digit and a word in -ing ("holding") end it too; see `what_it_is`.
_WHAT_ENDS = re.compile(
    r"[,.;:!?()\[\]\u2013\u2014]| - |\s(?:with|without|who|that|which|whose|wearing|dressed|in|"
    r"on|of|having|named|called|from|but|about|aged|like|to|for|at|by|plus|while|as|"
    r"near|under|over)\b",
    re.IGNORECASE,
)
# Nouns in -ing, which do not end the "what it is" part as "holding" or "sitting" do.
_ING_NOUNS = frozenset(
    "duckling gosling starling fledgling nestling hatchling yearling sibling darling earthling "
    "king viking halfling changeling dumpling pudding".split()
)
# Leading words that say how old, big or cheerful it is, not what it is.
_NOT_WHAT = frozenset(
    "young younger little small tiny big large huge old older elderly tall short slim slender "
    "thin chubby plump cute sweet happy cheerful friendly playful curious brave shy gentle kind "
    "lively energetic fluffy adorable lovely beautiful pretty".split()
)
_WHAT_WORDS = 4  # at most this many words, the last ones: an English noun phrase ends in its noun


def _article(word: str) -> str:
    return "an" if word[:1].lower() in "aeiou" else "a"


def _last_part(word: str) -> str:
    """The word that counts in a hyphenated one ("red-haired" -> "haired")."""
    return word.rsplit("-", 1)[-1]


def _known(word: str) -> bool:
    return _last_part(word) in _BODIES or _last_part(word) in _PERSONS


def _name(word: str) -> str:
    """`word` as a name in `_NAMES`, made singular if it is not one ("puppies" -> "puppy")."""
    if word in _NAMES:
        return word
    for singular in (
        _IRREGULAR.get(word, ""),
        word[:-3] + "y" if word.endswith("ies") else "",
        word[:-2] if word.endswith("es") else "",
        word[:-1] if word.endswith("s") else "",
    ):
        if singular in _NAMES:
            return singular
    return word


def species_of(text: str) -> str | None:
    """The kind of animal `text` names ("golden retriever dog" -> "dog", "a brown bear cub" ->
    "bear", "elephant calf" -> "elephant", "puppies" -> "dog", "blue bird" -> "bird"), or None
    when it names none ("animal", "glorp", "girl").

    The last kind named wins (the noun comes last), a two-word name over its last word, and a
    word for a young one only when no other kind is named."""
    words = [_name(w) for w in re.findall(r"[a-z]+", text.lower())]
    found: list[tuple[str, bool]] = []  # (kind, named by a young one's word)
    for i, word in enumerate(words):
        pair = f"{words[i - 1]} {word}" if i else ""
        if pair in _NAMES:
            if found and words[i - 1] in _NAMES:
                found.pop()  # "guinea pig", not "guinea" then "pig"
            found.append((_NAMES[pair][0], False))
        elif word in _NAMES:
            found.append((_NAMES[word][0], word in _YOUNG))
    grown = [kind for kind, young in found if not young]
    if grown:
        return grown[-1]
    return found[-1][0] if found else None


def _same_kind(a: str, b: str) -> bool:
    """Two kinds are the same, or one is a class ("bird") that the other belongs to ("robin")."""
    if a == b:
        return True
    return (a in _CLASSES and _BODIES[b] == a) or (b in _CLASSES and _BODIES[a] == b)


def same_species(figure: str, character: str) -> bool:
    """Whether a figure the picture checker saw (its species, "bear", "golden retriever with a
    human body") can be a character of the kind `character` names ("brown bear cub"): the kind
    of the figure's words, or of any one of them, is the character's kind, or a class it belongs
    to ("bird" for a robin, and "robin" for a "blue bird"). False when `character` names no
    kind the app knows."""
    want = species_of(character)
    if want is None:
        return False
    kinds = {species_of(figure), *(species_of(word) for word in re.findall(r"[a-z]+", figure.lower()))}
    return any(kind is not None and _same_kind(kind, want) for kind in kinds)


def _phrase(text: str) -> tuple[str, list[str], bool] | None:
    """(article, words, changed) of the "what it is" phrase at the start of `text`, or None when
    `text` does not start with "a", "an" or "the"."""
    article, _, rest = text.partition(" ")
    article = article.lower()
    if article not in ("a", "an", "the"):
        return None
    head = _WHAT_ENDS.split(rest, maxsplit=1)[0].lower().split()
    words: list[str] = []
    for i, word in enumerate(head):
        ages = word.endswith(("-old", "-aged"))  # "seven-year-old", dropped below
        if any(ch.isdigit() for ch in word) and not ages:
            break  # "A boy aged 7", "A cat 3 years old"
        if words and word.endswith("ing") and word not in _ING_NOUNS:
            break  # "A brown bear holding a honey pot"
        if word in ("and", "or"):
            following = head[i + 1] if i + 1 < len(head) else ""
            if not (words and words[-1] in _COLOURS and following in _COLOURS):
                break  # "A golden retriever dog and Wika's best friend"
        words.append(word)
    kept = list(words)
    while kept and (kept[0] in _NOT_WHAT or kept[0].endswith(("-old", "-aged"))):
        kept.pop(0)
    kept = kept[-_WHAT_WORDS:]
    while kept and kept[0] in ("and", "or"):
        kept.pop(0)  # "black and white spotted cow" -> "white spotted cow", never "and ..."
    return article, kept, kept != words


def _first_known(text: str, kind: str) -> str:
    """The first species (for an animal) or person word (for a human) named anywhere in `text`
    ("golden retriever", "corgi", "girl"; either for any other kind), or ""."""
    species, persons = kind != "human", kind != "animal"
    words = [w.removesuffix("'s") for w in re.findall(r"[a-z]+(?:[-'][a-z]+)*", text.lower())]
    for i, word in enumerate(words):
        pair = f"{word} {words[i + 1]}" if i + 1 < len(words) else ""
        if species and pair in _BODIES:
            return pair
        if (species and word in _BODIES) or (persons and word in _PERSONS):
            return word
    return ""


def what_it_is(character: Character) -> str:
    """A short noun phrase for what `character` is: "a golden retriever dog", "a girl".

    Read from `looks`, which by design starts by saying what it is ("A young golden retriever
    dog with ..."):

    1. an optional leading "<name> is " or "<name>, " is skipped;
    2. if the text starts with "a", "an" or "the", the phrase after it is cut at the first
       punctuation mark, detail or joining word (with, who, that, wearing, in, of, about, aged,
       like, to, ...; "and"/"or" only when not between two colours: "black and white" stays),
       word with a digit, or word in -ing after the first (except nouns such as "duckling");
       leading words of age, size or mood (young, little, cheerful, "seven-year-old", ...) are
       dropped; at most the last 4 words are kept;
    3. that phrase is the answer when it ends in a known noun: a species in `_BODIES` or a
       person word (girl, woman, grandpa, ...);
    4. otherwise the first known species (for an animal) or person word (for a human; either
       for "other") anywhere in `looks` is ("Golden retriever with a red collar" -> "a golden
       retriever"; a two-word entry keeps both words);
    5. otherwise the phrase from 2 as it is ("a glorp"), else by kind: "a person" for a human,
       "an animal" for an animal, "a character" otherwise.

    The article is kept when nothing was dropped ("a unicorn"), else chosen by the first letter."""
    fallback = _KIND_NOUNS.get(character.kind, "a character")
    text = " ".join(character.looks.split())
    if character.name:
        text = re.sub(rf"^{re.escape(character.name)}(?:\s+is|,)\s+", "", text, flags=re.I)
    phrase = _phrase(text)
    answer = ""
    if phrase and phrase[1]:
        article, kept, changed = phrase
        if changed or article == "the":
            article = _article(kept[0])
        answer = f"{article} {' '.join(kept)}"
        if _known(kept[-1]):
            return answer
    known = _first_known(text, character.kind)
    if known:
        return f"{_article(known)} {known}"
    return answer or fallback

def _bare(what: str) -> str:
    """`what` without its article: "golden retriever dog"."""
    return what.partition(" ")[2] or what


def _noun(character: Character) -> str:
    """The last word of what it is, its noun: "dog", "person"."""
    return what_it_is(character).rsplit(" ", 1)[-1]


def drawn_as(character: Character) -> str:
    """How to draw `character`, said to the picture model after its name: what it is, then its
    `looks` ("a golden retriever dog: A young golden retriever dog with ..."), or its description
    when `looks` is empty."""
    what = what_it_is(character)
    text = " ".join(_plain(character.looks or character.description).split())
    return f"{what}: {text}" if text else what


def _real_animal(character: Character) -> bool:
    return character.kind == "animal" and character.animal_body == "real"




def _body(character: Character) -> tuple[str, str]:
    """(kind of body, its word) for what the character is: the last entry of `_BODIES` among the
    words of `what_it_is` (the noun comes last: "golden retriever dog"; a two-word entry such as
    "guinea pig" wins over its last word), or ("", "") if there is none."""
    words = [_last_part(w) for w in _bare(what_it_is(character)).split()]
    for i in reversed(range(len(words))):
        pair = f"{words[i - 1]} {words[i]}" if i else ""
        for entry in (pair, words[i]):
            if entry in _BODIES:
                return _BODIES[entry], entry
    return "", ""


def four_legged(character: Character) -> bool:
    """True when the picture must show `character` on four legs: a real animal (not a storybook
    one) of a kind known to walk on four legs (a dog, a cat, a horse, ...). Unknown kinds, birds,
    fish and snakes are False."""
    return _real_animal(character) and _body(character)[0] in ("paws", "hooves")


def _body_line(character: Character) -> str:
    """"Ruby is a real dog: on four legs, ..." for a real animal, worded for its kind of body;
    nothing for anyone else."""
    if not _real_animal(character):
        return ""
    what = _bare(what_it_is(character))
    body, noun = _body(character)
    if body in ("paws", "hooves"):
        shape = f"on four legs, with {_article(noun)} {noun}'s head, body and {body}"
    elif body == "bird":
        shape = "with wings, a beak and feathers"
    elif body == "fish":
        shape = "with fins, swimming"
    elif body == "legless":
        shape = f"with {_article(noun)} {noun}'s head and a long legless body"
    else:
        shape = f"with the head, body and feet of a real {what}, moving like one"
    return f"{character.name} is a real {what}: {shape}, and no clothes."


def _accessories(character: Character, outfit: str) -> str:
    """What a real animal has on, from its outfit's own words ("Accessories: a red collar");
    nothing when the outfit has none."""
    text = " ".join(character.outfits.get(outfit, "").split())
    return f"Accessories: {text}" if text else ""


def _real_animal_lines(character: Character, outfit: str) -> str:
    """A real animal's body line, then what it has on."""
    lines = (_body_line(character), _accessories(character, outfit))
    return " ".join(line for line in lines if line)


def _label(character: Character) -> str:
    """How a reference image names its character: "Ruby, the dog"."""
    return f"{character.name}, the {_noun(character)}"


def _and(names: list[str]) -> str:
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


def _cast_line(characters: list[Character]) -> str:
    """Exactly who is in the picture, and who of them is a person, said as what is there."""
    if not characters:
        return "There are no characters and no people in this picture."
    count = len(characters)
    who = _and([f"{c.name} ({what_it_is(c)})" for c in characters])
    line = f"Exactly {count} character{'s' if count > 1 else ''} in this picture: {who}."
    people = [c.name for c in characters if c.kind == "human"]
    if not people:
        return f"{line} There are no people in this picture."
    if len(people) == 1:
        return f"{line} {people[0]} is the only person in it."
    return f"{line} {_and(people)} are the only people in it."


def _names_for_ids(text: str, characters: list[Character]) -> str:
    """`text` with each character's id, as a whole word in any case, replaced by its name (older
    plans name characters by id: "ruby runs" becomes "Ruby runs"; "maximum" keeps its "max")."""
    names = {c.id: c.name for c in characters}
    if not names:
        return text
    ids = "|".join(re.escape(i) for i in sorted(names, key=len, reverse=True))
    pattern = re.compile(rf"(?<![\w-])({ids})(?![\w-])", re.IGNORECASE)
    return pattern.sub(lambda m: names[m.group(1).lower()], text)


# --------------------------------------------------------------------- helpers


def _role_label(role: str) -> str:
    return _ROLE_LABELS.get(role, role.replace("_", " "))


def _outfit_text(character: Character, outfit: str) -> str:
    if outfit not in character.outfits:
        raise BookError(f"{character.name} has no outfit called {outfit!r}")
    return character.outfits[outfit] or outfit


def _style_line(spec: BookSpec, provider: str) -> str:
    style = spec.style
    text = style.prompt.strip()
    if provider == "openai" and style.openai_prompt.strip():
        text = f"{text} {style.openai_prompt.strip()}"
    return f"Art style: {text}" if text else ""


def _reference_line(
    references: list[Reference],
    labels: dict[str, str] | None = None,
    names: dict[str, str] | None = None,
) -> str:
    """"Reference image 1: Max, the person — face; ...". `labels` words a role differently for
    these references (a place's photo is a photo of the real place, not of a person); `names`
    gives the words for a subject id (characters: "Ruby, the dog"); others show their id."""
    labels, names = labels or {}, names or {}
    items = [
        f"Reference image {i}: {names.get(ref.character_id, ref.character_id)} — "
        f"{labels.get(ref.role) or _role_label(ref.role)}"
        for i, ref in enumerate(references, 1)
    ]
    return "; ".join(items) + "."


def _finish(lines: list[str], spec: BookSpec, provider: str) -> str:
    """Join the prompt lines; OpenAI has no negative prompt, so the style's avoid goes inline."""
    avoid = spec.style.avoid.strip()
    if provider == "openai" and avoid:
        lines = [*lines, f"Avoid: {avoid}"]
    return "\n".join([line for line in lines if line] + [NO_TEXT])


def _reference(store: BookStore, rel: str, subject: Subject, role: str) -> Reference:
    """A book file as a reference image of any subject (`Reference.character_id` holds the
    subject's id, whatever its type)."""
    try:
        path = store.path(rel)
        return Reference(str(path), sha256_file(path), subject.id, role)
    except (OSError, BookError):
        raise BookError(
            f"The {_role_label(role)} image of {subject.name} ({rel}) is missing from the book."
        ) from None


def _provider(spec: BookSpec) -> str:
    return spec.generation.image_provider


# --------------------------------------------------------------------- designs


def design_request(spec: BookSpec, store: BookStore, character_id: str) -> ImageRequest:
    """One full-figure design of a character, optionally guided by their photos."""
    provider = _provider(spec)
    character = find_character(spec, character_id)
    photos = [
        _reference(store, rel, character, "photo") for rel in photo_paths_used(spec, character)
    ]
    width, height = _size(spec, 2 / 3)

    outfit = _outfit_text(character, character.default_outfit)
    lines = [
        _style_line(spec, provider),
        f"Character design of {character.name}, {drawn_as(character)}.",
        _real_animal_lines(character, character.default_outfit)
        if _real_animal(character)
        else f"Outfit ({character.default_outfit}): {outfit}",
        _ANIMAL_FIGURE_RULES if _real_animal(character) else _FIGURE_RULES,
    ]
    if photos:
        lines += [
            _reference_line(photos, names={character.id: _label(character)}),
            "Use the photos only to capture the real face, hair and build; do not copy their "
            "background, clothes or pose.",
        ]
    return ImageRequest(
        operation="design",
        prompt=_finish(lines, spec, provider),
        avoid=spec.style.avoid,
        references=photos,
        width=width,
        height=height,
        seed=None,
        options={
            "fingerprint": reference_inputs_fingerprint(store, character_id),
            "kinds": [character.kind],
            "character_id": character_id,
            "outfit": character.default_outfit,
            **engine_options(spec),
        },
    )


def _plain(text: str) -> str:
    """`text` without its closing full stop, so that a sentence can go on after it."""
    return text.strip().rstrip(".").rstrip()


def place_design_request(spec: BookSpec, store: BookStore, place_id: str) -> ImageRequest:
    """One look of a place (an establishing view, 3:2) or a thing (the object alone, 1:1), in the
    book's style, optionally guided by its photos (all of them locally, for OpenAI only when the
    place or thing allows it)."""
    provider = _provider(spec)
    place = find_subject(spec, place_id)
    if not isinstance(place, Place):
        raise BookError(f"{place.name} is not a place or thing")
    photos = [_reference(store, rel, place, "photo") for rel in photo_paths_used(spec, place)]
    description = _plain(place.description)
    if place.kind == "place":
        lines = [
            _style_line(spec, provider),
            f"An establishing view of {place.name}" + (f": {description}" if description else "")
            + ". Drawn in the book's style. No people or animals, no text or signs with writing.",
        ]
        guide = (
            "Keep the layout, landmarks, shapes and colours of the place in the photos; redraw it "
            "in the style; leave out any people."
        )
        aspect, label = 3 / 2, "photo of the real place"
    else:
        lines = [
            _style_line(spec, provider),
            f"{place.name}" + (f": {description}" if description else "")
            + ". The object alone, centred, whole, on a plain light background; no people, no text.",
        ]
        guide = "It must be this exact object: shape, colours, markings."
        aspect, label = 1.0, "photo of the real object"
    if photos:
        lines += [_reference_line(photos, {"photo": label}), guide]
    width, height = _size(spec, aspect)
    return ImageRequest(
        operation="design",
        prompt=_finish(lines, spec, provider),
        avoid=spec.style.avoid,
        references=photos,
        width=width,
        height=height,
        seed=None,
        options={
            "fingerprint": reference_inputs_fingerprint(store, place_id),
            "kinds": [],  # the kinds of characters in it: none
            "place_id": place_id,
            "place_kind": place.kind,
            **engine_options(spec),
        },
    )


def view_request(
    spec: BookSpec, store: BookStore, character_id: str, canonical_candidate_id: str, role: str
) -> ImageRequest:
    """One reference view (face, body, ...) of the approved design; the design is the only reference."""
    provider = _provider(spec)
    character = find_character(spec, character_id)
    canonical = next(
        (c for c in store.candidates(f"design/{character_id}") if c.id == canonical_candidate_id),
        None,
    )
    if canonical is None:
        raise BookError(f"No design {canonical_candidate_id} for {character.name}")
    reference = _reference(store, canonical.path, character, "canonical")
    brief = _VIEW_BRIEFS.get(role, f"the {_role_label(role)} view")
    width, height = _size(spec, 1.0 if role == "face" else 2 / 3)

    outfit = _outfit_text(character, character.default_outfit)
    same = (
        "face, body and colours"
        if _real_animal(character)
        else "face, hair, body, colours and outfit"
    )
    lines = [
        _style_line(spec, provider),
        _reference_line([reference], names={character.id: _label(character)}),
        f"Draw {character.name}, {drawn_as(character)}.",
        f"Show {brief}. It must be exactly the character in Reference image 1: same {same}.",
        _real_animal_lines(character, character.default_outfit)
        if _real_animal(character)
        else f"Outfit ({character.default_outfit}): {outfit}",
        "Draw ONE single figure only, on a plain light grey background, no scenery; no "
        "character sheet, no multiple poses, no props.",
    ]
    return ImageRequest(
        operation="view",
        prompt=_finish(lines, spec, provider),
        avoid=spec.style.avoid,
        references=[reference],
        width=width,
        height=height,
        seed=None,
        options={
            "fingerprint": reference_inputs_fingerprint(store, character_id),
            "kinds": [character.kind],
            "character_id": character_id,
            "role": role,
            "canonical": canonical_candidate_id,
            **engine_options(spec),
        },
    )


# ---------------------------------------------------------------------- scenes


def _read_references(
    view: StalenessView, subject: Subject, roles: Sequence[str], who: str, again: str
) -> list[Reference]:
    """The approved reference files of `roles` of a character, place or thing, each checked
    against the hash it was approved with. `who` names it in a message; `again` says what to do."""
    store = view.store
    approved = store.state.references[subject.id]
    absent = [role for role in roles if role not in approved.files or role not in approved.hashes]
    if absent:
        raise BookError(f"{who} has no approved {', '.join(absent)} reference image. {again}")
    references = []
    for role in roles:
        reference = _reference(store, approved.files[role], subject, role)
        if reference.sha256 != approved.hashes[role]:
            raise BookError(
                f"The {_role_label(role)} reference image of {who} changed after it was approved. "
                f"{again}"
            )
        references.append(reference)
    return references


def _approved_references(
    view: StalenessView, character: Character, roles: Sequence[str]
) -> list[Reference]:
    status = view.references_status(character.id)
    if status == "missing":
        raise BookError(
            f"{character.name} ({character.id}) has no approved reference images yet. "
            "Approve this character's references before making pictures with them."
        )
    if status == "stale":
        reason = view.references_stale_reason(character.id)
        raise BookError(
            f"The reference images of {character.name} ({character.id}) are out of date: {reason} "
            "Approve them again, or accept them as they are, before making pictures with them."
        )
    return _read_references(
        view, character, roles, f"{character.name} ({character.id})",
        "Approve this character's references again.",
    )


def _approved_look(view: StalenessView, place: Place, roles: Sequence[str]) -> list[Reference]:
    """The approved look of a place or thing (its item roles): refused, with words, while it has
    none or while it is out of date and not accepted as it is."""
    status = view.references_status(place.id)
    if status == "missing":
        raise BookError(
            f"{place.name} has no approved look yet. Approve it in Places & things before "
            "making pictures with it."
        )
    if status == "stale":
        reason = view.references_stale_reason(place.id)
        raise BookError(
            f"The look of {place.name} is out of date: {reason} Make new looks or keep the old "
            "one (Accept as is) in Places & things."
        )
    return _read_references(
        view, place, roles, f"{place.name} ({place.id})",
        "Make and approve its look again in Places & things.",
    )


# Words for a place or a thing in a scene: what the engine must keep of its look.
_PLACE_MUST = (
    "The setting must match {refs}: same layout, landmarks and colours, seen from "
    "whatever angle the scene needs."
)
_THING_MUST = "It must look exactly like {refs}."


def _refs(first: int, last: int) -> str:
    """The words for reference images `first` to `last` (one image reads "Reference image 7")."""
    if first == last:
        return f"Reference image {first}"
    return f"Reference images {first} to {last}"


def _place_lines(places: list[tuple[Place, int, int]]) -> list[str]:
    """The "Places and things in this picture" block; each place comes with the numbers of its
    first and last reference image (one image each, unless the engine takes more)."""
    lines = ["Places and things in this picture:"]
    for place, first, last in places:
        must = (_PLACE_MUST if place.kind == "place" else _THING_MUST).format(refs=_refs(first, last))
        description = f"{_plain(place.description)}. " if _plain(place.description) else ""
        lines.append(f"- {place.id} ({place.name}, {place.kind}): {description}{must}")
    return lines


def scene_request(
    spec: BookSpec,
    store: BookStore,
    illustration_id: str,
    *,
    capabilities: Capabilities,
    roles: Sequence[str] | None = None,
    view: StalenessView | None = None,
) -> ImageRequest:
    """A scene or cover with every cast member's approved references attached, labeled in order,
    and then the approved look of each place or thing in it, numbered on from them.

    Each character brings the reference roles the image engine asks for
    (`capabilities.scene_roles["character"]`; `capabilities.light_roles` for a picture that asks
    for light references), or `roles` if given; a place or thing brings its one look
    (`capabilities.scene_roles["item"]`). Raises `BookError` naming a character, place or thing
    whose look is missing, stale or incomplete; nothing is ever left out silently, and the
    number of references is never cut to fit (`Capabilities.check` refuses too many, with words).
    A caller that makes many requests passes one `view`, so that the page plan and the photo
    hashes are read once.
    """
    provider = _provider(spec)
    view = view or StalenessView(store)
    if view.plan is None:
        raise BookError("This book has no page plan yet")
    illustration = view.illustration(illustration_id)
    character_roles = roles or (
        capabilities.light_roles
        if illustration.reference_detail == "light"
        else capabilities.scene_roles["character"]
    )

    members = []
    for member in illustration.cast:
        character = find_character(spec, member.character_id)
        members.append((character, _outfit_text(character, member.outfit), member.outfit))

    references: list[Reference] = []
    described: list[str] = []
    changes: set[str] = set()  # characters wearing something other than their default outfit
    done: set[str] = set()
    for character, outfit_text, outfit in members:
        # The references show the default outfit, so any other outfit is a change of clothes;
        # a real animal wears nothing at all.
        changed = outfit != character.default_outfit and not _real_animal(character)
        if changed:
            changes.add(character.id)
        wearing = (
            f"Wearing ({outfit}), a change of clothes from the reference images"
            if changed
            else f"Wearing ({outfit})"
        )
        described.append(
            f"- {character.name} — {drawn_as(character)}. "
            + (
                _real_animal_lines(character, outfit)
                if _real_animal(character)
                else f"{wearing}: {outfit_text}"
            )
        )
        if character.id in done:
            continue
        done.add(character.id)
        references += _approved_references(view, character, character_roles)
    # Places and things come after every character, numbered on from their references.
    items = [find_place(spec, place_id) for place_id in dict.fromkeys(illustration.places)]
    character_references = list(references)  # the characters' own line labels only these
    numbered: list[tuple[Place, int, int]] = []  # each item, with its first and last reference number
    for item in items:
        first = len(references) + 1
        references += _approved_look(view, item, capabilities.scene_roles["item"])
        numbered.append((item, first, len(references)))

    if illustration.kind == "cover":
        framing = "A picture-book cover illustration with a clear focal point"
    elif illustration.kind == "back_cover":
        framing = "A calm back-cover illustration with open space"
    else:
        framing = "A picture-book scene"
    cast = list({c.id: c for c, _, _ in members}.values())  # each character once, in order
    lines = [
        _style_line(spec, provider),
        f"{framing}: {_names_for_ids(illustration.description, cast)}",
        _cast_line(cast),
    ]
    if described:
        names = {c.id: _label(c) for c in cast}
        lines += [
            "Characters in this picture:",
            *described,
            _reference_line(character_references, names=names),
        ]
        if changes:
            lines.append(
                "Each character must have the same face, body and identity as in its own "
                "reference images. A character marked as a change of clothes wears exactly the "
                "clothes described, not the clothes in the references; every other character "
                "keeps the outfit shown in its references. Never mix up or swap characters."
            )
        else:
            lines.append(
                "Each character must look exactly like its own reference images: same face, "
                "hair, body shape, colours and outfit. Never mix up or swap characters."
            )
    if items:
        lines += _place_lines(numbered)
    width, height = _size(spec, illustration.aspect_ratio)
    return ImageRequest(
        operation="scene" if illustration.kind == "scene" else "cover",
        prompt=_finish(lines, spec, provider),
        avoid=spec.style.avoid,
        references=references,
        width=width,
        height=height,
        seed=None,
        options={
            "fingerprint": view.illustration_fingerprint(illustration_id),
            "fingerprint_parts": view.illustration_input_parts(illustration_id),
            "kinds": sorted({c.kind for c, _, _ in members}),
            "illustration_id": illustration_id,
            "characters": [c.id for c, _, _ in members],
            "places": [item.id for item in items],
            **engine_options(spec),
        },
    )
