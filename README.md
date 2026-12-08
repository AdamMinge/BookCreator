<div align="center">

<img src="packaging/bookcreator.svg" width="120" alt="BookCreator icon: an open book">

# BookCreator

### Picture books and comics, made with AI on your own computer.

You create the characters. BookCreator writes the story, plans the pages, draws every picture in
the art style you chose, lays out the text and exports a print-ready PDF.<br>
**You stay in charge the whole way:** nothing is chosen for you, and every step can be changed
and redone.

[![CI](https://github.com/AdamMinge/BookCreator/actions/workflows/ci.yml/badge.svg)](https://github.com/AdamMinge/BookCreator/actions/workflows/ci.yml)
![Python 3.12](https://img.shields.io/badge/python-3.12-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-backend-009688?logo=fastapi&logoColor=white)
![Svelte 5](https://img.shields.io/badge/Svelte_5-interface-FF3E00?logo=svelte&logoColor=white)
![Desktop](https://img.shields.io/badge/desktop-pywebview_%2B_Qt-41CD52?logo=qt&logoColor=white)
![Local GPU](https://img.shields.io/badge/local_GPU-FLUX.2_klein_4B-76B900?logo=nvidia&logoColor=white)
![No account](https://img.shields.io/badge/no_account-no_API_key-8A2BE2)

[Art styles](#-art-styles) ·
[Highlights](#-highlights) ·
[How it works](#-how-it-works) ·
[Quick start](#-quick-start) ·
[AI on this computer](#-ai-on-this-computer) ·
[Privacy](#-your-data-and-privacy) ·
[Development](#-development)

</div>

---

## 🎨 Art styles

Five built-in styles, each shown with a sample made on the local engine (the same samples the app
shows when you choose a style). Duplicate any of them and edit it into your own.

<table>
  <tr>
    <td align="center" width="20%"><img src="src/bookcreator/presets/builtin/samples/storybook.png" width="150" alt="Classic storybook sample"><br><b>Classic storybook</b><br><sub>Warm gouache and coloured pencil</sub></td>
    <td align="center" width="20%"><img src="src/bookcreator/presets/builtin/samples/watercolor.png" width="150" alt="Watercolor sample"><br><b>Watercolor</b><br><sub>Soft washes, visible paper</sub></td>
    <td align="center" width="20%"><img src="src/bookcreator/presets/builtin/samples/anime-film.png" width="150" alt="Anime film sample"><br><b>Anime film</b><br><sub>Lush painted backgrounds</sub></td>
    <td align="center" width="20%"><img src="src/bookcreator/presets/builtin/samples/flat-vector.png" width="150" alt="Flat vector sample"><br><b>Flat vector</b><br><sub>Clean shapes, no outlines</sub></td>
    <td align="center" width="20%"><img src="src/bookcreator/presets/builtin/samples/ink-comic.png" width="150" alt="Ink comic sample"><br><b>Ink comic</b><br><sub>Bold ink, made for comics</sub></td>
  </tr>
</table>

## ✨ Highlights

<table>
  <tr>
    <td width="50%" valign="top">
      <h4>📖 A whole book, step by step</h4>
      From an idea to an outline, the story, the pages, the pictures, the layout and finally the
      PDF. The sidebar shows how far each step is. Dark, light or following your system: the
      theme menu sits at the foot of the sidebar.
    </td>
    <td width="50%" valign="top">
      <h4>🧒 Characters that stay recognisable</h4>
      Each character gets an approved look and a set of reference pictures (such as face and
      body) that go with every picture they appear in.
    </td>
  </tr>
  <tr>
    <td valign="top">
      <h4>🏡 Places and things too</h4>
      Grandma's garden or a yellow toy sailboat can have their own approved look. They can start
      from your own photos, redrawn in the book's style.
    </td>
    <td valign="top">
      <h4>🖼️ Many versions to choose from</h4>
      Every picture is made in several versions, and you pick the one you like. A small
      <i>pilot</i> comes first, so you can check the look before the whole book is drawn.
    </td>
  </tr>
  <tr>
    <td valign="top">
      <h4>↩️ Going back is safe</h4>
      Every story and plan is kept as a version. When something changes, the app marks exactly
      which pictures it affects: <b>Redraw</b> them, <b>Keep all as they are</b>, or review them
      one by one.
    </td>
    <td valign="top">
      <h4>💬 Picture books and comics</h4>
      An A4 picture book, a 21 × 21 cm square picture book, or an A4 comic with one to four panels
      per page and speech bubbles you can drag.
    </td>
  </tr>
  <tr>
    <td valign="top">
      <h4>🔒 Everything on your computer</h4>
      A local story model writes the story and a local GPU engine draws the pictures. No account,
      no API key, nothing to pay, and nothing leaves your computer except the model downloads.
    </td>
    <td valign="top">
      <h4>📊 Clear activity</h4>
      A side panel lists everything that runs, with a timeline and a per-picture result, so you
      always know what is being made, how far it is, and what needs you.
    </td>
  </tr>
</table>

<p align="center"><b>🌍 26 story languages</b>, including English and Polski.</p>

## 🧭 How it works

```mermaid
flowchart LR
    A["⚙️ Book settings"] --> B["🧒 Characters"]
    B --> C["🏡 Places & things"]
    C --> D["✍️ Story"]
    D --> E["📄 Pages"]
    E --> F["🎨 Illustrations"]
    F --> G["📐 Layout"]
    G --> H["🖨️ Export PDF"]
```

| Step | What you do |
|---|---|
| ⚙️ **Book settings** | Title, audience, language, format and art style. |
| 🧒 **Characters** | Describe each character. Optionally add photos. Generate looks, choose one and approve it. |
| 🏡 **Places & things** | Optional. Do the same for places and objects that come back on many pages. |
| ✍️ **Story** | Give the idea and the tone. The AI writes an outline, then the story. You edit it and approve it. |
| 📄 **Pages** | The story is spread over the number of pages you chose. Split, merge or reword any page. |
| 🎨 **Illustrations** | Make a pilot, then every picture, each in several versions. Choose the one you like. |
| 📐 **Layout** | Place the text and the speech bubbles. Crop and zoom the pictures. |
| 🖨️ **Export** | A PDF for printing at home or at a print shop, with checks for resolution and missing pieces. |

## 🚀 Quick start

### What you need

| | |
|---|---|
| 🐍 **[uv](https://docs.astral.sh/uv/)** | Installs the pinned Python 3.12 by itself. |
| 🟩 **[Node.js](https://nodejs.org/) 20+** | Builds the interface once. |
| 📄 **WeasyPrint libraries** | Debian/Ubuntu: `sudo apt install libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz-subset0` |
| 🎮 **NVIDIA GPU, 8 GB+** | Draws the pictures and runs the story model. |

### Install and run

```bash
git clone https://github.com/AdamMinge/BookCreator.git && cd BookCreator

uv sync --extra local          # with the picture engine's packages (torch with CUDA … large)
npm --prefix web ci            # the interface's dependencies
npm --prefix web run build     # builds the interface into src/bookcreator/web_dist

uv run --extra local bookcreator   # add --debug to log what the app does
```

> [!NOTE]
> A plain `uv sync` removes the extra again, so keep passing `--extra local`.

### First run

Open **Settings** and install the local AI engine and the story model, then download the picture
engine's model (see [AI on this computer](#-ai-on-this-computer)). Until then, the Story step says
what is missing and has a button that opens Settings at that place.

### Add it to the application menu

```bash
packaging/install-desktop-entry.sh
```

The script writes `~/.local/share/applications/bookcreator.desktop`, pointing at this checkout's
`.venv/bin/bookcreator`, and installs an icon. Nothing is installed system-wide. Run
`uv sync --extra local` first (a plain `uv sync` removes the picture engine), and run the script
again if you move the checkout.

## 🤖 AI on this computer

BookCreator is local only: the stories and the pictures are made on this computer. There is no
account and no API key, and nothing is paid for. Four pieces do the work:

| | What it does | Download | Where to get it |
|---|---|---|---|
| 🧠 **Local AI engine** | Runs the story model and the picture checker ([Ollama](https://ollama.com), set up and run by BookCreator). | about 1.7 GB | **Settings → Local AI engine** |
| ✍️ **Story model** | Qwen3.5 9B. Writes the outline, the story and the page plan. | about 6.6 GB | **Settings → Local AI engine** |
| 🔍 **Picture checker** | Checks each new picture for the right characters and makes a wrong one again (up to 2 more times). You can switch it off. | about 3.3 GB | **Settings → Local AI engine** |
| 🎨 **Picture engine** | FLUX.2 klein 4B on your NVIDIA GPU. Draws every picture. | about 16 GB | **Settings → Pictures → Local GPU engine** |

Nothing is downloaded by itself. Each **Install** or **Download** button shows the size first,
and you can cancel and continue later. The models are kept in the cache folder.

Every batch of pictures is announced before it starts, with the number of pictures it will make.
A run stops at your request limit (100 by default), so a mistake cannot run on and on.

- **One graphics card, taking turns.** An 8 GB card holds one model at a time, so stories and
  pictures take turns. A story waits while pictures are being made ("Waiting for the pictures to
  finish"), and pictures wait while a story is being written. You can stop either one while it
  waits.
- **Books in other languages.** The story model writes in the book's language. A book that is not
  in English gets a language check, which rereads the text and fixes it. Read the story through
  all the same before you print it: the model's Polish, for example, is good but not perfect.
- **The picture engine** shows what is ready and what is missing (the GPU, the packages and the
  model) in **Settings → Pictures → Local GPU engine**.
  - **Quality** is *Fast*, *Balanced* or *Best*. More detail takes more time and memory. A
    picture takes about 12–30 s on an RTX 4060 Laptop (8 GB).
  - **At most 3 characters** fit in one picture. Four fit in memory but came out wrong in every
    try on an 8 GB card, so the app refuses them and says why.
- **Already running Ollama yourself?** The app uses it, and says so in Settings. Its own settings
  then decide what it sends online.

## 📚 Inside the app

<details>
<summary><b>🏡 Places & things</b>: recurring places and objects with their own approved look</summary>

<br>

Besides characters, a book can have **places** (Grandma's garden, a kitchen) and **things** (a
red bike, a toy sailboat) that come back on many pages.

1. **Add one.** Give it a name, a kind (place or thing), a description and, if you like, photos.
   A description is enough.
2. **Approve a look.** The app draws a few looks in the book's style, and you choose and approve
   one. It is redrawn in the book's style: the real photo is never pasted into a picture.
3. **Use it in scenes.** Tick the pictures it appears in, or set it in a picture's own editor.
   The story writer and the page planner may tag places too, but only the ones you declared.

**The reference budget.** An image engine takes only so many reference images per picture, and
BookCreator never drops one quietly.

- Each character brings 2 images, and each place or thing brings 1.
- The local engine takes 6 (at 512 px or less: Fast, Balanced and Best) or 4 (at a custom 768
  px).
- A picture over the limit is refused before anything starts, and the refusal names the picture.
- One click, **Use one image per character for this picture**, makes it fit. The characters come
  out a little less faithful.

**Measured on the local GPU** (RTX 4060 Laptop, 8 GB, klein-4B NF4, Balanced) with
`scripts/check_places_local.py`, a manual check through the app's own prompt builder and
services. The times include loading the model; the memory is the whole board's peak.

| Picture | Needed / limit | Time | Peak memory |
|---|---|---|---|
| 2 characters + a place | 5 / 6 | 28.6 s | 5008 MiB |
| 1 character + a place + a thing | 4 / 6 | 17.3 s | 3904 MiB |
| 3 characters + a place, lighter mode | 4 / 6 | 16.7 s | 3924 MiB |
| 3 characters + a place, full | 7 / 6 | refused, no picture made | — |

The place never took over a picture or got pasted in, and the characters stayed distinct.

</details>

<details>
<summary><b>↩️ Going back and changing your mind</b>: versions, precise "out of date", presets</summary>

<br>

- **Nothing is lost.** Every outline, story and page plan is saved as a version, and you can
  restore an older one.
- **"Out of date", precisely.** Changing a character, a place, the art style or a scene marks
  only the pictures that used it. A banner then offers **Redraw N pictures…**, **Keep all as they
  are**, or **Review one by one**.
- **Keep the old look.** When you change a description, you can keep the look you already
  approved instead of making a new one.
- **Presets are copied into each book.** Editing a style or format preset changes nothing in an
  existing book until you choose **Update from preset**. The app first tells you which pictures
  that would make out of date.

</details>

<details>
<summary><b>📊 Activity</b>: everything that runs, with pause, resume, cancel and try again</summary>

<br>

The **Activity** button in a book's header opens a side panel that you can hide. The button's
count shows how many runs are going or need you.

- **Filters:** *Running*, *Needs you*, *Finished* and *All*.
- **Each run** shows its start time, its duration, its progress and its actions: **Pause**,
  **Resume**, **Cancel** and **Try again**.
- **The details** show a timeline (started, paused by you, resumed, cancelled, finished) and
  every picture's result. Pictures that were made have an **Open** button that goes straight to
  them.
- **Pictures that may already have been made are never tried again silently.** "Try again" says
  that it may make some of them twice.

The bottom bar stays a one-line summary and briefly says when a run ends.

</details>

## 🔒 Your data and privacy

- **Nothing leaves this computer** except the model downloads (the engine and the models, when
  you press Install or Download). Your stories, characters, photos and pictures stay here.
- **Photos stay on this computer.** The picture engine uses them here to draw a likeness. They
  are saved without their metadata (EXIF, GPS).
- **Books are plain folders** in your books folder (default `~/Documents/BookCreator`): YAML,
  JSON and images that you can back up, copy or move.
- **Preferences and your own presets** live in `~/.config/bookcreator`.

<details>
<summary>Upgrading from a version that used paid services?</summary>

<br>

Earlier versions of BookCreator could use paid services and kept their keys in the operating
system's keyring (service `bookcreator`). This version never reads them. To remove them:

```bash
uvx keyring del bookcreator openai_api_key
uvx keyring del bookcreator anthropic_api_key
```

A key that is not there gives an error, which you can ignore. If you had set `OPENAI_API_KEY` or
`ANTHROPIC_API_KEY` in your shell, you can remove those lines too.

</details>

## ⚠️ Limits

- Reference pictures make characters much more consistent from page to page, but they do not
  guarantee it. Look at every picture and choose: nothing is chosen for you.
- The PDF is RGB, for printing at home or at a print shop that accepts RGB PDFs. There is no
  PDF/X and no CMYK conversion.

## 🔧 Development

```bash
uv run pytest -q                   # backend tests: no GPU, no downloads
npm --prefix web test              # interface tests (Vitest)
npm --prefix web run check         # type checks (svelte-check)
npx --prefix web playwright test   # end to end: whole books in a real browser
```

The end-to-end tests start `bookcreator.testing.serve` with fake providers and a temporary data
folder, and serve the built interface (run `npm --prefix web run build` first). Install the
browser once with `npx --prefix web playwright install chromium`.

**Continuous integration.** [GitHub Actions](.github/workflows/ci.yml) runs all four on every
push to `master` and every pull request, without the `local` extra: no GPU, no torch, nothing
downloaded. Tests that need the GPU are marked `gpu` and skipped there.

> [!TIP]
> `BOOKCREATOR_FAKE_PROVIDERS=1 uv run bookcreator` starts the desktop app with fake text and
> image providers: no GPU, no downloads. A **Test mode** banner shows, and books made in it
> are marked *Made in test mode*. It is for development only: it is read in one place
> (`context.default_context`), only the exact value `1` switches it on, and it is off by default.

<details>
<summary><b>Project layout</b></summary>

```text
src/bookcreator/
├── app.py          desktop window (pywebview + Qt) and launcher
├── api/            FastAPI routes the interface talks to
├── core/           the book model, storage, validation, "out of date" tracking
├── services/       story, plan, characters, places, illustrations, layout, export
├── story/          the story writer and the page planner
├── engine/         the local AI engine (Ollama), its models, the graphics card's turns
├── text/           the story model's client
├── images/         prompts, the reference budget, the local GPU engine
├── jobs/           the run queue, its logs, pause / resume / cancel
├── render/         HTML → PDF (WeasyPrint) and the print checks
├── presets/        built-in styles, formats and their sample pictures
├── settings/       preferences
└── testing/        fake providers and the test server
web/                the interface: Svelte 5 + TypeScript (Vite, Vitest, Playwright)
scripts/            manual GPU scripts: style samples, the places check
packaging/          desktop entry and icon
```

</details>

<details>
<summary><b>Useful scripts</b></summary>

| Script | What it does |
|---|---|
| `scripts/generate_style_samples.py` | Makes the built-in styles' sample pictures on the local GPU. |
| `scripts/check_places_local.py` | Checks places and things on the local GPU and measures time and memory. |
| `packaging/install-desktop-entry.sh` | Adds BookCreator to your application menu. |

</details>

---

<div align="center">
<sub>Made for bedtime stories, birthday gifts and comics drawn with your kids. 📚</sub>
</div>
