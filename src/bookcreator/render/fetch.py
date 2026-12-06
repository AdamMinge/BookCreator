"""What WeasyPrint may load while rendering a book, and the one place it is called.

WeasyPrint follows every URL it finds (pictures, fonts, style sheets) and by default also fetches
from the network and from anywhere on disk. Here it may read only:

  * the vendored fonts, by exact file name;
  * picture files inside the book folder, resolved through `BookStore.path` (links that leave the
    book are refused);
  * the same two things named by the URLs the preview uses: `/api/fonts/<name>` and
    `/api/books/<id>/files/<path>`, which are mapped back to the files.

Everything else (http, https, ftp, data, `file:` outside these places, other books) is refused.
Text is escaped, so no markup of the author's can reach a URL; this is defence in depth.
"""

from __future__ import annotations

import io
import threading
from pathlib import Path, PurePosixPath
from urllib.parse import unquote, urlsplit
from urllib.request import url2pathname

from PIL import Image
from weasyprint import HTML
from weasyprint.text.fonts import FontConfiguration
from weasyprint.urls import URLFetcherResponse

from bookcreator.core.store import BookError, BookStore

FONT_DIR = Path(__file__).resolve().parent / "fonts"
FONT_URL = "/api/fonts/"
# A made-up host so that root-relative URLs of the preview (`/api/...`) can be resolved when the
# same HTML is rendered to PDF. The fetcher never opens it as a network address.
BASE_URL = "http://bookcreator.invalid/"
_HOST = "bookcreator.invalid"
IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}

_RENDER_LOCK = threading.RLock()  # Pango and the font registry are shared; render one at a time


def font_names() -> frozenset[str]:
    return frozenset(p.name for p in FONT_DIR.glob("*.ttf"))


def _blank_png() -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (1, 1), "white").save(out, "PNG")
    return out.getvalue()


class Refused(ValueError):
    """The URL is not one a book may load."""


class RenderFetcher:
    """`url_fetcher` for WeasyPrint. With `stub_images`, pictures are checked as usual but a
    1x1 image is returned instead of the file: text fitting does not depend on the pictures."""

    _fail_on_errors = False  # WeasyPrint only logs a failed fetch; we record it (`failures`)

    def __init__(self, store: BookStore, *, stub_images: bool = False):
        self.store = store
        self.stub_images = stub_images
        # Every URL that was refused or could not be read, `{"url", "reason"}`. WeasyPrint goes on
        # without it, so whoever renders for real must look here: a picture can silently be lost.
        self.failures: list[dict[str, str]] = []
        self._real_root = Path(store.root).resolve()

    # ------------------------------------------------------------------ resolving

    def _font(self, name: str) -> tuple[Path, str]:
        if name not in font_names():
            raise Refused(f"unknown font {name!r}")
        return FONT_DIR / name, "font/ttf"

    def _image(self, rel: str) -> tuple[Path, str]:
        parts = rel.split("/")
        suffix = PurePosixPath(rel).suffix.lower()
        if (
            not rel
            or "\\" in rel
            or any(part in ("", ".", "..") or part.startswith(".") for part in parts)
            or suffix not in IMAGE_TYPES
        ):
            raise Refused("not a picture of the book")
        try:
            path = self.store.path(rel)  # resolves links: one that leaves the book is refused
        except BookError as exc:
            raise Refused(str(exc)) from None
        if not path.is_file():
            raise Refused("no such picture")
        return path, IMAGE_TYPES[suffix]

    def resolve(self, url: str) -> tuple[Path, str]:
        """The file and its media type for `url`, or `Refused`."""
        try:
            parts = urlsplit(url)
        except ValueError as exc:
            raise Refused("malformed URL") from exc
        scheme = parts.scheme.lower()
        if scheme == "file":
            if parts.netloc not in ("", "localhost"):
                raise Refused("file URL for another host")
            path = Path(url2pathname(parts.path))  # url2pathname already decodes: once, never twice
            if not path.is_absolute():
                raise Refused("relative file URL")
            real = path.resolve()
            if real.parent == FONT_DIR and real.name in font_names():
                return self._font(real.name)
            try:
                rel = real.relative_to(self._real_root)
            except ValueError:
                raise Refused("outside the book") from None
            return self._image(rel.as_posix())
        if scheme in ("http", "https") and parts.netloc.lower() == _HOST:
            path = unquote(parts.path)
            if path.startswith(FONT_URL) and "/" not in path[len(FONT_URL):]:
                return self._font(path[len(FONT_URL):])
            prefix = f"/api/books/{self.store.spec.id}/files/"
            if path.startswith(prefix):
                return self._image(path[len(prefix):])
        raise Refused("not allowed")

    # --------------------------------------------------------------------- fetching

    def __call__(self, url: str) -> URLFetcherResponse:
        try:
            path, media_type = self.resolve(url)
            if self.stub_images and media_type.startswith("image/"):
                return URLFetcherResponse(url, _blank_png(), {"Content-Type": "image/png"})
            return URLFetcherResponse(url, open(path, "rb"), {"Content-Type": media_type})
        except Exception as exc:  # WeasyPrint logs it and goes on; we keep the record
            self.failures.append({"url": url, "reason": str(exc) or type(exc).__name__})
            raise


def render_document(html: str, store: BookStore, *, stub_images: bool = False):
    """Lay out `html` with WeasyPrint under the fetcher above. Returns a WeasyPrint `Document`."""
    fetcher = RenderFetcher(store, stub_images=stub_images)
    with _RENDER_LOCK:
        return HTML(string=html, base_url=BASE_URL, url_fetcher=fetcher).render(
            font_config=FontConfiguration()
        )


def write_pdf(html: str, store: BookStore, failures: list[dict[str, str]] | None = None) -> bytes:
    """The PDF of `html`. Whatever could not be loaded is appended to `failures` (the PDF is
    made without it, so the caller must decide whether that is acceptable)."""
    fetcher = RenderFetcher(store)
    with _RENDER_LOCK:
        document = HTML(string=html, base_url=BASE_URL, url_fetcher=fetcher).render(
            font_config=FontConfiguration()
        )
        data = document.write_pdf()
    if failures is not None:
        failures.extend(fetcher.failures)
    return data
