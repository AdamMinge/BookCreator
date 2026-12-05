import math
from dataclasses import dataclass

IMAGE_FRACTION = 0.7  # the picture fills the top 70% of the page; text gets the rest

# SDXL-friendly (width, height) pairs, all multiples of 64 and about 1 megapixel.
_BUCKETS = [(1024, 1024), (1152, 896), (1216, 832), (1344, 768), (1536, 640),
            (896, 1152), (832, 1216), (768, 1344)]


@dataclass(frozen=True)
class PageSpec:
    width_mm: float
    height_mm: float
    bleed_mm: float = 3.0
    dpi: int = 300

    @property
    def full_width_mm(self) -> float:
        return self.width_mm + 2 * self.bleed_mm

    @property
    def full_height_mm(self) -> float:
        return self.height_mm + 2 * self.bleed_mm

    @property
    def image_height_mm(self) -> float:
        """Height of the picture area, including the top bleed."""
        return self.height_mm * IMAGE_FRACTION + self.bleed_mm


PAGE_SIZES = {"square21": PageSpec(210, 210), "a5": PageSpec(148, 210)}


def image_size_for(page: PageSpec) -> tuple[int, int]:
    aspect = page.full_width_mm / page.image_height_mm
    return min(_BUCKETS, key=lambda b: abs(math.log(b[0] / b[1]) - math.log(aspect)))
