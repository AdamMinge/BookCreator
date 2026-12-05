from pathlib import Path

import pytest
from PIL import Image

from bookcreator.imageio import crop_face, detect_face, face_crop_box, open_image

DATA = Path(__file__).parent / "data"


def test_open_image_ignores_extension(tmp_path):
    for fmt in ("WEBP", "PNG"):
        p = tmp_path / f"{fmt}.jpg"
        Image.new("RGB", (20, 10), "red").save(p, format=fmt)
        img = open_image(p)
        assert img.size == (20, 10) and img.mode == "RGB"


def test_open_image_garbage_raises_valueerror_with_path(tmp_path):
    p = tmp_path / "broken.jpg"
    p.write_bytes(b"not an image at all")
    with pytest.raises(ValueError, match="broken.jpg"):
        open_image(p)


def test_crop_face_no_face_falls_back_to_center_crop():
    img = Image.new("RGB", (400, 200), (128, 128, 128))
    crop, found = crop_face(img)
    assert found is False
    assert crop.size[0] == crop.size[1] == 200


@pytest.mark.skipif(not (DATA / "face_offcenter.png").exists(), reason="drop a face photo in tests/data/")
def test_crop_face_offcenter_face():
    img = Image.open(DATA / "face_offcenter.png").convert("RGB")
    crop, found = crop_face(img)
    assert found is True
    assert abs(crop.size[0] - crop.size[1]) <= 1
    assert crop.size[0] < img.size[0]


@pytest.mark.skipif(not (DATA / "face.png").exists(), reason="drop a face photo in tests/data/")
def test_crop_face_centered_photo():
    img = Image.open(DATA / "face.png").convert("RGB")
    crop, found = crop_face(img)
    assert found is True


@pytest.mark.skipif(not (DATA / "face_offcenter.png").exists(), reason="drop a face photo in tests/data/")
def test_detect_face_finds_the_real_face_not_a_false_positive():
    # face_offcenter.png: the face is at roughly x 729-983, y 81-406 in a 1400x700 image
    x, y, w, h = detect_face(Image.open(DATA / "face_offcenter.png").convert("RGB"))
    assert 760 < x + w / 2 < 950 and 150 < y + h / 2 < 330


def test_face_crop_box_contains_face_and_stays_inside_image():
    left, top, right, bottom = face_crop_box((729, 81, 254, 325), (1400, 700))
    assert left <= 729 and right >= 729 + 254 and top >= 0 and bottom <= 700
    assert right - left == bottom - top


def test_detect_face_none_on_blank():
    assert detect_face(Image.new("RGB", (300, 300), (120, 120, 120))) is None
