"""Reading photos (format sniffed from content) and cropping a face reference from them."""
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageOps, UnidentifiedImageError

_FACE_EXPAND = 2.2  # crop side = detected face side * this, to include hair and shoulders


def open_image(path: Path) -> Image.Image:
    """Open any readable image as RGB, whatever its file extension says."""
    try:
        with Image.open(path) as img:
            return ImageOps.exif_transpose(img).convert("RGB")
    except (UnidentifiedImageError, OSError, ValueError) as e:
        raise ValueError(f"cannot read image {path}: {e}") from e


def _center_square(img: Image.Image) -> Image.Image:
    w, h = img.size
    s = min(w, h)
    left, top = (w - s) // 2, (h - s) // 2
    return img.crop((left, top, left + s, top + s))


def crop_face(img: Image.Image) -> tuple[Image.Image, bool]:
    """Return (square crop around the largest face, True), or (centre crop, False) if none found."""
    gray = cv2.cvtColor(np.array(img.convert("RGB")), cv2.COLOR_RGB2GRAY)
    cascade = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
    faces = cascade.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=5, minSize=(40, 40))
    if len(faces) == 0:
        return _center_square(img), False
    x, y, w, h = max(faces, key=lambda f: f[2] * f[3])
    iw, ih = img.size
    side = int(min(max(w, h) * _FACE_EXPAND, iw, ih))
    cx, cy = x + w // 2, y + h // 2
    left = min(max(cx - side // 2, 0), iw - side)
    top = min(max(cy - side // 2, 0), ih - side)
    return img.crop((left, top, left + side, top + side)), True
