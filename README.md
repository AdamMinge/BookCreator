<p align="center">
  <img src="docs/assets/banner.svg" alt="BookCreator: picture books and comics, made on your computer" width="100%">
</p>

<p align="center">
  <a href="https://github.com/AdamMinge/BookCreator/actions/workflows/ci.yml"><img alt="CI" src="https://img.shields.io/github/actions/workflow/status/AdamMinge/BookCreator/ci.yml?branch=master&style=flat-square&label=CI&labelColor=0b0d12"></a>
  <img alt="Python 3.12" src="https://img.shields.io/badge/python-3.12-8b4dff?style=flat-square&labelColor=0b0d12">
  <img alt="Svelte 5 and TypeScript" src="https://img.shields.io/badge/interface-Svelte%205%20%C2%B7%20TypeScript-8b4dff?style=flat-square&labelColor=0b0d12">
  <img alt="FastAPI and WeasyPrint" src="https://img.shields.io/badge/app-FastAPI%20%C2%B7%20WeasyPrint-8b4dff?style=flat-square&labelColor=0b0d12">
  <img alt="Pictures: FLUX.2 klein 4B on your GPU" src="https://img.shields.io/badge/pictures-FLUX.2%20klein%204B-8b4dff?style=flat-square&labelColor=0b0d12">
  <img alt="Stories: Qwen3.5 9B through Ollama" src="https://img.shields.io/badge/stories-Qwen3.5%209B%20%C2%B7%20Ollama-8b4dff?style=flat-square&labelColor=0b0d12">
  <img alt="No account needed" src="https://img.shields.io/badge/no%20account-needed-6d7cff?style=flat-square&labelColor=0b0d12">
</p>

<p align="center">
  <b>Your characters, your story, your pictures: a whole book, made on your own computer.</b><br>
  BookCreator writes the story with you, plans the pages, draws every picture in the art style you
  chose, lays out the text and exports a print-ready PDF. Nothing is chosen for you, and every step
  can be changed and redone.
</p>

<p align="center">
  <a href="#-features">Features</a> ·
  <a href="#-art-styles">Art styles</a> ·
  <a href="#-a-look-around">A look around</a> ·
  <a href="#-how-it-works">How it works</a> ·
  <a href="#-quick-start">Quick start</a> ·
  <a href="#-ai-on-this-computer">AI on this computer</a> ·
  <a href="#-development">Development</a>
</p>

---

## ✦ Features

<table>
<tr>
<td width="50%" valign="top">

**📖 A whole book, step by step**<br>
The story comes first: an idea, an outline, the text of every page. Then who and what is in it,
and the pictures last. Eight steps in the sidebar, each with a ring that shows whether it is done,
a draft, or needs you.

**📝 As much text as you like**<br>
A few sentences under a large picture, a paragraph or two, or a short scene with a small picture.
A picture on every page, every second or every third; any page can be switched to text only and back.

**🧒 Characters that stay recognisable**<br>
Name the main characters, or none: the app reads the finished story and lists who matters in it, for
you to check and change before anything is drawn. Each character gets an approved look and a set of reference pictures (face, full body,
three-quarter) that go with every picture they appear in. Start from a description, or from your
own photos, redrawn in the book's style.

**🏡 Places and things too**<br>
The places and things that matter are listed from the story too, and you can add Grandma's garden
or a yellow toy sailboat. Each has its own approved look, so the same kitchen is the same kitchen
on page 3 and page 11.

**🖼️ Many versions to choose from**<br>
Every picture is made in several versions, and you pick the one you like. A small *pilot* comes
first, so you can check the look before the whole book is drawn. A picture checker rereads each
new picture and redraws one with the wrong characters.

</td>
<td width="50%" valign="top">

**↩️ Going back is safe**<br>
Every outline, story and page plan is kept as a version. Change a character, a place or the art
style and the app marks exactly the pictures it affects: **Redraw** them, **Keep all as they are**,
or review them one by one.

**💬 Picture books and comics**<br>
An A4 picture book, a 21 × 21 cm square picture book, or an A4 comic with one to four panels per
page and speech bubbles you drag into place. Crop and zoom every picture on the page.

**📊 Activity you can follow**<br>
A side panel lists everything that runs, with a timeline and a result for every picture.
**Pause**, **Resume**, **Cancel** or **Try again**, and always know what needs you.

**🔒 On your computer, unless you choose otherwise**<br>
A local story model writes and a local GPU engine draws: no account and nothing to pay. If you
prefer, OpenAI can write the text with your own API key. Pictures are always made locally.

</td>
</tr>
</table>

