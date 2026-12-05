"""Validated narrative and publication planning, with immutable review revisions."""
import json
import re

from bookcreator.core.models import BookSpec, Script, PublicationPlan, Illustration, Bubble, validate_plan
from bookcreator.core.store import Project, ProjectError, fingerprint, uid, write_json
from bookcreator.text.base import TextBackend


class StoryError(ProjectError):
    pass


def extract_json(reply: str):
    fenced = re.search(r"```(?:json)?\s*(.*?)```", reply, re.S)
    text = fenced.group(1) if fenced else reply
    start = text.find("{")
    if start < 0:
        raise ValueError("expected a JSON object")
    return json.JSONDecoder().raw_decode(text[start:])[0]


def ask(backend: TextBackend, system: str, prompt: str, parse):
    correction = ""
    for _ in range(3):
        reply = backend.complete(system, prompt + correction)
        try:
            return parse(extract_json(reply))
        except (ValueError, KeyError, TypeError) as error:
            correction = f"\nYour previous reply was rejected: {str(error)[:2000]}. Return corrected JSON only."
    raise StoryError(f"Story generation could not satisfy the book settings. {correction}")


def complete_plan(spec: BookSpec, plan: PublicationPlan) -> PublicationPlan:
    plan = plan.model_copy(deep=True)
    for page in plan.pages:
        for panel in page.panels:
            if not panel.bubbles:
                panel.bubbles = [Bubble(id=f"{panel.id[:65]}-speech-{i}", dialog_index=i,
                    x=.04 if i % 2 == 0 else .52, y=.04 + (i // 2) * .23,
                    width=.44, height=.2, tail_x=.3 if i % 2 == 0 else .7)
                    for i in range(min(len(panel.dialog), 4))]
    first = plan.illustrations[0] if plan.illustrations else None
    if spec.publication.cover and not any(i.kind == "cover" for i in plan.illustrations):
        plan.illustrations.append(Illustration(id="cover", kind="cover",
            setting=first.setting if first else "gentle story setting",
            action="Dedicated cover illustration introducing the adventure, generous clear space for the title",
            characters=first.characters if first else [], aspect_ratio=1 if spec.publication.page_size == "square21" else .707))
    if spec.publication.back_cover and not any(i.kind == "back_cover" for i in plan.illustrations):
        plan.illustrations.append(Illustration(id="back-cover", kind="back_cover", setting=first.setting if first else "",
                                             action="Quiet closing landscape", aspect_ratio=1))
    return plan


def generate_story(spec: BookSpec, backend: TextBackend) -> tuple[dict, Script, PublicationPlan]:
    if not spec.story.premise.strip():
        raise StoryError("Add a story premise before generating")
    system = ("You are an illustrated-book author and art director. Return only valid JSON. "
              "Write age-appropriate, engaging prose with a coherent beginning, development and ending. "
              "Do not repeat appearance descriptions in narration. Use only declared character IDs; "
              "do not invent recurring characters. All narration/dialogue uses the requested language; "
              "all visual setting/action/framing descriptions use English. No text inside generated artwork.")
    context = {"book": spec.book.model_dump(), "story": spec.story.model_dump(),
               "characters": [{k: v for k, v in c.model_dump().items() if k != "reference_photos"} for c in spec.characters],
               "world": spec.world.model_dump(), "publication": spec.publication.model_dump()}
    header = json.dumps(context, ensure_ascii=False)

    def outline_parser(value):
        if not isinstance(value, dict) or not isinstance(value.get("title"), str):
            raise ValueError("expected title and beats")
        beats = value.get("beats")
        if not isinstance(beats, list) or not beats or not all(isinstance(b, str) and b.strip() for b in beats):
            raise ValueError("beats must be a nonempty list of strings")
        return value

    outline = ask(backend, system, header + "\nPropose a story outline suitable for the page count. "
                  'Reply as {"title": "suggested title", "beats": ["story event", ...]}.', outline_parser)
    schema = {"script": Script.model_json_schema(), "plan": PublicationPlan.model_json_schema()}
    instruction = ("\nCreate {script: ..., plan: ...} conforming to these JSON schemas. "
        "Exactly the configured content page count; covers/title/dedication are added separately. "
        "Use stable short IDs. Every story beat must appear in panels in narrative order. "
        "For picture books use enabled templates, one panel per page/spread; facing_pages consumes two pages. "
        "For comics use comic_1 through comic_4 matching panel counts and the configured range. "
        "Panel narration/dialogue is the actual typeset text; keep it short enough to read easily. "
        "Each panel references an illustration. Each illustration depicts one concrete action; "
        "include character_id, outfit and normalized x/y for each visible cast member. "
        "Empty establishing images are allowed. Leave bubbles empty; the editor will place initial bubbles. "
        "Do not put covers in plan.pages. Include no source photo paths. "
        + ("Maximum three human characters per illustration for the selected local provider. " if spec.generation.images.provider == "local" else ""))

    def parse(value):
        script = Script.model_validate(value["script"])
        plan = complete_plan(spec, PublicationPlan.model_validate(value["plan"]))
        validate_plan(spec, script, plan)
        if spec.generation.images.provider == "local":
            cast = {c.id: c for c in spec.characters}
            for image in plan.illustrations:
                if len(image.characters) > 3 or any(cast[c.character_id].kind != "human" for c in image.characters):
                    raise ValueError("Local illustration supports up to three human characters")
        return script, plan

    script, plan = ask(backend, system, header + "\nOutline: " + json.dumps(outline, ensure_ascii=False)
                       + instruction + json.dumps(schema), parse)
    return outline, script, plan


def save_story(project: Project, outline: dict, script: Script, plan: PublicationPlan) -> str:
    project.check_write()
    validate_plan(project.spec, script, plan)
    revision = uid()
    values = {"outline": outline, "script": script.model_dump(mode="json"), "plan": plan.model_dump(mode="json")}
    for kind, value in values.items():
        write_json(project.path(f"revisions/{kind}/{revision}.json"), value)
    project.manifest.revisions.update({kind: revision for kind in values})
    project.save_manifest()
    return revision


def story_digest(project: Project) -> str:
    return fingerprint({"script": project.read_revision("script"), "plan": project.read_revision("plan"),
        "story": project.spec.story.model_dump(), "language": project.spec.book.language,
        "audience": project.spec.book.audience_age, "publication": project.spec.publication.model_dump()})


def approve_story(project: Project) -> None:
    script, plan = project.read_revision("script"), project.plan()
    if not script or plan is None:
        raise StoryError("Generate a story first")
    validate_plan(project.spec, Script.model_validate(script), plan)
    project.manifest.approvals["story"] = story_digest(project)
    project.save_manifest()


def story_approved(project: Project) -> bool:
    return project.manifest.approvals.get("story") == story_digest(project)


def pilot_ids(project: Project) -> list[str]:
    plan = project.plan()
    images = [i for i in plan.illustrations if i.kind == "scene"] if plan else []
    chosen = []
    # Prefer varied compositions and the most demanding shared scene.
    for image in sorted(images, key=lambda i: len(i.characters), reverse=True)[:1] + images[::max(1, len(images) // 3)]:
        if image.id not in chosen:
            chosen.append(image.id)
    return chosen[:project.spec.generation.images.pilot_illustrations]


def approve_pilot(project: Project) -> None:
    ids = pilot_ids(project)
    if not ids or not all(project.selection_fresh(i) for i in ids):
        raise ProjectError("Choose a current image for every pilot illustration before approving")
    project.manifest.approvals["pilot"] = fingerprint({i: project.current_fingerprint(i) for i in ids})
    project.save_manifest()


def pilot_approved(project: Project) -> bool:
    ids = pilot_ids(project)
    return bool(ids) and project.manifest.approvals.get("pilot") == fingerprint({i: project.current_fingerprint(i) for i in ids})
