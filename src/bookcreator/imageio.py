"""Reading photos (format sniffed from content) and cropping a face reference from them."""
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageOps, UnidentifiedImageError

_FACE_EXPAND = 2.2  # crop side = detected face side * this, to include hair and shoulders
_MODEL = Path(__file__).parent / "models" / "face_detection_yunet_2023mar.onnx"
_MAX_SIDE = 1600  # detect on a downscaled copy; plenty for a face and keeps it fast


def open_image(path: Path) -> Image.Image:
    """Open any readable image as RGB, whatever its file extension says."""
    try:
        with Image.open(path) as img:
            return ImageOps.exif_transpose(img).convert("RGB")
    except (UnidentifiedImageError, OSError, ValueError) as e:
        raise ValueError(f"cannot read image {path}: {e}") from e


def detect_face(img: Image.Image) -> tuple[int, int, int, int] | None:
    """Largest face as (x, y, w, h) in the image's own pixels, or None. Uses the YuNet detector."""
    scale = min(1.0, _MAX_SIDE / max(img.size))
    small = img.resize((round(img.width * scale), round(img.height * scale))) if scale < 1 else img
    bgr = cv2.cvtColor(np.array(small.convert("RGB")), cv2.COLOR_RGB2BGR)
    h, w = bgr.shape[:2]
    detector = cv2.FaceDetectorYN.create(str(_MODEL), "", (w, h), score_threshold=0.7)
    _, faces = detector.detect(bgr)
    if faces is None or len(faces) == 0:
        return None
    x, y, fw, fh = max(faces, key=lambda f: f[2] * f[3])[:4]
    return tuple(int(round(v / scale)) for v in (x, y, fw, fh))


def face_crop_box(face: tuple[int, int, int, int], size: tuple[int, int]) -> tuple[int, int, int, int]:
    """Square box around the face (with room for hair and shoulders), kept inside the image."""
    x, y, w, h = face
    iw, ih = size
    side = int(min(max(w, h) * _FACE_EXPAND, iw, ih))
    cx, cy = x + w // 2, y + h // 2
    left = min(max(cx - side // 2, 0), iw - side)
    top = min(max(cy - side // 2, 0), ih - side)
    return left, top, left + side, top + side


def crop_face(img: Image.Image) -> tuple[Image.Image, bool]:
    """Return (square crop around the largest face, True), or (centre crop, False) if none found."""
    face = detect_face(img)
    if face is None:
        w, h = img.size
        s = min(w, h)
        left, top = (w - s) // 2, (h - s) // 2
        return img.crop((left, top, left + s, top + s)), False
    return img.crop(face_crop_box(face, img.size)), True