<p align="center">🌍 <b>26 story languages</b>, English and Polski included · 🌗 <b>Dark, light or automatic</b> theme</p>

## ✦ Art styles

Five built-in styles, each shown with a sample made on the local engine: the same samples the app
shows when you choose a style. Duplicate any of them and edit it into your own.

<table>
  <tr>
    <td align="center" width="20%"><img src="src/bookcreator/presets/builtin/samples/storybook.png" width="150" alt="Classic storybook sample"><br><b>Classic storybook</b><br><sub>Warm gouache and coloured pencil</sub></td>
    <td align="center" width="20%"><img src="src/bookcreator/presets/builtin/samples/watercolor.png" width="150" alt="Watercolor sample"><br><b>Watercolor</b><br><sub>Soft washes, visible paper</sub></td>
    <td align="center" width="20%"><img src="src/bookcreator/presets/builtin/samples/anime-film.png" width="150" alt="Anime film sample"><br><b>Anime film</b><br><sub>Lush painted backgrounds</sub></td>
    <td align="center" width="20%"><img src="src/bookcreator/presets/builtin/samples/flat-vector.png" width="150" alt="Flat vector sample"><br><b>Flat vector</b><br><sub>Clean shapes, no outlines</sub></td>
    <td align="center" width="20%"><img src="src/bookcreator/presets/builtin/samples/ink-comic.png" width="150" alt="Ink comic sample"><br><b>Ink comic</b><br><sub>Bold ink, made for comics</sub></td>
  </tr>
</table>

## ✦ A look around

> These screenshots come from the built-in test server: the books were typed in by hand and no
> pictures have been drawn in them yet. The style pictures are real output of the local engine.

<table>
<tr>
<td colspan="2"><img src="docs/screenshots/story.png" alt="The Story step of The Moon Rabbit: the premise, tone, themes, must-include and avoid lists and the main characters, with the book's eight steps in the sidebar"></td>
</tr>
<tr>
<td colspan="2" align="center"><b>The story</b>: give the idea, the tone, what must or must not happen and, if you like, the main characters; the AI writes an outline, then the story, and you edit and approve it. The book's eight steps sit in the sidebar.</td>
</tr>
<tr>
<td width="50%"><img src="docs/screenshots/new-book.png" alt="New book: format cards and art-style cards with their sample pictures"></td>
<td width="50%"><img src="docs/screenshots/characters.png" alt="Characters: Mira's card with her role, looks and personality"></td>
</tr>
<tr>
<td align="center"><b>A new book</b>: a format and an art style, each with a preview</td>
<td align="center"><b>Characters</b>: who they are and how they look, before their reference pictures are drawn</td>
</tr>
<tr>
<td width="50%"><img src="docs/screenshots/library.png" alt="The library in the dark theme: three books"></td>
<td width="50%"><img src="docs/screenshots/library-light.png" alt="The library in the light theme"></td>
</tr>
<tr>
<td align="center"><b>The library</b>: every book with its format, its next step and its pages</td>
<td align="center"><b>Dark or light</b>: or following your system, from the theme menu</td>
</tr>
<tr>
<td width="50%"><img src="docs/screenshots/presets.png" alt="Presets: the Watercolor style with its sample, description and prompt"></td>
<td width="50%"><img src="docs/screenshots/settings.png" alt="Settings: stories, pictures and the local GPU engine"></td>
</tr>
<tr>
<td align="center"><b>Presets</b>: formats and art styles; duplicate one to make your own</td>
<td align="center"><b>Settings</b>: versions per picture, pilots, quality and a request limit per run</td>
</tr>
</table>

## ✦ How it works

```mermaid
flowchart LR
    A["⚙️ Book settings"] --> B["✍️ Story"]
    B --> C["📄 Pages"]
    C --> D["🧒 Characters"]
    D --> E["🏡 Places & things"]
    E --> F["🎨 Illustrations"]
    F --> G["📐 Layout"]
    G --> H["🖨️ Export PDF"]
```

| Step | What you do |
|---|---|
| ⚙️ **Book settings** | Title, audience, genre, language, how much text a page has and how often a picture. |
| ✍️ **Story** | Give the idea and the tone, and name the main characters if you like. The AI writes an outline, then the story, then lists the characters and places that matter in it. You edit and approve the story. |
| 📄 **Pages** | The story is spread over the pages you chose. Split, merge or change any page, or make it text only. |
| 🧒 **Characters** | Read and change the characters of the story, add photos if you have them. Then generate looks, choose one and approve it. |
| 🏡 **Places & things** | The same for the places and things that come back on many pages. |
| 🎨 **Illustrations** | A pilot first, then every picture, each in several versions. Choose the one you like. |
| 📐 **Layout** | Place the text and the speech bubbles. Crop and zoom the pictures. |
| 🖨️ **Export** | A PDF for home or a print shop, checked for resolution and missing pieces. |

