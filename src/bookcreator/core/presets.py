"""Small explicit art presets; publication format is independent of art style."""
from bookcreator.core.models import BookSpec

STYLES = {
    "soft_storybook": "gentle hand-painted backgrounds, simple shapes, soft linework, flat storybook illustration",
    "watercolor": "watercolor illustration, delicate pigment washes, textured paper, expressive shapes",
    "ink_comic": "clean ink illustration, confident contours, cel shading, strong readable silhouettes",
    "custom": "",
}
NEGATIVE = "photorealistic, deformed anatomy, watermark, letters, captions, speech bubbles, typography"


def resolve_style(spec: BookSpec) -> dict:
    return {"description": ", ".join(filter(None, [STYLES[spec.style.preset], spec.style.description,
              "palette: " + ", ".join(spec.style.palette) if spec.style.palette else ""])), "negative": NEGATIVE}
