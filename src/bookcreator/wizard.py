"""`bookcreator` with no arguments: a guided, resumable, step-by-step flow from idea to printable PDF."""
import re
import shutil
import subprocess
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable
from urllib.parse import unquote, urlparse

from rich.markup import escape

from bookcreator.backends.base import ImageBackend
from bookcreator.characters import add_character, approve_preview
from bookcreator.illustrate import illustrate
from bookcreator.imageio import crop_face, open_image
from bookcreator.layout.pages import PAGE_SIZES, image_size_for
from bookcreator.layout.picture_book import build_pdf
from bookcreator.project import BookProject, ProjectError
from bookcreator.prompter import Prompter
from bookcreator.settings import Settings, load_settings, save_settings
from bookcreator.story import StoryError, generate_story
from bookcreator.text.base import TextBackend

PROVIDER_LABELS = {
    "codex": "Codex CLI (use your Codex / ChatGPT login, no API key)",
    "openai": "OpenAI API (needs OPENAI_API_KEY)",
    "anthropic": "Anthropic Claude API (needs ANTHROPIC_API_KEY)",
    "ollama": "Ollama (a local model; weaker stories)",
}
SETUP_HELP = ("[bold]No story writer is set up yet.[/bold] Pick one:\n"
              "  - codex: install Codex CLI and log in (run `codex` once), no API key needed\n"
              "  - openai: put OPENAI_API_KEY=... in a .env file (see .env.example)\n"
              "  - anthropic: put ANTHROPIC_API_KEY=... in a .env file\n"
              "  - ollama: run a local model and enter its name")
SECONDS_PER_PICTURE = 30


@dataclass
class WizardDeps:
    books_dir: Path
    make_image_backend: Callable[[], ImageBackend]
    make_text_backend: Callable[[str | None, str | None], TextBackend]
    available_providers: Callable[[], list[str]]
    open_path: Callable[[Path], None]


class _Quit(Exception):
    """The user chose to stop; progress is already saved."""


def clean_path(raw: str) -> Path:
    """Turn what a terminal gives for a dropped/pasted file into a Path (quotes, backslashes, file://, ~)."""
    s = raw.strip()
    if s.startswith("file://"):
        s = unquote(urlparse(s).path)
    elif len(s) >= 2 and s[0] == s[-1] and s[0] in "'\"":
        s = s[1:-1]
    else:
        s = re.sub(r"\\(.)", r"\1", s)
    return Path(s).expanduser()


def slugify(title: str) -> str:
    ascii_ = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", ascii_.lower()).strip("-") or "book"


