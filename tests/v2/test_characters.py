import json
import zipfile

import pytest
from PIL import Image

from bookcreator.core.models import BookSpec, Illustration
from bookcreator.core.store import Project, ProjectError


def character_project(tmp_path):
    return Project.create(tmp_path / "book", BookSpec.model_validate({"characters": [{"id": "max", "name": "Max", "description": "Curly hair"}]}))


def references(p, tmp_path, color="red"):
    source = tmp_path / (color + ".png")
    Image.new("RGB", (40, 40), color).save(source)
    return {role: p.add_candidate("design-max" if role == "canonical" else f"ref-max-{role}", source,
                                 {"fingerprint": "identity"}).id
            for role in ["canonical", "face", "body", "three_quarter"]}


def test_approved_references_drive_scenes_and_invalidation(tmp_path):
    from bookcreator.core.characters import approve_character, scene_request
    p = character_project(tmp_path)
    image = Illustration.model_validate({"id": "scene1", "characters": [{"character_id": "max"}]})
    p.save_revision("plan", {"pages": [], "illustrations": [image.model_dump()]})
    approve_character(p, "max", references(p, tmp_path))
    a = scene_request(p, image)
    assert a.references[0].purpose == "face"
    assert Image.open(a.references[0].path).getpixel((0, 0)) == (255, 0, 0)
    approve_character(p, "max", references(p, tmp_path, "blue"))
    b = scene_request(p, image)
    assert a.fingerprint != b.fingerprint
    assert a.references[0].sha256 != b.references[0].sha256
    p.close()


def test_description_only_and_supplementary_views_use_canonical(tmp_path):
    from bookcreator.core.characters import design_requests, reference_requests
    p = character_project(tmp_path)
    designs = design_requests(p, "max")
    assert len(designs) == 3
    assert all(not d.references and "Curly hair" in d.prompt for d in designs)
    canonical = references(p, tmp_path)["canonical"]
    views = reference_requests(p, "max", canonical)
    assert len(views) == 3
    assert all(v.references[0].path == str(p.path(p.candidate(canonical).path)) for v in views)
    p.close()


def test_reusable_character_is_independent_snapshot(tmp_path):
    from bookcreator.core.characters import approve_character, export_character, import_character
    p = character_project(tmp_path)
    approve_character(p, "max", references(p, tmp_path))
    package = tmp_path / "max.bookcharacter"
    export_character(p, "max", package)
    q = Project.create(tmp_path / "other", BookSpec())
    imported = import_character(q, package)
    assert imported == "max"
    path = q.path(q.manifest.characters["max"]["references"]["face"])
    assert path.is_file() and path.is_relative_to(q.root)
    p.path(p.manifest.characters["max"]["references"]["face"]).unlink()
    assert path.is_file()
    p.close()
    q.close()


def test_malicious_package_fails_before_writes(tmp_path):
    from bookcreator.core.characters import import_character
    p = character_project(tmp_path)
    path = tmp_path / "malicious.zip"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("../../outside", "bad")
        z.writestr("character.json", json.dumps({"character": {"id": "evil", "name": "Evil"}}))
    with pytest.raises(ProjectError):
        import_character(p, path)
    assert [c.id for c in p.spec.characters] == ["max"]
    assert not (tmp_path / "outside").exists()
    p.close()
