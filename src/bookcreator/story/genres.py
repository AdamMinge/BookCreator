"""What the story writer is told about the book's genre and about its readers.

A genre guide sets the tone, the pacing, the usual shape of the story, how much of it is dialogue,
what danger it may hold and how it sounds. An audience guide says how long the sentences are, which
words fit, how dark the story may get and how complex its plot may be. Children are written for
with respect: a young band asks for clear, vivid writing with real feelings and real stakes, never
for a naive story. The audience always wins over the genre: horror for a five-year-old is spooky.
For an age range, the youngest reader decides how dark the story may get, and the middle one how
it reads (`audience`).

The guides are plain English instructions for the model; the story itself is written in the book's
language.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, get_args

from bookcreator.core.models import BookSpec

Band = Literal["2-4", "5-7", "8-10", "11-13", "teen", "adult"]
BANDS: tuple[Band, ...] = get_args(Band)
CHILDREN: frozenset[Band] = frozenset({"2-4", "5-7", "8-10", "11-13"})
# Bands for which a dark genre is turned down to what they may read.
YOUNG: frozenset[Band] = frozenset({"2-4", "5-7", "8-10"})

# The genres the forms offer, in this order, by id and label. A book may also hold the author's own
# words for a genre ("Other…" in the forms).
GENRES: list[tuple[str, str]] = [
    ("bedtime", "Bedtime story"),
    ("fairy-tale", "Fairy tale"),
    ("adventure", "Adventure"),
    ("fantasy", "Fantasy"),
    ("mystery", "Mystery"),
    ("comedy", "Comedy"),
    ("everyday", "Friendship & everyday life"),
    ("sci-fi", "Science fiction"),
    ("drama", "Drama"),
    ("horror", "Horror / spooky"),
    ("romance", "Romance"),
    ("myth", "Myth & legend"),
]

_GUIDES: dict[str, str] = {
    "bedtime": """\
Genre: bedtime story. Tone: warm, calm and intimate, with a gentle sense of wonder.
Pacing: unhurried; the energy rises a little in the middle and settles toward a quiet, safe ending.
Structure: a small want or worry, a gentle journey or discovery, and a resolution that brings comfort.
Dialogue: medium; soft exchanges, questions and reassurance between characters who care for each other.
Peril: only small, quickly soothed worries (a lost toy, a strange noise that turns out to be friendly).
Language: rhythmic sentences that read well aloud, with sensory detail (warmth, softness, night sounds).""",
    "fairy-tale": """\
Genre: fairy tale. Tone: timeless and a little formal, with wonder and a clear moral weight.
Pacing: steady, with patterns of three (three tries, three helpers) and a decisive turn near the end.
Structure: a hero with a need, a test of character, a helper or trick, and a just ending where kindness and wit win.
Dialogue: medium; bargains, riddles, promises and warnings, each with consequences.
Peril: real but archetypal: wolves, witches, curses, being lost; cleverness and courage overcome it.
Language: classic storytelling phrases, vivid concrete images, and a satisfying final line.""",
    "adventure": """\
Genre: adventure. Tone: bold and energetic, with courage tested and friendships proven.
Pacing: brisk; each scene moves the journey on, with rising obstacles and a big push before the climax.
Structure: a clear goal, a journey, obstacles that get harder, a low point, and a hard-won success.
Dialogue: medium to high; plans, arguments over what to do next, warnings shouted in the moment.
Peril: real danger (storms, chases, cliffs) that the characters must face; the danger costs them something.
Language: active verbs, concrete places, short sentences in action and longer ones in moments of awe.""",
    "fantasy": """\
Genre: fantasy. Tone: wondrous and immersive, with a world that has its own rules and history.
Pacing: room to discover the world early, then momentum as the quest or conflict grows.
Structure: a hero drawn into a larger struggle; magic has a cost; the ending changes the hero and their world.
Dialogue: medium; characters with distinct voices, customs and secrets; avoid long explanations of lore.
Peril: real threats (dark powers, dangerous creatures, betrayal) and sacrifices that matter.
Language: invented names used sparingly, rich sensory description, and the magic shown rather than explained.""",
    "mystery": """\
