"""One request's view of what is fresh, stale or accepted: the work of `staleness`, done once.

A page that shows a whole book asks for many statuses, and each one needs the page plan, the
photo hashes of its characters and the chosen pictures. Asked one by one that re-parses the plan
and re-reads every photo for every picture. A `StalenessView` is built for one request or
operation and shares that work between its answers:

- the story and the page plan are loaded once, on first use;
- a photo is hashed once per `(path, mtime_ns, size)`, so a photo that is replaced in place (a
  new size or modified time) is read again, and nothing else is.

It must not outlive the request it was made for: the plan is not looked at again, so a view kept
across a change to the book would answer from the old plan. Nothing here is a global or a
process-wide cache. The module-level functions in `staleness` build a fresh view for one answer.
"""

from __future__ import annotations

from typing import Any

from bookcreator.core.models import (
    Candidate,
    Character,
    Illustration,
    PagePlan,
    Place,
    StoryDraft,
    Target,
)
from bookcreator.core.staleness import (
    _ILLUSTRATION_PREFIX,
    _REFERENCES_PREFIX,
    PROMPT_VERSION,
    Status,
    fingerprint,
    local_quality,
    made_with,
    photo_paths_used,
    recorded_provider,
    recorded_quality,
    style_image_fields,
)
from bookcreator.core.store import BookError, BookStore, sha256_file
from bookcreator.core.subjects import (
    AnySubject,
    NotFound,
    all_subjects,
    find_character,
    find_place,
    find_subject,
    subject_type,
)

# The inputs of a subject's references, in words. A place or thing has description, kind,
# photos, photo use and art style; a character has its outfits too.
_INPUT_WORDS = {
    "description": "description",
    "looks": "drawn-as line",
    "animal_body": "animal body",
    "kind": "kind",
    "outfits": "outfits",
    "default_outfit": "default outfit",
    "photos": "photos",
    "photos_used": "photo use",
    "style": "art style",
}

# What a subject's references are made from besides its description, photos and the art style,
# for a stale reason that cannot say exactly what changed.
_OWN_INPUT = {"character": "outfits", "place": "kind"}

_UNSET: Any = object()

# The `stale_by` key of pictures that are stale for another reason than a subject's new look.
STALE_OTHER = "_other"


def _subject_key(key: str) -> bool:
    """True for the input part of one subject in a picture: "cast:<id>" or "place:<id>"."""
    return key.startswith(("cast:", "place:"))


def _subject_list(key: str) -> str:
    """The input part that lists the subjects of `key`'s type in a picture."""
    return "cast" if key.startswith("cast:") else "places"


def _parts_by_subject(entries: list[dict], key: str, prefix: str) -> dict[str, str]:
    """One hash per distinct subject of a picture ("cast:<id>" or "place:<id>"), over all the
    entries that name it (a character may be in the cast twice, in two outfits)."""
    grouped: dict[str, list[dict]] = {}
    for entry in entries:
        grouped.setdefault(entry[key], []).append(entry)
    return {f"{prefix}:{subject_id}": fingerprint(group) for subject_id, group in grouped.items()}


def _how_drawn(character: Character) -> dict[str, str]:
    """The inputs that say how a character is drawn, only when they are not the defaults, so that
    a character without them keeps exactly the fingerprints it had before they existed. The
    animal body counts for an animal only."""
    drawn: dict[str, str] = {}
    if character.looks:
        drawn["looks"] = character.looks
    if character.kind == "animal" and character.animal_body != "real":
        drawn["animal_body"] = character.animal_body
    return drawn


def _join(names: list[str]) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + f" and {names[-1]}"