def open_with_system(path: Path) -> None:
    """Open a file or folder in the desktop's default app; silently do nothing if there is none."""
    for cmd in ("xdg-open", "open"):
        if shutil.which(cmd):
            subprocess.Popen([cmd, str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return


def run_wizard(ui: Prompter, deps: WizardDeps) -> None:
    try:
        Wizard(ui, deps).run()
    except _Quit:
        ui.say("Stopped. Your progress is saved; run [bold]bookcreator[/bold] again to continue.")
    except (ProjectError, StoryError, RuntimeError, ValueError) as e:
        ui.say(f"[red]error:[/red] {escape(str(e))}\nYour progress is saved; fix the problem and run "
               "[bold]bookcreator[/bold] again.")
    except (KeyboardInterrupt, EOFError):
        ui.say("\nStopped. Your progress is saved; run [bold]bookcreator[/bold] again to continue.")


@dataclass
class Wizard:
    ui: Prompter
    deps: WizardDeps
    _backend: ImageBackend | None = field(default=None, init=False)

    # ---- helpers ------------------------------------------------------
    def backend(self) -> ImageBackend:
        if self._backend is None:
            self._backend = self.deps.make_image_backend()
        return self._backend

    def header(self, n: int, title: str) -> None:
        self.ui.say(f"\n[bold cyan]Step {n} of 5 — {title}[/bold cyan]")

    def attempt(self, what: Callable[[], object]):
        """Run a step; on an expected error show it and let the user retry or stop."""
        while True:
            try:
                return what()
            except (ProjectError, StoryError, RuntimeError, ValueError) as e:
                self.ui.say(f"[red]Something went wrong:[/red] {escape(str(e))}")
                if self.ui.choice("What now?", [("retry", "Try again"), ("quit", "Stop here (progress is saved)")]) == "quit":
                    raise _Quit

    # ---- main flow ----------------------------------------------------
    def run(self) -> None:
        self.ui.say("[bold magenta]BookCreator[/bold magenta] — make a custom picture book, step by step.")
        project = self.pick_book()
        self.step_children(project)
        self.step_story(project)
        self.step_pictures(project)
        self.step_review(project)
        self.step_build(project)
        self.finish(project)

    def pick_book(self) -> BookProject:
        books = sorted(p.parent for p in self.deps.books_dir.glob("*/book.yaml")) if self.deps.books_dir.is_dir() else []
        if books:
            options = [(b.name, f"{BookProject.open(b).config.title}  ({b.name})") for b in books]
            options.append(("__new__", "Start a new book"))
            picked = self.ui.choice("Which book do you want to work on?", options)
            if picked != "__new__":
                project = BookProject.open(self.deps.books_dir / picked)
                self.ui.say(f"Continuing [bold]{escape(project.config.title)}[/bold].")
                return project
        return self.new_book()

    def new_book(self) -> BookProject:
        title = ""
        while not title:
            title = self.ui.text("What is the book's title? (you can change it later)")
        language = self.ui.choice("Which language is the story in?", [
            ("en", "English"), ("pl", "Polski"), ("de", "Deutsch"), ("es", "Español"), ("other", "Other…")])
        if language == "other":
            language = self.ui.text("Language code or name (e.g. fr, French)") or "en"
        page_size = self.ui.choice("Which page size?", [
            ("square21", "Square, 21 x 21 cm (most picture books)"), ("a5", "Portrait A5, 14.8 x 21 cm")])
        slug = base = slugify(title)
        n = 2
        while (self.deps.books_dir / slug).exists():
            slug, n = f"{base}-{n}", n + 1
        project = BookProject.create(self.deps.books_dir / slug, title=title, language=language, page_size=page_size)
        self.ui.say(f"Created [bold]{escape(str(project.root))}[/bold]")
        return project

    # ---- step 1: children ---------------------------------------------
    def step_children(self, project: BookProject) -> None:
        self.header(1, "The children")
        names = project.list_characters()
        if names:
            self.ui.say(f"Already added: {escape(', '.join(names))} ✓")
            return
        while True:
            self.add_child(project)
            if not self.ui.confirm("Add another child?", default=False):
                return

    def ask_photo(self, name: str) -> Path:
        while True:
            path = clean_path(self.ui.text(f"Photo of {name} (drag the file here, or type its path)"))
            if not path.is_file():
                self.ui.say(f"I can't find a file at {escape(str(path))}. Check the path and try again.")
                continue
            try:
                face_found = crop_face(open_image(path))[1]
            except ValueError as e:
                self.ui.say(f"I can't read that image: {escape(str(e))}")
                continue
            if face_found:
                return path
            self.ui.say("I couldn't find a face in that photo. A clear, front-facing, well-lit photo works best.")
            if self.ui.choice("What do you want to do?", [("retry", "Try another photo"),
                                                           ("continue", "Use this photo anyway")]) == "continue":
                return path

    def add_child(self, project: BookProject) -> None:
        name = ""
        while not name or name in project.list_characters():
            name = self.ui.text("Child's first name")
            if name in project.list_characters():
                self.ui.say(f"{escape(name)} is already in this book.")
        photo = self.ask_photo(name)
        while True:
            description = self.ui.text(f"Describe {name}: hair, eye colour, skin tone (e.g. blond bowl-cut hair, brown eyes, fair skin)")
            outfit = self.ui.text(f"What does {name} wear in the whole book? (e.g. blue striped shirt)")

            def make():
                with self.ui.busy(f"Drawing 3 preview pictures of {name} (the first time this loads the models, ~1-2 min)..."):
                    add_character(project, name, [photo], description, outfit, self.backend(), warn=lambda m: None)

            self.attempt(make)
            previews = project.character_dir(name) / "previews"
            self.deps.open_path(previews)
            self.ui.say(f"Preview pictures are in {escape(str(previews))}")
            verdict = self.ui.choice(f"Which preview looks most like {name}, drawn as a storybook child?", [
                ("1", "Picture 1"), ("2", "Picture 2"), ("3", "Picture 3"),
                ("redo", "None of them — change the description or outfit and redraw")])
            if verdict == "redo":
                shutil.rmtree(project.character_dir(name), ignore_errors=True)
                continue
            approve_preview(project, name, int(verdict))
            self.ui.say(f"{escape(name)} added ✓")
            return

    # ---- step 2: story -------------------------------------------------
    def choose_provider(self, available: list[str]) -> Settings:
        options = [(p, PROVIDER_LABELS[p] + ("  — ready" if p in available else "")) for p in PROVIDER_LABELS]
        provider = self.ui.choice("Which should write the story?", options)
        model = self.ui.text("Model name for Ollama (e.g. llama3.1)") if provider == "ollama" else None
        settings = Settings(text_provider=provider, text_model=model)
        save_settings(settings)
        return settings

    def resolve_provider(self) -> Settings:
        saved = load_settings()
        if saved.text_provider:
            return saved
        available = self.deps.available_providers()
        if len(available) == 1:
            settings = Settings(text_provider=available[0])
            save_settings(settings)
            self.ui.say(f"The story will be written with {PROVIDER_LABELS[available[0]].split(' (')[0]}.")
            return settings
        if available:
            return self.choose_provider(available)
        self.ui.say(SETUP_HELP)
        if self.ui.choice("What now?", [("retry", "I've set one up — check again"),
                                        ("pick", "Choose a provider"), ("quit", "Stop here")]) == "quit":
            raise _Quit
        if available := self.deps.available_providers():
            settings = Settings(text_provider=available[0])
            save_settings(settings)
            return settings
        return self.choose_provider(available)

    def ask_pages(self) -> int:
        while True:
            raw = self.ui.text("How many pages? (8 to 16 works well)", default="12")
            if raw.isdigit() and 1 <= int(raw) <= 40:
                return int(raw)
            self.ui.say(f"{escape(raw)!r} isn't a number between 1 and 40.")

    def step_story(self, project: BookProject) -> None:
        self.header(2, "The story")
        if project.load_scenes():
            self.ui.say("The story is already written ✓")
            return
        idea = ""
        while not idea:
            idea = self.ui.text("What is the story about? (a sentence or two)")
        pages = self.ask_pages()
        while True:
            settings = self.resolve_provider()
            try:
                with self.ui.busy("Writing the story..."):
                    scenes = generate_story(project, idea, self.deps.make_text_backend(
                        settings.text_provider, settings.text_model), pages=pages, force=True)
            except (StoryError, RuntimeError, ValueError) as e:
                self.ui.say(f"[red]The story could not be written:[/red] {escape(str(e))}")
                action = self.ui.choice("What now?", [("retry", "Try again"), ("provider", "Use a different story writer"),
                                                      ("quit", "Stop here (progress is saved)")])
                if action == "quit":
                    raise _Quit
                if action == "provider":
                    self.choose_provider(self.deps.available_providers())
                continue
            self.ui.say(f"\n[bold]{escape(project.config.title)}[/bold]")
            for s in scenes:
                self.ui.say(f"  {s.id}. {escape(s.narration)}")
            verdict = self.ui.choice("Do you like this story?", [
                ("accept", "Yes, continue"), ("redo", "Write a different version"),
                ("edit", "I want to edit the text first (opens the scene files)")])
            if verdict == "accept":
                return
            if verdict == "edit":
                self.deps.open_path(project.root / "scenes")
                self.ui.choice("Edit the .yaml files, save them, then continue.", [("go", "I'm done editing")])
                return

    # ---- step 3: pictures ----------------------------------------------
    def draw(self, project: BookProject, scene_ids: list[int] | None = None) -> None:
        size = image_size_for(PAGE_SIZES[project.config.page_size])

        def run():
            with self.ui.progress("Drawing") as on_progress:
                illustrate(project, self.backend(), scene_ids=scene_ids, size=size, on_progress=on_progress)

        self.attempt(run)

    def step_pictures(self, project: BookProject) -> None:
        self.header(3, "The pictures")
        missing = [s for s in project.load_scenes() if not project.image_path(s.id).is_file()]
        if not missing:
            self.ui.say("All pictures are already drawn ✓")
            self.draw(project)  # picks up pages whose scene text/characters changed
            return
        minutes = max(1, round((len(missing) * SECONDS_PER_PICTURE + 90) / 60))
        if not self.ui.confirm(f"Draw {len(missing)} pictures now? This takes about {minutes} minutes."):
            raise _Quit
        self.draw(project)

    # ---- step 4: review ------------------------------------------------
    def parse_pages(self, raw: str, valid: set[int]) -> list[int] | None:
        ids = []
        for token in re.split(r"[,\s]+", raw.strip()):
            if not token:
                continue
            if not token.isdigit():
                self.ui.say(f"{escape(token)!r} isn't a page number.")
                return None
            if int(token) not in valid:
                self.ui.say(f"There is no page {token}. Pages are {min(valid)} to {max(valid)}.")
                return None
            ids.append(int(token))
        return ids or None

    def step_review(self, project: BookProject) -> None:
        self.header(4, "Check the pictures")
        folder = project.root / "images"
        self.deps.open_path(folder)
        self.ui.say(f"Your pictures are in {escape(str(folder))}")
        valid = {s.id for s in project.load_scenes()}
        while True:
            verdict = self.ui.choice("Are you happy with the pictures?", [
                ("ok", "Yes, make the book"), ("redraw", "Redraw some pages"),
                ("edit", "Edit the story text or what happens on a page")])
            if verdict == "ok":
                return
            if verdict == "edit":
                self.deps.open_path(project.root / "scenes")
                self.ui.choice("Edit the .yaml files, save them, then continue.", [("go", "I'm done editing")])
                self.draw(project)  # redraws only the pages whose scene changed
                continue
            ids = None
            while ids is None:
                ids = self.parse_pages(self.ui.text("Which pages? (e.g. 3 or 3, 5, 7)"), valid)
            self.draw(project, scene_ids=ids)
            self.deps.open_path(folder)

    # ---- step 5: build -------------------------------------------------
    def step_build(self, project: BookProject) -> Path:
        self.header(5, "The book")

        def run() -> Path:
            with self.ui.busy("Typesetting the PDF..."):
                return build_pdf(project)

        pdf = self.attempt(run)
        self.ui.say(f"[green]Your book is ready:[/green] {escape(str(pdf))}")
        self.deps.open_path(pdf)
        return pdf

    def finish(self, project: BookProject) -> None:
        while True:
            action = self.ui.choice("Anything else?", [
                ("quit", "No, I'm done"), ("redraw", "Redraw some pages and rebuild"),
                ("edit", "Edit the text and rebuild")])
            if action == "quit":
                self.ui.say("Done. Run [bold]bookcreator[/bold] any time to open this book again.")
                return
            if action == "redraw":
                valid = {s.id for s in project.load_scenes()}
                ids = None
                while ids is None:
                    ids = self.parse_pages(self.ui.text("Which pages? (e.g. 3 or 3, 5, 7)"), valid)
                self.draw(project, scene_ids=ids)
            else:
                self.deps.open_path(project.root / "scenes")
                self.ui.choice("Edit the .yaml files, save them, then continue.", [("go", "I'm done editing")])
                self.draw(project)
            self.step_build(project)