Under the hood it is one desktop app. Only the model downloads reach the internet, and the text of
a book you let OpenAI write:

```mermaid
flowchart LR
    W["🪟 Desktop window<br/>pywebview · Qt"] --> UI["🎨 Interface<br/>Svelte 5 · TypeScript"]
    UI -- "REST + WebSocket<br/>127.0.0.1 only" --> API["⚡ FastAPI<br/>routes · jobs"]
    API --> SVC["📚 Services<br/>story · characters · pictures · layout"]
    SVC --> BOOK[("📁 Book folder<br/>YAML · JSON · PNG")]
    SVC --> OLL["🧠 Ollama<br/>Qwen3.5 9B · picture checker"]
    SVC --> GPU["🎮 GPU worker<br/>FLUX.2 klein 4B"]
    SVC --> PDF["🖨️ WeasyPrint<br/>HTML → PDF"]
```

## ✦ Quick start

| You need | |
|---|---|
| 🐍 **[uv](https://docs.astral.sh/uv/)** | Installs the pinned Python 3.12 by itself. |
| 🟩 **[Node.js](https://nodejs.org/) 20+** | Builds the interface once. |
| 📄 **WeasyPrint libraries** | Debian/Ubuntu: `sudo apt install libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz-subset0` |
| 🎮 **NVIDIA GPU, 8 GB+** | Draws the pictures and runs the story model. |

```bash
git clone https://github.com/AdamMinge/BookCreator.git && cd BookCreator

uv sync --extra local              # with the picture engine's packages (torch with CUDA: large)
npm --prefix web ci                # the interface's dependencies
npm --prefix web run build         # builds the interface into src/bookcreator/web_dist

uv run --extra local bookcreator   # add --debug to log what the app does
```

> [!NOTE]
> A plain `uv sync` removes the extra again, so keep passing `--extra local`.

**First run.** Open **Settings**, install the local AI engine and the story model, then download
the picture engine's model (see [AI on this computer](#-ai-on-this-computer)). Until then, the
Story step says what is missing and has a button that opens Settings at that place.

**In your application menu.** `packaging/install-desktop-entry.sh` writes
`~/.local/share/applications/bookcreator.desktop`, pointing at this checkout's
`.venv/bin/bookcreator`, and installs the icon. Nothing is installed system-wide; run it again if
you move the checkout.

## ✦ AI on this computer

BookCreator is local by default: there is no account, and nothing is paid for. (OpenAI can write
the text instead: see [below](#stories-written-by-openai-optional).) Four
pieces do the work:

| | What it does | Download | Where |
|---|---|---|---|
| 🧠 **Local AI engine** | Runs the story model and the picture checker ([Ollama](https://ollama.com), set up and run by BookCreator). | ~1.7 GB | **Settings → Local AI engine** |
| ✍️ **Story model** | Qwen3.5 9B. Writes the outline, the story and the page plan. | ~6.6 GB | **Settings → Local AI engine** |
| 🔍 **Picture checker** | Checks each new picture for the right characters and redraws a wrong one (up to 2 more times). Can be switched off. | ~3.3 GB | **Settings → Local AI engine** |
| 🎨 **Picture engine** | FLUX.2 klein 4B on your NVIDIA GPU. Draws every picture. | ~16 GB | **Settings → Pictures → Local GPU engine** |

Nothing is downloaded by itself: every **Install** or **Download** button shows the size first, and
you can cancel and continue later. Every batch of pictures is announced before it starts, and a run
stops at your request limit (100 by default), so a mistake cannot run on and on.

- **One graphics card, taking turns.** An 8 GB card holds one model at a time, so stories and
  pictures take turns, and each says so while it waits. You can stop either one meanwhile.
- **Quality** is *Fast*, *Balanced* or *Best*. A picture takes about 12–30 s on an RTX 4060 Laptop
  (8 GB). **At most 3 characters** fit in one picture: four came out wrong in every try on an 8 GB
  card, so the app refuses them and says why.
- **Books in other languages** get a language check that rereads and fixes the text. Read the story
  through before you print all the same: the model's Polish, for example, is good but not perfect.
- **Already running Ollama yourself?** The app uses it and says so in Settings.

<details>
<summary><b>The reference budget</b>: how many reference pictures fit in one picture, measured</summary>

<br>

An image engine takes only so many reference images per picture, and BookCreator never drops one
quietly. Each character brings 2 images and each place or thing brings 1. The local engine takes 6
(at 512 px or less: Fast, Balanced and Best) or 4 (at a custom 768 px). A picture over the limit is
refused before anything starts, and one click, **Use one image per character for this picture**,
makes it fit.

Measured on an RTX 4060 Laptop (8 GB, klein-4B NF4, Balanced) with `scripts/check_places_local.py`.
Times include loading the model; memory is the whole board's peak.

| Picture | Needed / limit | Time | Peak memory |
|---|---|---|---|
| 2 characters + a place | 5 / 6 | 28.6 s | 5008 MiB |
| 1 character + a place + a thing | 4 / 6 | 17.3 s | 3904 MiB |
| 3 characters + a place, lighter mode | 4 / 6 | 16.7 s | 3924 MiB |
| 3 characters + a place, full | 7 / 6 | refused, no picture made | — |

</details>

### Stories written by OpenAI (optional)

In **Settings → Stories**, choose **OpenAI** and save your API key from
[platform.openai.com](https://platform.openai.com). OpenAI bills it by use, apart from a ChatGPT
subscription. The model is `gpt-6-luna`, the low-cost one, unless you enter another name.

- **The choice is for new books.** Change a book you already have in its **Book settings → Advanced**.
- **What is sent:** the book's idea, its story, and the descriptions of its characters and places.
  Photos and pictures are never sent.
- **The key** is kept in your system's keyring, never in a book or a settings file. **Remove key**
  deletes it. Without a working keyring it is kept until you close the app.
- **You need no story model** for these books, and writing does not wait for the graphics card.

## ✦ Your data

- **Nothing leaves this computer** unless you let OpenAI write a book's text (see
  [what is sent](#stories-written-by-openai-optional)). Photos and pictures always stay here, and
  photos are saved without their metadata (EXIF, GPS).
- **Books are plain folders** in your books folder (default `~/Documents/BookCreator`): YAML, JSON
  and images you can back up, copy or move.
- **Presets are copied into each book.** Editing a style or format changes no existing book until
  you choose **Update from preset**, and the app first says which pictures that would make out of date.
- **Preferences and your own presets** live in `~/.config/bookcreator`.

<details>
<summary>Upgrading from a version that used paid services?</summary>

<br>

Earlier versions could use paid services and kept their keys in the system keyring (service
`bookcreator`). An OpenAI key saved then shows up in **Settings → Stories** and is used only for
books you let OpenAI write. Old books stay local until you change them. To remove the old keys:

```bash
uvx keyring del bookcreator openai_api_key
uvx keyring del bookcreator anthropic_api_key
```

A key that is not there gives an error you can ignore.

</details>

> [!IMPORTANT]
> Reference pictures make characters much more consistent from page to page, but they do not
> guarantee it: look at every picture and choose. The PDF is RGB, for home printing or a print shop
> that accepts RGB PDFs (no PDF/X, no CMYK).

## ✦ Development

```bash
uv run pytest -q                   # backend tests: no GPU, no downloads
npm --prefix web test              # interface tests (Vitest)
npm --prefix web run check         # type checks (svelte-check)
npx --prefix web playwright test   # end to end: whole books in a real browser
```

The end-to-end tests start `bookcreator.testing.serve` with fake providers and a temporary data
folder, and serve the built interface (run `npm --prefix web run build` first; install the browser
once with `npx --prefix web playwright install chromium`).
[GitHub Actions](.github/workflows/ci.yml) runs all four on every push to `master` and every pull
request, without the `local` extra: no GPU, no torch, nothing downloaded.

> [!TIP]
> `BOOKCREATOR_FAKE_PROVIDERS=1 uv run bookcreator` starts the app with fake text and picture
> providers: no GPU, no downloads. A **Test mode** banner shows, and books made in it are marked
> *Made in test mode*. It is for development only, and only the exact value `1` switches it on.

The interface shares its "Graphite" design tokens with the sibling app FlowForge
(`web/src/styles/tokens.css`): components use the tokens only, and a test checks every text colour
for contrast in both themes.

<details>
<summary><b>Project layout</b></summary>

```text
src/bookcreator/
├── app.py          desktop window (pywebview + Qt) and launcher
├── api/            FastAPI routes the interface talks to
├── core/           the book model, storage, validation, "out of date" tracking
├── services/       story, plan, characters, places, illustrations, layout, export
├── story/          the story writer, the page planner, and who and what is in a story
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
docs/               the README's banner and screenshots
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

<p align="center"><sub>Made for bedtime stories, birthday gifts and comics drawn with your kids. 📚</sub></p>
