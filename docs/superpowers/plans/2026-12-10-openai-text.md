# OpenAI story writer Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A book's text can be written by OpenAI (GPT-6 Luna by default) instead of the local story model.

**Architecture:** A new `story_writer` setting picks the backend in `text/factory.py`. A new `OpenAITextBackend` has the same interface as `LocalTextBackend`, so the planner does not change. The key lives in a small keyring-backed store on `AppContext`.

**Tech Stack:** Python 3.12, httpx, FastAPI, pydantic, keyring; Svelte 5, Vitest.

**Spec:** `docs/superpowers/specs/2026-12-10-openai-text-design.md`

## Global Constraints

- `story_writer` is `"local" | "openai"`, default `"local"`. `text_provider` keeps loading every old value as `"local"`.
- `openai_text_model` is app-wide, default `gpt-6-luna`.
- Keyring service `bookcreator`, name `openai_api_key`; `keyring` is imported only when the key is needed.
- The key never appears in a file, log, exception, repr or API answer (the last 4 characters may).
- Only text is sent to OpenAI, with `store: false`.
- `tests/test_fingerprint_pins.py` stays unchanged.
- Tests never reach the network or the real keyring.

## Review Focus

- A key pasted with spaces or a line break around it: it is trimmed and works (Task 1).
- An old book or prefs file with `text_provider: openai`: stays local (Task 2).
- An account with no credit (a 429 like a busy server's): says so at once, without retries (Task 3).
- A run cancelled while OpenAI is answering or a retry waits: stops, sends nothing more (Task 3).
- An OpenAI book while pictures are being drawn in another book: does not wait for the graphics card (Task 4).

---

### Task 1: The key store and its routes

**Files:** Create `src/bookcreator/settings/openai_key.py`, `src/bookcreator/api/routes/openai_key.py`, `tests/test_openai_key.py`. Modify `pyproject.toml` (`keyring>=25`), `uv.lock`, `context.py`, `api/server.py`, `tests/conftest.py`, `tests/test_local_only.py`.

**Interfaces, produces:**
- `OpenAIKey(memory_only: bool = False)` with `get() -> str | None`, `set(value: str) -> None` (ValueError for an empty or malformed key), `delete() -> None` (`KeyStoreError` if the keyring refuses), `status() -> {"saved": bool, "where": "keyring" | "session" | None, "hint": str}`.
- `AppContext.openai_key: OpenAIKey`; memory only under the fake providers.
- `GET`, `PUT {"value"}` and `DELETE /api/openai-key`, each answering `status()`.

- [ ] Tests: saved in the keyring and read by a new store; trimmed; no keyring or a refusing one gives `where: "session"`; delete forgets both; no answer, 422 or repr contains the key; importing the app does not import `keyring`.
- [ ] Run, see them fail; implement; run, see them pass; commit.

### Task 2: The settings

**Files:** Modify `core/models.py`, `settings/prefs.py`; test `tests/test_openai_text.py`.

**Interfaces, produces:** `StoryWriter = Literal["local", "openai"]`; `GenerationSettings.story_writer`; `Preferences.story_writer`; `Preferences.openai_text_model` (pattern `^[A-Za-z0-9][A-Za-z0-9._:-]{0,99}$`).

- [ ] Tests: defaults; `new_book_spec` copies the writer; old files naming `openai` load as local; `PUT /books/{id}/settings` with `{"generation": {"story_writer": "openai"}}` is saved; a bad model name is a 422 on `openai_text_model`.
- [ ] Run, fail; implement; pass; commit.

### Task 3: The backend

**Files:** Create `src/bookcreator/text/openai.py`; test `tests/test_openai_text.py`.

**Interfaces, produces:** `OpenAITextBackend(api_key, model, *, json_answers=True, transport=None, sleep=..., clock=...)` with `complete(system, user) -> str`, `plain_text()`, `check() -> str`. No `release`: it holds nothing.

- [ ] Tests, on `httpx.MockTransport`: the request (URL, bearer key, model, messages, `stream`, `store: false`, JSON mode only when `json_answers`); pieces joined; words reported; 401, 404 and `insufficient_quota` each give their own message after 1 request; 429, 500 and a dropped connection are retried, 3 requests in all; `finish_reason: "length"`, a refusal and an unfinished stream are errors; a checkpoint that raises stops it mid-answer and mid-wait; `check()` is `GET /v1/models/<model>`; no error contains the key.
- [ ] Run, fail; implement; pass; commit.

### Task 4: Wiring

**Files:** Modify `text/factory.py`, `context.py`, `engine/__init__.py`, `services/story.py`; tests `tests/test_openai_text.py`, `tests/test_local_only.py`.

- [ ] Tests: an `openai` book gets `OpenAITextBackend` with the saved key and model, a `local` one gets the local backend; without a key, `TextError("Add your OpenAI API key in Settings, Stories.")`; `story_model_missing` is true for an OpenAI book without a key and false with one, engine installed or not; its text jobs have `local_gpu=False`.
- [ ] Run, fail; implement; pass; run all of pytest; commit.

### Task 5: The interface

**Files:** Create `web/src/components/OpenAIKeyField.svelte` and its test. Modify `Settings.svelte`, `BookSettings.svelte`, `StoryModelMissing.svelte`, `Story.svelte`, `Pages.svelte`, `Characters.svelte`, `lib/prefsForm.ts`, `lib/bookForm.ts`, `lib/types.ts`, `test-fixtures.ts` and their tests.

- [ ] Settings, Stories: "Stories are written by" (On this computer / OpenAI). With OpenAI: a model box, the key field (password input, Save key, Remove key, saved state) and what is sent and that it is billed. Section id `stories`.
- [ ] Book settings, Advanced: the same choice; the local story model shows only for a local book.
- [ ] The "missing" note takes `writer`; for OpenAI it asks for the key and opens Settings at `stories`.
- [ ] Tests for each; `npm test`, `npm run check`, `npm run build`; commit.

### Task 6: README and a look at the real thing

- [ ] README: local by default, what is sent to OpenAI, where the key is, removing it.
- [ ] Run the app on the test server, look at Settings and Book settings in both themes; run Playwright; commit.