Genre: mystery. Tone: curious and suspenseful, with an atmosphere of secrets waiting to be found.
Pacing: clues placed steadily, a false lead or two, tension building to a reveal that makes sense of everything.
Structure: a puzzle or crime, an investigation, red herrings, a turning clue, and a fair solution the reader could have guessed.
Dialogue: high; questioning, alibis, evasions, sharp deductions and the characters testing each other.
Peril: unease and suspicion, occasional danger as the truth comes closer; the stakes are what happens if it stays hidden.
Language: precise detail (every clue must be visible on the page), short questions, and moments of quiet observation.""",
    "comedy": """\
Genre: comedy. Tone: playful and witty, with warmth under the jokes.
Pacing: quick; set up a situation, escalate it step by step, and land the payoff with good timing.
Structure: a simple want that leads to misunderstandings and mounting chaos, then a funny and fitting resolution.
Dialogue: high; banter, comebacks, misunderstandings, running gags and characters who talk past each other.
Peril: embarrassment, mix-ups and things going wrong in absurd ways; nobody is truly hurt.
Language: surprising word choices, wordplay, comic exaggeration and well-placed short punchlines.""",
    "everyday": """\
Genre: friendship and everyday life. Tone: honest, warm and observant, finding meaning in ordinary days.
Pacing: gentle, built around small moments that carry real emotional weight.
Structure: an everyday problem (a quarrel, a move, a first day, a loss) that matters deeply to the characters, and how they work through it.
Dialogue: high; natural conversation with hesitations, misunderstandings, apologies and jokes between friends.
Peril: emotional rather than physical: feeling left out, being wrong, missing someone.
Language: specific, familiar details (lunchboxes, rainy windows), and feelings shown through actions.""",
    "sci-fi": """\
Genre: science fiction. Tone: curious and thought-provoking, with a sense of the possible.
Pacing: a hook built on one new idea (a machine, a world, a discovery), then consequences that grow from it.
Structure: a "what if" that the characters must deal with, choices with trade-offs, and an ending that leaves something to think about.
Dialogue: medium; characters reason, disagree about what to do, and react to the strange with humour or fear.
Peril: technological or cosmic dangers (malfunctions, the unknown, hard choices) with real consequences.
Language: clear and concrete; invented technology described by what it does, not by jargon.""",
    "drama": """\
Genre: drama. Tone: emotionally honest and serious, with room for hope.
Pacing: measured; tension builds through conflict between people, with quiet scenes that let feelings land.
Structure: a character facing a hard situation or choice, relationships tested, a turning point, and change that is earned.
Dialogue: high; subtext matters (what is not said), with confrontations, confessions and silences.
Peril: emotional and moral stakes: loss, conflict, guilt, loyalty; consequences are real and lasting.
Language: precise, unsentimental and grounded in physical detail; let actions reveal feelings.""",
    "horror": """\
Genre: horror. Tone: dread and unease, with an atmosphere that grows steadily darker.
Pacing: slow build-up of wrongness, rising tension, sharp scares, and a climax where the threat is faced.
Structure: a safe world disturbed, warnings ignored or misunderstood, escalation, and an ending that may leave a chill.
Dialogue: medium; whispers, denials, frightened arguments and lines that hint at more than they say.
Peril: real and threatening, felt more than shown; what is unseen is often scarier than what is seen.
Language: sensory detail of sound, cold and shadow; short sentences at the moments of fright.""",
    "romance": """\
Genre: romance. Tone: warm, hopeful and emotionally rich, with longing and tenderness.
Pacing: attraction, obstacles that keep the pair apart, a moment of crisis, and a heartfelt resolution.
Structure: two characters whose wants or fears get in the way, growing closer through shared moments, a misunderstanding or sacrifice, and a choice to be together.
Dialogue: high; teasing, honest confessions, arguments that reveal feelings, and meaningful silences.
Peril: emotional: rejection, misunderstanding, distance, the risk of losing what matters.
Language: attention to small gestures, glances and inner thoughts; sincere without being sugary.""",
    "myth": """\
Genre: myth and legend. Tone: grand, solemn and resonant, as if the story has been told for ages.
Pacing: sweeping; large events told with weight, slowing for the decisive moment.
Structure: a hero, god or creature in a struggle that explains something about the world (why the sea is salty, how a city began).
Dialogue: low to medium; declarations, oaths, prophecies and challenges, each line carrying weight.
Peril: epic: monsters, the wrath of gods, impossible tasks; victories have a price.
Language: elevated and rhythmic, with strong images of nature and fate, and a closing line that feels like a lesson.""",
}

# How a dark genre reads for the young bands. They replace the genre's own guide.
_YOUNG_GUIDES: dict[str, str] = {
    "horror": """\
