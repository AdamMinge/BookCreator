"""The `bookcreator` command line."""
import sys
from functools import wraps
from pathlib import Path
from typing import Callable, Optional

import typer
from rich.console import Console
from rich.progress import BarColumn, Progress, TextColumn, TimeElapsedColumn
from rich.table import Table

from bookcreator.characters import add_character, approve_preview
from bookcreator.illustrate import illustrate as run_illustrate
from bookcreator.layout.pages import PAGE_SIZES, image_size_for
from bookcreator.layout.picture_book import build_pdf
from bookcreator.project import BookProject, ProjectError
from bookcreator.prompter import TerminalPrompter
from bookcreator.settings import load_env
from bookcreator.story import StoryError, generate_story
from bookcreator.text.factory import available_providers, make_text_backend
from bookcreator.wizard import WizardDeps, open_with_system, run_wizard

app = typer.Typer(help="Create custom printed children's picture books from a story idea and photos. "
                       "Run with no arguments for the guided, step-by-step mode.")
character_app = typer.Typer(help="Add and approve the children who appear in the book.", no_args_is_help=True)
app.add_typer(character_app, name="character")


def make_image_backend():
    from bookcreator.backends.sdxl_local import SdxlLocalBackend
    return SdxlLocalBackend()


def _console() -> Console:
    return Console()  # created per call so output goes to the current stdout


def guarded(fn: Callable) -> Callable:
    """Turn expected errors into a one-line message and exit code 1, never a traceback."""
    @wraps(fn)
    def inner(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except (ProjectError, StoryError, RuntimeError, ValueError) as e:
            _console().print(f"[red]error:[/red] {e}")
            raise typer.Exit(1)
    return inner


def _open(ctx: typer.Context) -> BookProject:
    return BookProject.open(ctx.obj)


def _next(project: BookProject) -> None:
    _console().print(f"[dim]next:[/dim] [bold]{dict(project.status())['next']}[/bold]")


def _is_interactive() -> bool:
    return sys.stdin.isatty() and sys.stdout.isatty()


@app.callback(invoke_without_command=True)
def main(ctx: typer.Context,
         book: Path = typer.Option(Path("."), "--book", "-b", help="Book folder for the commands below (default: current folder).")):
    load_env()
    ctx.obj = book
    if ctx.invoked_subcommand is not None:
        return
    if not _is_interactive():
        _console().print("[red]error:[/red] the guided mode needs an interactive terminal. "
                         "Run `bookcreator --help` to see the commands you can script.")
        raise typer.Exit(1)
    run_wizard(TerminalPrompter(), WizardDeps(
        books_dir=Path("books"), make_image_backend=lambda: make_image_backend(),
        make_text_backend=lambda provider, model: make_text_backend(provider, model),
        available_providers=available_providers, open_path=open_with_system))


@app.command()
@guarded
def init(ctx: typer.Context, slug: str, title: Optional[str] = typer.Option(None, help="Book title."),
         language: str = typer.Option("en", help="Language of the story text."),
         page_size: str = typer.Option("square21", help=f"One of: {', '.join(PAGE_SIZES)}.")):
    """Create a new book folder under books/<slug>."""
    if page_size not in PAGE_SIZES:
        raise ValueError(f"page size must be one of {', '.join(PAGE_SIZES)}")
    project = BookProject.create(Path("books") / slug, title=title or slug, language=language, page_size=page_size)
    _console().print(f"[green]created[/green] {project.root}")
    _console().print(f"[dim]next:[/dim] [bold]bookcreator --book {project.root} character add <name> <photo> "
                     f'--description "..." --outfit "..."[/bold]')


@character_app.command("add")
@guarded
def character_add(ctx: typer.Context, name: str, photos: list[Path] = typer.Argument(..., exists=True, dir_okay=False),
                  description: str = typer.Option(..., help="Hair, eyes, skin tone, e.g. 'blond bowl-cut hair, brown eyes'."),
                  outfit: str = typer.Option(..., help="A fixed outfit used on every page."),
                  no_previews: bool = typer.Option(False, "--no-previews", help="Skip the stylized preview images.")):
    """Add a child from one or more photos."""
    project = _open(ctx)
    console = _console()
    backend = None if no_previews else make_image_backend()
    add_character(project, name, photos, description, outfit, backend,
                  warn=lambda m: console.print(f"[yellow]warning:[/yellow] {m}"))
    console.print(f"[green]added[/green] {name}")
    if backend:
        console.print(f"Look at {project.character_dir(name) / 'previews'} and run "
                      f"`bookcreator character approve {name} <number>` for the one you like.")
    _next(project)


@character_app.command("approve")
@guarded
def character_approve(ctx: typer.Context, name: str, index: int):
    """Mark a preview image as the approved look."""
    project = _open(ctx)
    approve_preview(project, name, index)
    _console().print(f"[green]approved[/green] preview {index} for {name}")


@app.command()
@guarded
def story(ctx: typer.Context, idea: str, pages: int = typer.Option(14, help="Number of pages (scenes)."),
          provider: Optional[str] = typer.Option(None, help="Story writer: anthropic, openai, codex or ollama (default: saved choice, else whichever is available)."),
          model: Optional[str] = typer.Option(None, help="Model name for the provider (optional; required for ollama)."),
          force: bool = typer.Option(False, "--force", help="Replace existing scenes.")):
    """Write the scene files from a story idea."""
    project = _open(ctx)
    with _console().status("Writing the story..."):
        scenes = generate_story(project, idea, make_text_backend(provider, model), pages=pages, force=force)
    _console().print(f"[green]wrote[/green] {len(scenes)} scenes to {project.root / 'scenes'} — review and edit them.")
    _next(project)


@app.command()
@guarded
def illustrate(ctx: typer.Context, scene: Optional[list[int]] = typer.Option(None, "--scene", help="Only this scene (repeatable)."),
               seed: Optional[int] = typer.Option(None, help="Seed for the scenes being drawn."),
               force: bool = typer.Option(False, "--force", help="Redraw every scene.")):
    """Draw the pictures (skips scenes that are already up to date)."""
    project = _open(ctx)
    size = image_size_for(PAGE_SIZES[project.config.page_size])
    backend = make_image_backend()
    with Progress(TextColumn("{task.description}"), BarColumn(), TextColumn("{task.completed}/{task.total}"),
                  TimeElapsedColumn(), console=_console()) as progress:
        task = progress.add_task("Drawing", total=None)

        def on_progress(i: int, total: int, scene_id: int) -> None:
            progress.update(task, total=total, completed=i, description=f"Drew scene {scene_id}")

        done = run_illustrate(project, backend, scene_ids=scene or None, seed=seed, force=force,
                              size=size, on_progress=on_progress)
    _console().print(f"[green]drew[/green] {len(done)} scene(s)" if done else "all pictures are up to date")
    _next(project)


@app.command()
@guarded
def build(ctx: typer.Context, out: Optional[Path] = typer.Option(None, help="Where to write the PDF.")):
    """Typeset the print-ready PDF."""
    project = _open(ctx)
    with _console().status("Building the PDF..."):
        path = build_pdf(project, out)
    _console().print(f"[green]built[/green] {path}")


@app.command()
@guarded
def status(ctx: typer.Context):
    """Show what exists and what to do next."""
    project = _open(ctx)
    table = Table(show_header=False, box=None)
    for key, value in project.status():
        if key != "next":
            table.add_row(f"[bold]{key}[/bold]", value)
    _console().print(table)
    _next(project)
