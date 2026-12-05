"""Picture-book layout: picture on top, story text below. All text is typeset here, never drawn by the model."""
import html
from pathlib import Path

from PIL import Image

from bookcreator.layout.pages import PAGE_SIZES, IMAGE_FRACTION, PageSpec
from bookcreator.project import BookProject, ProjectError
from bookcreator.schemas import Scene

_FONTS = Path(__file__).parent / "fonts"
_NORMAL_MAX, _MEDIUM_MAX = 160, 320  # characters of narration+dialog per page


def _size_class(scene: Scene) -> str:
    n = len(scene.narration) + sum(len(d.speaker) + len(d.text) + 3 for d in scene.dialog)
    return "size-normal" if n <= _NORMAL_MAX else "size-medium" if n <= _MEDIUM_MAX else "size-small"


def render_page_html(scene: Scene, image_src: str, page: PageSpec) -> str:
    e = html.escape
    dialog = "".join(
        f'<p class="line"><span class="who">{e(d.speaker)}:</span> &ldquo;{e(d.text)}&rdquo;</p>'
        for d in scene.dialog)
    return (f'<section class="page {_size_class(scene)}">'
            f'<div class="picture"><img src="{e(image_src)}" alt=""></div>'
            f'<div class="text"><p class="narration">{e(scene.narration)}</p>{dialog}</div></section>')


def _css(page: PageSpec) -> str:
    b, fw, fh = page.bleed_mm, page.full_width_mm, page.full_height_mm
    pic = page.image_height_mm
    return f"""
@font-face {{ font-family: 'Book'; src: url('{(_FONTS / "DejaVuSerif.ttf").as_uri()}'); font-weight: normal; }}
@font-face {{ font-family: 'Book'; src: url('{(_FONTS / "DejaVuSerif-Bold.ttf").as_uri()}'); font-weight: bold; }}
@page {{ size: {fw}mm {fh}mm; margin: 0; }}
html, body {{ margin: 0; padding: 0; font-family: 'Book', serif; color: #2b2b2b; }}
.page, .cover {{ width: {fw}mm; height: {fh}mm; position: relative; overflow: hidden;
  page-break-after: always; background: #fffaf0; }}
.picture {{ position: absolute; top: 0; left: 0; width: {fw}mm; height: {pic}mm; overflow: hidden; }}
.picture img {{ width: 100%; height: 100%; object-fit: cover; display: block; }}
.text {{ position: absolute; top: {pic}mm; left: {b + 10}mm; right: {b + 10}mm; bottom: {b + 6}mm;
  overflow: hidden; display: flex; flex-direction: column; justify-content: center; }}
.text p {{ margin: 0 0 2mm 0; }}
.size-normal .text {{ font-size: 15pt; line-height: 1.35; }}
.size-medium .text {{ font-size: 12pt; line-height: 1.3; }}
.size-small .text {{ font-size: 9.5pt; line-height: 1.25; }}
.who {{ font-weight: bold; }}
.cover .picture {{ height: {fh}mm; }}
.cover h1 {{ position: absolute; left: {b + 8}mm; right: {b + 8}mm; bottom: {b + 14}mm; margin: 0;
  padding: 5mm 6mm; background: rgba(255, 250, 240, 0.88); text-align: center; font-size: 28pt; line-height: 1.15; }}
"""


def render_book_html(project: BookProject, page: PageSpec, print_images: bool = True) -> str:
    scenes = project.load_scenes()
    src = (lambda s: project.print_image_path(s.id)) if print_images else (lambda s: project.image_path(s.id))
    cover = (f'<section class="cover"><div class="picture"><img src="{html.escape(src(scenes[0]).as_uri())}" alt=""></div>'
             f'<h1>{html.escape(project.config.title)}</h1></section>')
    pages = "".join(render_page_html(s, src(s).as_uri(), page) for s in scenes)
    return (f'<!DOCTYPE html><html lang="{html.escape(project.config.language)}"><head><meta charset="utf-8">'
            f'<title>{html.escape(project.config.title)}</title><style>{_css(page)}</style></head>'
            f'<body>{cover}{pages}</body></html>')


def upscale_to(img: Image.Image, target_width_px: int) -> Image.Image:
    """Lanczos-resize up to the target width, keeping aspect; never shrinks."""
    if img.width >= target_width_px:
        return img.copy()
    height = round(img.height * target_width_px / img.width)
    return img.resize((target_width_px, height), Image.LANCZOS)


def build_pdf(project: BookProject, out: Path | None = None) -> Path:
    from weasyprint import HTML

    scenes = project.load_scenes()
    if not scenes:
        raise ProjectError("this book has no scenes yet; run `bookcreator story` first")
    missing = [s.id for s in scenes if not project.image_path(s.id).is_file()]
    if missing:
        raise ProjectError(f"missing images for scene(s) {', '.join(map(str, missing))}; run `bookcreator illustrate`")
    page = PAGE_SIZES[project.config.page_size]
    target = round(page.full_width_mm / 25.4 * page.dpi)
    for s in scenes:
        with Image.open(project.image_path(s.id)) as raw:
            upscale_to(raw.convert("RGB"), target).save(project.print_image_path(s.id), format="PNG", dpi=(page.dpi, page.dpi))
    out = out or project.root / "build" / "book.pdf"
    out.parent.mkdir(parents=True, exist_ok=True)
    HTML(string=render_book_html(project, page), base_url=str(project.root)).write_pdf(out)
    return out