Genre: spooky story (horror made right for young readers). Tone: shivery and delicious, with a cosy safety net.
Pacing: creaks and shadows build a spooky atmosphere; the tension rises, then breaks with relief, often with a laugh.
Structure: something strange appears, the characters are scared but curious, they face it together, and the scary thing turns out to be understandable or beatable.
Dialogue: medium; whispered questions, brave words that wobble, jokes to keep spirits up.
Peril: the fear is real while it lasts, but nobody is hurt; no blood, wounds or cruelty.
Language: sounds and shadows (creak, whoosh, a glow in the dark), short sentences for the shivers.""",
    "romance": """\
Genre: a story of affection (romance made right for young readers): friendship, crushes and kindness.
Pacing: warm and gentle, with an awkward or shy moment that resolves in mutual care.
Structure: a character who wants to show they care, worries about how, a small mishap, and a heartfelt gesture that is welcomed.
Dialogue: medium; shy questions, nervous jokes, and honest words of friendship.
Peril: only feelings: shyness, embarrassment, fear of being left out.
Language: small gestures (a shared snack, a drawing, a held hand), sincere and never adult.""",
}

_NO_GENRE_CHILDREN = """\
No genre was chosen: write a children's story in the spirit of the premise.
Tone: warm and lively, with humour, wonder and real emotion side by side.
Structure: a character who wants something, an obstacle that matters, a choice, and an ending that is earned.
Dialogue: medium; characters talk to each other in their own voices.
Peril: what the premise and the audience allow; the problem must feel real to the characters.
Language: concrete, vivid and fresh; avoid clichés and morals spelled out."""

_NO_GENRE_GENERAL = """\
No genre was chosen: write the story in the tone the premise suggests.
Structure: a character with a want, a meaningful obstacle, turns that raise the stakes, and an earned ending.
Dialogue: medium; natural conversation with subtext, each character in their own voice.
Peril: what the premise calls for, treated seriously.
Language: concrete and precise; avoid clichés and explaining feelings that actions already show."""

_AUDIENCE: dict[Band, str] = {
    "2-4": """\
Audience: ages 2 to 4, read aloud by an adult.
Sentences: short and rhythmic; repetition and sound words that children can join in with.
Vocabulary: everyday words, with one or two delicious new ones made clear by the picture or the context.
Darkness: small worries and gentle tension only; anything frightening is soon made safe.
Plot: one clear line with a want, a problem and a happy turn; cause and effect easy to follow.
Respect: never naive; real feelings (jealousy, fear, pride) and stakes that matter to a small child, with gentle wit.""",
    "5-7": """\
Audience: ages 5 to 7, read aloud or by early readers.
Sentences: mostly short, with variety; lively rhythm for reading aloud.
Vocabulary: familiar words, with some rich or funny new words that the context explains.
Darkness: real tension, sadness and danger are fine if they resolve; scary things stay spooky, with no blood or cruelty.
Plot: a clear goal, two or three obstacles that grow, a moment of doubt, and an earned resolution.
Respect: never naive or preachy; real feelings, real stakes, wit, and characters who solve their own problems.""",
    "8-10": """\
Audience: ages 8 to 10, confident readers.
Sentences: varied in length; some longer descriptive sentences and snappy dialogue.
Vocabulary: rich and precise; new words are welcome when the context explains them.
Darkness: genuine danger, loss and fear are allowed; violence is not shown in detail; scary stays spooky rather than graphic.
Plot: a strong goal, rising obstacles, a twist or reversal, a subplot or secondary character with their own want.
Respect: never naive; complex feelings, real stakes, moral choices with no easy answer, humour that respects their intelligence.""",
    "11-13": """\
Audience: ages 11 to 13, middle-grade readers.
Sentences: full variety, including complex sentences and inner thought.
Vocabulary: wide and precise; figurative language and some specialist words.
Darkness: serious themes (grief, injustice, real danger) handled honestly but without graphic detail.
Plot: layered: a main plot with turns, a subplot, setups that pay off, and a character who changes.
Respect: never naive or condescending; real feelings and stakes, moral ambiguity, sharp wit.""",
    "teen": """\