class StalenessView:
    """The statuses and fingerprints of one book, as they are while this view lives."""

    def __init__(self, store: BookStore) -> None:
        self.store = store
        self._plan: PagePlan | None = _UNSET
        self._story: StoryDraft | None = _UNSET
        self._by_id: dict[str, Illustration] | None = None
        self._photo_hashes: dict[tuple[str, int, int], str] = {}

    # ------------------------------------------------------------------ what is loaded once

    @property
    def plan(self) -> PagePlan | None:
        if self._plan is _UNSET:
            self._plan = self.store.current_plan()
        return self._plan

    @property
    def story(self) -> StoryDraft | None:
        if self._story is _UNSET:
            self._story = self.store.current_story()
        return self._story

    def illustration(self, illustration_id: str) -> Illustration:
        if self._by_id is None:
            plan = self.plan
            self._by_id = {i.id: i for i in plan.illustrations} if plan is not None else {}
        found = self._by_id.get(illustration_id)
        if found is None:
            raise BookError(f"No illustration {illustration_id!r} in the current page plan")
        return found

    def photo_hash(self, rel: str) -> str:
        """The SHA-256 of a book file, "missing" when it cannot be read; read once per
        `(path, mtime_ns, size)`."""
        try:
            path = self.store.path(rel)
            info = path.stat()
            key = (str(path), info.st_mtime_ns, info.st_size)
            found = self._photo_hashes.get(key)
            if found is None:
                found = self._photo_hashes[key] = sha256_file(path)
            return found
        except (OSError, BookError):
            return "missing"

    def photo_hashes(self, rels: list[str]) -> list[str]:
        """The hashes of the photos in use, sorted: what a change of photos is judged by."""
        return sorted(self.photo_hash(rel) for rel in rels)

    # ----------------------------------------------------------------------- references

    def reference_inputs(self, subject: AnySubject, provider: str | None = None) -> dict:
        """What a subject's reference images are made from, by the subject's type.

        `provider` is the one the images are made under. None: the one its approved references
        were made under (`recorded_provider`), else the current one (local). A book that was
        made with OpenAI loads as local, so its references are judged as they were made, not as
        a new design would be."""
        if provider is None:
            provider = recorded_provider(self.store, subject.id)
        if isinstance(subject, Character):
            return self._character_reference_inputs(subject, provider)
        if isinstance(subject, Place):
            return self._place_reference_inputs(subject, provider)
        raise TypeError(f"No reference inputs for {type(subject).__name__}")

    def _reference_inputs(self, subject_id: str, provider: str | None = None) -> dict:
        return self.reference_inputs(find_subject(self.store.spec, subject_id), provider)

    def _character_reference_inputs(self, character: Character, provider: str | None) -> dict:
        spec = self.store.spec
        photos = photo_paths_used(spec, character, provider)
        inputs = {
            "description": character.description,
            "kind": character.kind,
            "outfits": character.outfits,
            "default_outfit": character.default_outfit,  # the references show this outfit
            # only photos that are really used count, and so does the fact that they are used
            "photos_used": bool(photos),
            "photos": self.photo_hashes(photos),
            "style": style_image_fields(spec.style),
        }
        inputs.update(_how_drawn(character))
        return inputs

    def _place_reference_inputs(self, place: Place, provider: str | None) -> dict:
        spec = self.store.spec
        photos = photo_paths_used(spec, place, provider)
        return {
            "description": place.description,
            "kind": place.kind,  # a place and a thing are drawn differently
            "photos_used": bool(photos),
            "photos": self.photo_hashes(photos),
            "style": style_image_fields(spec.style),
        }

    def reference_inputs_fingerprint(self, character_id: str, provider: str | None = None) -> str:
        """Inputs of a character's reference images; stored in `ReferenceSet` when approved.

        `provider`: see `reference_inputs`."""
        return fingerprint(self._reference_inputs(character_id, provider))

    def reference_input_parts(
        self, character_id: str, provider: str | None = None
    ) -> dict[str, str]:
        """One hash per input of the references (kept in `ReferenceSet.inputs` to explain
        staleness)."""
        inputs = self._reference_inputs(character_id, provider)
        return {key: fingerprint(value) for key, value in inputs.items()}

    def _status(
        self, key: str, recorded: str | None, current: str, candidate_id: str | None = None
    ) -> Status:
        if recorded is None:
            return "missing"
        if recorded == current:
            return "fresh"
        accepted = self.store.state.accepted_stale.get(key)
        if (
            accepted is not None
            and accepted.fingerprint == current
            and accepted.candidate_id == candidate_id
        ):
            return "accepted"
        return "stale"

    def references_status(self, character_id: str) -> Status:
        store = self.store
        references = store.state.references.get(character_id)
        if references is None:
            return "missing"
        recorded = references.fingerprint
        # judged as it was made: a switch of image provider changes nothing about these references
        made_under = recorded_provider(store, character_id)
        current = self.reference_inputs_fingerprint(character_id, made_under)
        if recorded != current and self._approved_before_quality_left(character_id, made_under):
            recorded = current
        return self._status(f"{_REFERENCES_PREFIX}{character_id}", recorded, current)

    def _approved_before_quality_left(self, character_id: str, made_under: str | None) -> bool:
        """An approval from the first local build, which counted the quality setting in the
        references: fresh when every other input is what it is now."""
        inputs = dict(self.store.state.references[character_id].inputs)
        if inputs.pop("quality", None) is None:
            return False
        return inputs == self.reference_input_parts(character_id, made_under)

    def references_stale_reason(self, character_id: str) -> str | None:
        """Why the approved references are stale, in words for the author; None unless they are."""
        if self.references_status(character_id) != "stale":
            return None
        approved = self.store.state.references[character_id].inputs
        current = self.reference_input_parts(character_id, recorded_provider(self.store, character_id))
        # only inputs both sides have: an older approval simply lacks the ones added since
        changed = [
            _INPUT_WORDS.get(key, key)
            for key in current
            if key in approved and approved[key] != current[key]
        ]
        if "photo use" in changed and "photos" in changed:
            changed.remove("photos")  # one clear word for turning photos on or off
        if not changed:  # approved before the inputs were kept, or from candidates made earlier
            own = _OWN_INPUT[subject_type(find_subject(self.store.spec, character_id))]
            return (
                f"The chosen pictures were made before the description, {own}, photos or art "
                "style changed."
            )
        return f"The {_join(changed)} changed after these references were approved."

    # ------------------------------------------------------------------- illustrations

    def _subject_inputs(self, subject: AnySubject, entry: dict, details: dict) -> dict:
        """What a picture is made from, for one character, place or thing in it: `entry` leads
        (its id key), then `details` (what differs by type), then the photos in use (they shape
        the references, so a change of them stales the scenes too) and the approved reference
        hashes."""
        store = self.store
        references = store.state.references.get(subject.id)
        photos = photo_paths_used(store.spec, subject, recorded_provider(store, subject.id))
        return {
            **entry,
            **details,
            "photos": self.photo_hashes(photos),
            "references": references.hashes if references else None,
        }

    def _cast_inputs(self, character_id: str, outfit: str) -> dict:
        try:
            character = find_character(self.store.spec, character_id)
        except NotFound:
            return {"character": character_id, "missing": True}
        return self._subject_inputs(
            character,
            {"character": character_id},
            {
                "description": character.description,
                "outfit": character.outfits.get(outfit),
                **_how_drawn(character),
            },
        )

    def _place_inputs(self, place_id: str) -> dict:
        try:
            place = find_place(self.store.spec, place_id)
        except NotFound:
            return {"place": place_id, "missing": True}
        return self._subject_inputs(
            place,
            {"place": place_id},
            {"description": place.description, "kind": place.kind},
        )

    def _illustration_inputs(self, illustration_id: str) -> dict:
        illustration = self.illustration(illustration_id)
        inputs = {
            "description": illustration.description,
            "aspect_ratio": illustration.aspect_ratio,
            "cast": [self._cast_inputs(m.character_id, m.outfit) for m in illustration.cast],
            "style": style_image_fields(self.store.spec.style),
            "prompt_version": PROMPT_VERSION,
        }
        # Only when there is something to say, so that a picture without places and things, or
        # with full references, has exactly the inputs (and fingerprint) it had before they existed.
        if illustration.places:
            inputs["places"] = [self._place_inputs(place_id) for place_id in illustration.places]
        if illustration.reference_detail == "light":
            inputs["reference_detail"] = "light"
        return inputs

    def illustration_fingerprint(self, illustration_id: str) -> str:
        """Inputs of one illustration. Excludes provider, model and narration on purpose.

        The local quality setting is not in it either: it counts only between a picture the local
        engine made and a local book (see `illustration_keys`), so switching providers stales
        nothing."""
        return fingerprint(self._illustration_inputs(illustration_id))

    def illustration_input_parts(self, illustration_id: str) -> dict[str, str]:
        """One hash per input of an illustration (kept with each picture, to explain staleness):
        the description, the shape, the art style, one for each character and one for each place
        or thing in the picture."""
        inputs = self._illustration_inputs(illustration_id)
        cast = inputs.pop("cast")
        places = inputs.pop("places", None)
        parts = {key: fingerprint(value) for key, value in inputs.items()}
        parts.update(_parts_by_subject(cast, "character", "cast"))
        parts["cast"] = fingerprint([e["character"] for e in cast])  # who is in it, and in what order
        if places is not None:
            parts.update(_parts_by_subject(places, "place", "place"))
            parts["places"] = fingerprint([e["place"] for e in places])  # which, in what order
        return parts

    def illustration_keys(
        self, illustration_id: str, metadata: dict, current: str | None = None
    ) -> tuple[str, str]:
        """(made from, now) for one picture of an illustration: equal when it is up to date.

        Both are the illustration fingerprint, unless the picture was made locally at another
        quality than a local book now asks for: then each side also carries its quality."""
        if current is None:
            current = self.illustration_fingerprint(illustration_id)
        recorded = str(metadata.get("fingerprint", ""))  # none recorded never matches
        then, now = recorded_quality(metadata), local_quality(self.store.spec)
        if then is not None and now is not None and then != now:
            return fingerprint([recorded, then]), fingerprint([current, now])
        return recorded, current

    def made_from_current_inputs(
        self, illustration_id: str, metadata: dict, current: str | None = None
    ) -> bool:
        """True when a picture (chosen or not) was made from what the illustration is now."""
        recorded, now = self.illustration_keys(illustration_id, metadata, current)
        return recorded == now

    def illustration_status(self, illustration_id: str) -> Status:
        key = f"{_ILLUSTRATION_PREFIX}{illustration_id}"
        current = self.illustration_fingerprint(illustration_id)
        selected = self.store.selected(key)
        if selected is None:
            return "missing"
        # A candidate without a recorded fingerprint can never match, so it reads as stale.
        recorded, now = self.illustration_keys(illustration_id, selected.metadata, current)
        return self._status(key, recorded, now, selected.id)

    def _changed_inputs(self, illustration_id: str) -> tuple[list[str], bool] | None:
        """For a stale chosen picture: the input parts that changed since it was made (see
        `illustration_input_parts`), and whether the local quality setting changed. None when the
        picture is not stale, or was made before its parts were kept."""
        if self.illustration_status(illustration_id) != "stale":
            return None
        selected = self.store.selected(f"{_ILLUSTRATION_PREFIX}{illustration_id}")
        assert selected is not None
        made_from = selected.metadata.get("fingerprint_parts")
        if not isinstance(made_from, dict):  # made before the inputs were kept
            return None
        current = self.illustration_input_parts(illustration_id)
        then, now = recorded_quality(selected.metadata), local_quality(self.store.spec)
        changed = [
            key for key in dict.fromkeys([*current, *made_from]) if current.get(key) != made_from.get(key)
        ]
        # a part present on one side only (a character, place or thing added or taken out)
        # counts as a change of who or what is in the picture
        changed = [
            _subject_list(key) if _subject_key(key) and not (key in current and key in made_from) else key
            for key in changed
        ]
        return list(dict.fromkeys(changed)), then is not None and now is not None and then != now

    def illustration_stale_reason(self, illustration_id: str) -> str | None:
        """Why the chosen picture is stale, in words for the author; None unless it is."""
        if self.illustration_status(illustration_id) != "stale":
            return None
        found = self._changed_inputs(illustration_id)
        if found is None:
            return "This picture was made before the scene, its characters or the art style changed."
        keys, quality = found
        names = {s.id: s.name for s in all_subjects(self.store.spec)}
        changed: list[str] = ["quality setting"] if quality else []
        for key in keys:
            if key == "description":
                changed.append("scene description")
            elif key == "aspect_ratio":
                changed.append("picture shape")
            elif key == "style":
                changed.append("art style")
            elif _subject_key(key):  # the same character, place or thing, changed
                who = key.split(":", 1)[1]
                changed.append(f"look of {names.get(who, who)}")
            elif key == "cast":
                changed.append("characters in the scene")
            elif key == "places":
                changed.append("places and things in the scene")
            elif key == "reference_detail":
                changed.append("number of reference images")
        if not changed:
            return "This picture was made before the scene, its characters or the art style changed."
        return f"The {_join(list(dict.fromkeys(changed)))} changed after this picture was made."

    def illustration_stale_by(self, illustration_id: str) -> list[str]:
        """Who a stale chosen picture is stale by: the ids of the subjects in it whose look changed
        since it was made, then `STALE_OTHER` when something else changed too (its description,
        shape or cast, the art style, the quality setting). Empty unless it is stale."""
        if self.illustration_status(illustration_id) != "stale":
            return []
        found = self._changed_inputs(illustration_id)
        if found is None:
            return [STALE_OTHER]
        keys, quality = found
        subjects = [key.split(":", 1)[1] for key in keys if _subject_key(key)]
        other = quality or any(not _subject_key(key) for key in keys) or not subjects
        return subjects + ([STALE_OTHER] if other else [])

    # -------------------------------------------------------------------- candidates

    def candidate_is_stale(self, candidate: Candidate) -> bool:
        """True when what the candidate was made from has changed since.

        A picture is judged by the illustration's inputs. A design or a view is judged under the
        image provider it was made under (`staleness.made_with`), as approving it judges it: one
        an older BookCreator made with OpenAI keeps the photo rule it was made by, and a new one
        is local. A candidate whose character or picture is gone is not stale."""
        target = Target.parse(candidate.target)
        try:
            if target.kind == "illustration":
                return not self.made_from_current_inputs(target.id, candidate.metadata)
            current = self.reference_inputs_fingerprint(
                target.id, made_with(self.store.spec, candidate.metadata)
            )
        except BookError:
            return False  # the character or picture it belonged to is gone
        return candidate.metadata.get("fingerprint") != current

    # ---------------------------------------------------------------------- progress

    def _story_written(self) -> bool:
        """A story with beats; an outline alone is only the first half of the Story step."""
        draft = self.story
        return draft is not None and bool(draft.beats)

    def progress(self) -> dict:
        """Where the book stands: the next unfinished step and a one-line label for it."""
        characters = self.store.spec.characters
        ref_statuses = [self.references_status(c.id) for c in characters]
        # A place or thing holds the book back only while a planned picture shows it and it has no
        # usable look (that picture would be refused); any other is optional.
        place_statuses = [self.references_status(p.id) for p in self.store.spec.places]
        plan = self.plan
        ill_statuses = [self.illustration_status(i.id) for i in plan.illustrations] if plan else []

        usable = ("fresh", "accepted")
        chars_ready = sum(s in usable for s in ref_statuses)
        chosen = sum(s in usable for s in ill_statuses)
        stale = sum(s == "stale" for s in ref_statuses + place_statuses + ill_statuses)
        shown = {p for i in plan.illustrations for p in i.places} if plan else set()
        needed = [s for p, s in zip(self.store.spec.places, place_statuses, strict=True) if p.id in shown]
        places_ready = sum(s in usable for s in needed)

        if not self._story_written():
            step, done, total, label = "story", 0, 1, "Write the story"
        elif plan is None:
            step, done, total, label = "pages", 0, 1, "Plan the pages"
        elif chars_ready < len(characters):
            step, done, total = "characters", chars_ready, len(characters)
            label = f"Characters {done}/{total} ready"
        elif places_ready < len(needed):
            step, done, total = "places", places_ready, len(needed)
            label = f"Places & things {done}/{total} ready"
        elif chosen < len(ill_statuses):
            step, done, total = "illustrations", chosen, len(ill_statuses)
            label = f"Illustrations {done}/{total} chosen"
        else:
            # Nothing in the store records unfinished layout, so a complete book is ready to export.
            step, done, total, label = "export", chosen, len(ill_statuses), "Ready to export"

        return {"step": step, "chosen": done, "total": total, "stale": stale, "label": label}


def candidate_is_stale(view: StalenessView, candidate: Candidate) -> bool:
    """True when what `candidate` was made from has changed since (see
    `StalenessView.candidate_is_stale` for how designs and views are judged)."""
    return view.candidate_is_stale(candidate)
