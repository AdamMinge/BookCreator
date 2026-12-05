"""Canonical character designs, reference approval, and portable packages."""
import io
import json
import zipfile
from pathlib import Path

from PIL import Image

from bookcreator.core.generation import Capabilities, ImageRequest, Reference, dimensions
from bookcreator.core.models import Character, Illustration
from bookcreator.core.presets import resolve_style
from bookcreator.core.store import Project, ProjectError, atomic_write, file_hash, fingerprint, uid

VIEWS = {"face": "clear front-facing head-and-shoulders portrait",
         "body": "full body standing, show the complete outfit and shoes",
         "three_quarter": "three-quarter view, same face, hairstyle, body proportions and outfit"}


def get_character(project: Project, character_id: str) -> Character:
    for character in project.spec.characters:
        if character.id == character_id:
            return character
    raise ProjectError(f"Unknown character: {character_id}")


def identity_signature(project: Project, character: Character) -> str:
    return fingerprint({"description": character.description, "kind": character.kind,
                        "outfits": character.outfits, "style": resolve_style(project.spec)})


def character_ready(project: Project, character_id: str) -> bool:
    character = get_character(project, character_id)
    state = project.manifest.characters.get(character_id, {})
    if state.get("signature") != identity_signature(project, character):
        return False
    refs = state.get("references", {})
    return all(role in refs and project.path(refs[role]).is_file()
               and file_hash(project.path(refs[role])) == state.get("hashes", {}).get(role)
               for role in ["canonical", *VIEWS])


def reference(project: Project, path: str, character_id: str, purpose: str, x: float = .5) -> Reference:
    resolved = project.path(path)
    return Reference(path=str(resolved), character_id=character_id, purpose=purpose, sha256=file_hash(resolved), x=x)


def _request(project: Project, prompt: str, refs: list[Reference], kinds: list[str], operation: str,
             aspect: float = 1, digest: str = "", seed: int | None = None) -> ImageRequest:
    settings = project.spec.generation.images
    w, h = dimensions(aspect, settings.provider)
    style = resolve_style(project.spec)
    request = ImageRequest(operation=operation, prompt=prompt + ". Visual style: " + style["description"],
                           negative=style["negative"], provider=settings.provider, references=refs,
                           character_kinds=kinds, width=w, height=h, seed=seed,
                           options=getattr(settings, settings.provider).model_dump(), fingerprint=digest)
    Capabilities.for_provider(settings.provider).validate(request)
    return request


def design_requests(project: Project, character_id: str) -> list[ImageRequest]:
    char = get_character(project, character_id)
    if not char.description.strip():
        raise ProjectError("Add an appearance description before generating a character")
    refs = [reference(project, path, char.id, "source photo") for path in char.reference_photos]
    if project.spec.generation.images.provider == "local":
        # The local face adapter accepts one reference per identity, not a photo collage.
        refs = refs[:1]
    prompt = (f"Design {char.name}, {char.description}. Wearing {char.outfits[char.default_outfit]}. "
              "A single character, three-quarter full body, face clearly visible, plain light background. "
              "No labels, no text, no duplicate figures.")
    digest = identity_signature(project, char)
    return [_request(project, prompt, refs, [char.kind], "design", digest=digest)
            for _ in range(project.spec.generation.images.character_candidates)]


def reference_requests(project: Project, character_id: str, canonical_candidate_id: str) -> list[ImageRequest]:
    char = get_character(project, character_id)
    canonical = project.candidate(canonical_candidate_id)
    if canonical.illustration_id != f"design-{character_id}":
        raise ProjectError("Select a design belonging to this character")
    ref = reference(project, canonical.path, char.id, "approved canonical design")
    return [_request(project, f"Depict exactly the referenced {char.name}: {char.description}. "
                     f"Wearing {char.outfits[char.default_outfit]}. {description}. Plain light background, one figure.",
                     [ref], [char.kind], "reference", digest=identity_signature(project, char))
            for description in VIEWS.values()]