Audience: teenagers, 13 to 17.
Sentences: as varied and sophisticated as the scene needs; a distinct narrative voice.
Vocabulary: wide, contemporary, with natural speech for each character.
Darkness: mature themes (identity, loss, fear, injustice) are allowed with honesty; violence has weight, not detail for its own sake.
Plot: complex: competing wants, betrayals or reversals, subplots, and an ending that may be bittersweet.
Respect: take their intelligence and their feelings seriously; no lecturing.""",
    "adult": """\
Audience: adults.
Sentences: whatever the voice and the scene call for, from terse to lyrical.
Vocabulary: unrestricted, chosen for precision and voice.
Darkness: whatever the genre calls for, handled with craft rather than shock.
Plot: as layered as the length allows: subplots, ambiguity, subtext, an earned and possibly open ending.
Respect: trust the reader; show rather than explain.""",
}


def _genre_id(genre: str) -> str | None:
    """The built-in genre that `genre` names (by id or by label, in any case), else None."""
    wanted = genre.strip().casefold()
    for value, label in GENRES:
        if wanted in (value, label.casefold()):
            return value
    return None


def genre_guide(genre: str, band: Band | None = None) -> str:
    """The guide for `genre`: a built-in one, a generic guide that names an unknown genre, or (for
    no genre) a children's or a general guide by `band`. A dark genre is turned down for a young
    band (horror becomes spooky).

    Without a band a dark genre is not turned down: a prompt written for readers uses
    `story_guide`, which always has one."""
    if not genre.strip():
        return _NO_GENRE_CHILDREN if band is None or band in CHILDREN else _NO_GENRE_GENERAL
    known = _genre_id(genre)
    if known is None:
        name = " ".join(genre.split())[:80]
        return (
            f'Genre: "{name}", in the author\'s own words.\n'
            f"Tone and pacing: what readers of {name} expect, kept consistent from start to end.\n"
            "Structure: a character with a want, an obstacle, turns that raise the stakes, and an "
            "ending that fits the genre.\n"
            "Dialogue: as much as the genre usually has; each character in their own voice.\n"
            "Peril and darkness: what the genre usually holds, within what the audience allows.\n"
            "Language: the vocabulary and imagery typical of the genre, fresh rather than clichéd."
        )
    if band in YOUNG and known in _YOUNG_GUIDES:
        return _YOUNG_GUIDES[known]
    return _GUIDES[known]


# What a writer of each genre writes, for the writer's role ("an author of mysteries for ...").
_WRITES: dict[str, str] = {
    "bedtime": "bedtime stories",
    "fairy-tale": "fairy tales",
    "adventure": "adventure stories",
    "fantasy": "fantasy",
    "mystery": "mysteries",
    "comedy": "comedy",
    "everyday": "stories of friendship and everyday life",
    "sci-fi": "science fiction",
    "drama": "drama",
    "horror": "horror",
    "romance": "romance",
    "myth": "myths and legends",
}
_YOUNG_WRITES: dict[str, str] = {"horror": "spooky stories", "romance": "stories of friendship and affection"}
_READERS: dict[Band, str] = {
    "2-4": "children aged 2 to 4",
    "5-7": "children aged 5 to 7",
    "8-10": "readers aged 8 to 10",
    "11-13": "readers aged 11 to 13",
    "teen": "teenagers",
    "adult": "adults",
}


def readers(band: Band) -> str:
    """The band in words: "children aged 5 to 7", "teenagers", "adults"."""
    return _READERS[band]


def author_role(genre: str, band: Band, who: str | None = None) -> str:
    """Who writes this book, by genre and readers: "an author of horror for adults", "an author
    of spooky stories for children aged 5 to 7". The genre is turned down for a young band as in
    `genre_guide`; `who` names the readers instead of the band (`Audience.readers`)."""
    known = _genre_id(genre) if genre.strip() else None
    if known is not None:
        writes = _YOUNG_WRITES.get(known, _WRITES[known]) if band in YOUNG else _WRITES[known]
    elif genre.strip():
        writes = " ".join(genre.split())[:60]
    else:
        writes = "stories" if band in CHILDREN else "fiction"
    return f"an author of {writes} for {who or readers(band)}"


def genre_label(genre: str) -> str:
    """The genre as the author picked it: a built-in genre's label, or their own words."""
    known = _genre_id(genre)
    if known is None:
        return " ".join(genre.split())[:60]
    return dict(GENRES)[known]


