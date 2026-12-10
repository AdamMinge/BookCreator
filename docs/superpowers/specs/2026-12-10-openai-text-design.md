# Stories written by OpenAI, as a choice: design

Date: 2026-12-10. Part 1 of 2. Part 2 is the story-first flow, with text per page and picture frequency as settings; it gets its own design.

The author agreed to the approach, the order and the points under "Decided" in conversation. Calls I made are marked *my call*.

## Why

The author wants to change the text model from the local one to OpenAI's low-cost one ("Luna"). The local model writes too little (18–35 words a page when asked for 37–56, in *Wika i Ruby*), and its Polish needs correcting. Doing this first lets both writers be compared before the story flow is rebuilt.

## Decided

- The author chooses local or OpenAI in Settings, and can change it per book.
- The API key is kept in the system keyring, never in a book's files.
- Only text goes to OpenAI: the idea, the story and the descriptions. Photos and picture-making stay on this computer.

## Non-goals

- OpenAI pictures, other paid providers, or a ChatGPT-subscription login.
- A cost counter or spending limit in the app.
- Changing how stories are planned or how long pages are (part 2).

## Anti-goals

- A book sending text to OpenAI when nobody chose that. Old books may say `text_provider: openai` from before the local-only change, and must still load as local.
- The key in a file the app writes, a log, an error message or an API answer.
- Any existing picture reading as out of date.

## Approaches

1. **A new setting, `story_writer` (`local` or `openai`).** Chosen. Old files do not have it, so they stay local.
2. Bring back `text_provider: openai`. Less to add, but old books would switch to OpenAI by themselves.
3. Any OpenAI-compatible address. More flexible, but more to set up, and nobody asked for it.

## Design (*my calls*)

- **Settings.** `story_writer` is in the preferences and in each book's generation settings, default `local`. As with the other settings, a new book copies it and existing books keep their own. The OpenAI model name is one app-wide preference, `openai_text_model`, default `gpt-6-luna`: names change, so it is a text box.
- **The key.** One module stores it in the keyring (service `bookcreator`, name `openai_api_key`, as older versions did). Without a working keyring it is kept in memory until the app closes, and Settings says so. The API can set, delete and describe it (saved or not, where, last 4 characters), never return it. `keyring` is imported only when it is needed.
- **Requests.** Chat Completions, streamed, JSON mode, `store: false`. Streaming gives the "words written" progress and lets a stopped run stop. Reasoning effort is left at the model's default. Busy or failing servers are retried twice; a refused key, no credit and an unknown model are not retried, and each says what to do.
- **The graphics card.** An OpenAI run does not take it.
- **What is missing.** Where the app says "install a story model", an OpenAI book without a key says to add the key, with a button that opens that part of Settings.
- **The connection test** asks OpenAI whether the key may use the model. It writes no text and costs nothing.
- **README.** "Local only" becomes "local by default", and says what is sent when OpenAI is chosen.