def approve_character(project: Project, character_id: str, references: dict[str, str]) -> str:
    project.check_write()
    char = get_character(project, character_id)
    if set(references) != {"canonical", *VIEWS}:
        raise ProjectError("Select a canonical design, face, full body and three-quarter reference")
    checked = {}
    for role, candidate_id in references.items():
        item = project.candidate(candidate_id)
        expected = f"design-{character_id}" if role == "canonical" else f"ref-{character_id}-{role}"
        if item.illustration_id != expected:
            raise ProjectError(f"The {role} reference belongs to another character or view")
        checked[role] = item
    revision = uid("identity")
    paths = {}
    for role, item in checked.items():
        rel = f"assets/characters/{char.id}/{revision}/{role}.png"
        project.import_asset(project.path(item.path), rel)
        paths[role] = rel
    project.manifest.characters[char.id] = {"revision": revision, "references": paths,
        "hashes": {role: file_hash(project.path(path)) for role, path in paths.items()},
        "signature": identity_signature(project, char), "candidates": dict(references)}
    project.save_manifest()
    return revision


def scene_request(project: Project, illustration: Illustration) -> ImageRequest:
    refs, kinds, descriptions = [], [], []
    for member in illustration.characters:
        char = get_character(project, member.character_id)
        if not character_ready(project, char.id):
            raise ProjectError(f"Approve current character references for {char.name} before illustrating")
        if member.outfit not in char.outfits:
            raise ProjectError(f"Unknown outfit for {char.name}: {member.outfit}")
        paths = project.manifest.characters[char.id]["references"]
        roles = ["face"] if project.spec.generation.images.provider == "local" else ["face", "body", "three_quarter"]
        refs.extend(reference(project, paths[role], char.id, role, member.x) for role in roles)
        kinds.append(char.kind)
        position = "left" if member.x < .4 else "right" if member.x > .6 else "center"
        descriptions.append(f"{char.id} ({char.name}) on the {position}: {char.description}; outfit: {char.outfits[member.outfit]}")
    world = "; ".join(item.description for item in [*project.spec.world.locations, *project.spec.world.props])
    prompt = f"{illustration.framing}. {illustration.setting}. {illustration.action}. " + "; ".join(descriptions)
    if world:
        prompt += ". Continuity details: " + world
    prompt += ". Preserve each referenced character's identity. Leave clear space for later typeset text; render no text."
    return _request(project, prompt, refs, kinds, "cover" if illustration.kind != "scene" else "scene",
                    illustration.aspect_ratio, project.current_fingerprint(illustration.id), illustration.seed)


def export_character(project: Project, character_id: str, destination: Path) -> None:
    char = get_character(project, character_id)
    if not character_ready(project, char.id):
        raise ProjectError("Approve the character references before exporting")
    state = project.manifest.characters[char.id]
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        clean = char.model_copy(update={"reference_photos": []})
        archive.writestr("character.json", json.dumps({"version": 2, "character": clean.model_dump(),
                          "signature": state["signature"]}, ensure_ascii=False))
        for role, path in state["references"].items():
            archive.writestr(f"references/{role}.png", project.path(path).read_bytes())
    atomic_write(destination, out.getvalue())


def import_character(project: Project, source: Path) -> str:
    project.check_write()
    allowed = {"character.json", *(f"references/{role}.png" for role in ["canonical", *VIEWS])}
    try:
        with zipfile.ZipFile(source) as archive:
            names = archive.namelist()
            if set(names) != allowed or len(names) != len(allowed) or sum(i.file_size for i in archive.infolist()) > 100_000_000:
                raise ValueError("unexpected package entries or size")
            data = json.loads(archive.read("character.json"))
            if data.get("version") != 2:
                raise ValueError("unsupported package version")
            char = Character.model_validate(data["character"])
            char.reference_photos = []
            images = {role: archive.read(f"references/{role}.png") for role in ["canonical", *VIEWS]}
            for raw in images.values():
                with Image.open(io.BytesIO(raw)) as image:
                    image.verify()
    except (OSError, ValueError, KeyError, zipfile.BadZipFile) as e:
        raise ProjectError(f"Invalid character package: {e}") from e
    existing = {c.id for c in project.spec.characters}
    base = char.id
    counter = 2
    while char.id in existing:
        char.id = f"{base[:80]}-{counter}"
        counter += 1
    revision = uid("identity")
    paths = {role: f"assets/characters/{char.id}/{revision}/{role}.png" for role in images}
    for role, raw in images.items():
        atomic_write(project.path(paths[role]), raw)
    spec = project.spec.model_copy(deep=True)
    spec.characters.append(char)
    project.save_spec(spec)
    project.manifest.characters[char.id] = {"revision": revision, "references": paths,
        "hashes": {r: file_hash(project.path(p)) for r, p in paths.items()}, "signature": data["signature"]}
    project.save_manifest()
    return char.id