def audience_guide(band: Band, darkness: Band | None = None, ages: tuple[int, int] | None = None) -> str:
    """The guide for readers of `band`. With `darkness` (the youngest reader's band, when it is
    another) its "Darkness:" line is that band's; with `ages` (a range wider than one band) the
    first line names the range and says which part of it each line is for."""
    lines = _AUDIENCE[band].splitlines()
    if darkness is not None and darkness != band:
        dark = next(line for line in _AUDIENCE[darkness].splitlines() if line.startswith("Darkness:"))
        lines = [dark if line.startswith("Darkness:") else line for line in lines]
    if ages is not None:
        lines[0] = (
            f"Audience: ages {ages[0]} to {ages[1]}, a wide range: sentences, words and plot for the "
            f"middle of it (ages {_BAND_AGES[band]}); darkness for the youngest (ages {_BAND_AGES[darkness or band]})."
        )
    return "\n".join(lines)


AUDIENCE_WINS = "If the genre and the audience conflict, the audience wins."


def story_guide(genre: str, band: Band, darkness: Band | None = None, ages: tuple[int, int] | None = None) -> str:
    """Everything the writer is told about tone and readers: the genre's guide (as the band
    allows it: `darkness`, the youngest reader's band, when given), then the audience's
    (`audience_guide`), then which of the two wins when they disagree."""
    return f"{genre_guide(genre, darkness or band)}\n{audience_guide(band, darkness, ages)}\n{AUDIENCE_WINS}"


# Each band's ages, the highest age in it first: a reader of up to 4 is "2-4", and so on.
_BAND_LIMITS: tuple[tuple[int, Band], ...] = ((4, "2-4"), (7, "5-7"), (10, "8-10"), (13, "11-13"), (17, "teen"))
_BAND_AGES: dict[Band, str] = {
    "2-4": "2 to 4", "5-7": "5 to 7", "8-10": "8 to 10", "11-13": "11 to 13", "teen": "14 to 17", "adult": "18 and over",
}  # fmt: skip


def _band_of(age: int) -> Band:
    for limit, band in _BAND_LIMITS:
        if age <= limit:
            return band
    return "adult"


@dataclass(frozen=True)
class Audience:
    """A book's readers, as the writer is told about them.

    `band` sets the sentences, the vocabulary and how complex the plot may be; `darkness` how dark
    the story may get and whether a dark genre is turned down (horror becomes spooky); `readers`
    names them; `ages` is the age range when it is wider than one band (else None)."""

    band: Band
    darkness: Band
    readers: str
    ages: tuple[int, int] | None = None


def audience(spec: BookSpec) -> Audience:
    """The book's readers (`Audience`).

    With an age range, the middle reader (rounded up) sets the band and the youngest the darkness:
    a book for ages 5 to 12 reads like one for 8 to 10, with the darkness of 5 to 7. A range within
    one band is named by that band ("children aged 5 to 7"); a wider one by its ages ("readers aged
    5 to 12"). Without a range, the audience's words decide (`audience_band`), for both.
    """
    if spec.age_range is None:
        band = audience_band(spec)
        return Audience(band, band, readers(band))
    youngest, oldest = spec.age_range
    band, darkness = _band_of((youngest + oldest + 1) // 2), _band_of(youngest)
    if darkness == _band_of(oldest):
        return Audience(band, darkness, readers(band))
    who = "children" if oldest <= 7 else "readers"
    return Audience(band, darkness, f"{who} aged {youngest} to {oldest}", (youngest, oldest))


def audience_band(spec: BookSpec) -> Band:
    """The band that sets the book's sentences, vocabulary and plot.

    With an age range, the middle reader (rounded up) decides: up to 4 is "2-4", up to 7 "5-7",
    up to 10 "8-10", up to 13 "11-13", up to 17 "teen", older "adult" (how dark the story may get
    is the youngest reader's: `audience`). Without one, the audience's words decide: "teen" or
    "young adult" is "teen", "child" or "kid" is "5-7", "adult" is "adult"; anything else is "8-10".
    """
    if spec.age_range is not None:
        youngest, oldest = spec.age_range
        return _band_of((youngest + oldest + 1) // 2)
    words = spec.audience.casefold()
    if "teen" in words or "young adult" in words:
        return "teen"
    if "child" in words or "kid" in words:
        return "5-7"
    if "adult" in words:
        return "adult"
    return "8-10"
