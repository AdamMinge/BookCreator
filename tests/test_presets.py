import logging

import pytest

from bookcreator.presets.loader import (
    PresetError,
    delete_user_preset,
    list_formats,
    list_styles,
    save_user_format,
    save_user_style,
)

STYLE_IDS = {"anime-film", "watercolor", "storybook", "ink-comic", "flat-vector"}


def test_builtins_load(tmp_path):
    styles = list_styles(tmp_path)
    formats = list_formats(tmp_path)
    assert {s.id for s in styles} == STYLE_IDS
    assert len(formats) == 3
    by_id = {f.id: f for f in formats}
    assert by_id["a4-comic"].kind == "comic"
    assert by_id["square-picture-book"].page_sizes["21x21"] == (210, 210)
    assert by_id["square-picture-book"].templates == [
        "image_above_text",
        "image_beside_text",
        "full_page_caption",
        "spread",
    ]
    assert by_id["a4-picture-book"].templates == by_id["square-picture-book"].templates
    assert by_id["a4-comic"].templates == ["comic_1", "comic_2", "comic_3", "comic_4"]
    assert all(s.sample == f"samples/{s.id}.png" for s in styles)


def test_user_preset_overrides_and_appears(tmp_path):
    builtin = next(s for s in list_styles(tmp_path) if s.id == "watercolor")
    save_user_style(tmp_path, builtin.model_copy(update={"name": "My Watercolor"}))
    save_user_style(tmp_path, builtin.model_copy(update={"id": "my-style", "name": "Mine"}))
    styles = {s.id: s for s in list_styles(tmp_path)}
    assert styles["watercolor"].name == "My Watercolor"
    assert "my-style" in styles
    assert len(styles) == 6
    # deleting the user override reverts to the built-in
    delete_user_preset(tmp_path, "style", "watercolor")
    assert {s.id: s for s in list_styles(tmp_path)}["watercolor"].name == builtin.name


def test_user_format_roundtrip(tmp_path):
    fmt = next(f for f in list_formats(tmp_path) if f.id == "a4-comic")
    save_user_format(tmp_path, fmt.model_copy(update={"id": "my-comic"}))
    assert "my-comic" in {f.id for f in list_formats(tmp_path)}
    delete_user_preset(tmp_path, "format", "my-comic")
    assert "my-comic" not in {f.id for f in list_formats(tmp_path)}


def test_cannot_delete_builtin(tmp_path):
    with pytest.raises(PresetError):
        delete_user_preset(tmp_path, "style", "watercolor")
    with pytest.raises(PresetError):
        delete_user_preset(tmp_path, "format", "a4-comic")


def test_delete_rejects_path_ids_and_unknown(tmp_path):
    with pytest.raises(PresetError):
        delete_user_preset(tmp_path, "style", "../x")
    with pytest.raises(PresetError):
        delete_user_preset(tmp_path, "style", "nothing-here")


def test_invalid_user_file_is_skipped_with_warning(tmp_path, caplog):
    (tmp_path / "styles").mkdir()
    (tmp_path / "styles" / "broken.yaml").write_text("id: [unclosed\n  : :")
    (tmp_path / "styles" / "wrong-shape.yaml").write_text("id: wrong-shape\nbogus: 1\n")
    with caplog.at_level(logging.WARNING):
        styles = list_styles(tmp_path)
    assert {s.id for s in styles} == STYLE_IDS
    assert "broken.yaml" in caplog.text
    assert "wrong-shape.yaml" in caplog.text


def test_save_revalidates_preset(tmp_path):
    import pydantic

    user = tmp_path / "user"
    style = list_styles(tmp_path)[0]
    fmt = list_formats(tmp_path)[0]
    with pytest.raises(pydantic.ValidationError):
        save_user_style(user, style.model_copy(update={"id": "../x"}))
    with pytest.raises(pydantic.ValidationError):
        save_user_format(user, fmt.model_copy(update={"id": "../x"}))
    assert not user.exists()
    assert not (tmp_path / "x.yaml").exists()
