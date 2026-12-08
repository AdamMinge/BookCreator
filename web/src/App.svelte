<script lang="ts">
  import ConfirmDialog from './components/ConfirmDialog.svelte'
  import QuitNotice from './components/QuitNotice.svelte'
  import TestModeBanner from './components/TestModeBanner.svelte'
  import { closeRequest, quitting } from './lib/closePrompt'
  import { route } from './lib/stores'
  import Book from './routes/Book.svelte'
  import Library from './routes/Library.svelte'
  import NewBook from './routes/NewBook.svelte'
  import PresetEditor from './routes/PresetEditor.svelte'
  import Settings from './routes/Settings.svelte'
</script>

<div class="shell">
  <header class="top">
    <a class="brand" href="#/" aria-label="BookCreator, your books">
      <span class="logo" aria-hidden="true"></span>BookCreator
    </a>
    <nav aria-label="Main">
      <a
        href="#/"
        aria-current={$route.name === 'library' ? 'page' : $route.name === 'new' || $route.name === 'book' ? 'true' : undefined}>Library</a
      >
      <a href="#/presets" aria-current={$route.name === 'presets' ? 'page' : undefined}>Presets</a>
      <a href="#/settings" aria-current={$route.name === 'settings' ? 'page' : undefined}>Settings</a>
    </nav>
  </header>
  <div><TestModeBanner /></div>
  <div class="content">
    {#if $route.name === 'library'}
      <div class="scroll"><Library /></div>
    {:else if $route.name === 'new'}
      <div class="scroll"><NewBook /></div>
    {:else if $route.name === 'presets'}
      <div class="scroll"><PresetEditor /></div>
    {:else if $route.name === 'settings'}
      <div class="scroll"><Settings section={$route.section ?? null} /></div>
    {:else}
      {#key $route.id}
        <Book id={$route.id} step={$route.step} focus={$route.focus ?? null} />
      {/key}
    {/if}
  </div>
</div>

{#if $quitting}
  <QuitNotice mode={$quitting} />
{/if}

{#if $closeRequest}
  {@const request = $closeRequest}
  <ConfirmDialog
    title="Pages are still being generated"
    message="Generation does not continue after you quit. Unfinished work is kept, and you can resume it next time."
    dismissId="stay"
    onchoose={(id) => request.choose(id as 'finish' | 'cancel' | 'stay')}
    choices={[
      { id: 'stay', label: 'Keep working' },
      { id: 'cancel', label: 'Cancel and quit', kind: 'danger' },
      { id: 'finish', label: 'Finish the current item, then quit', kind: 'primary' },
    ]}
  />
{/if}

<style>
  .shell {
    display: grid;
    grid-template-rows: auto auto minmax(0, 1fr);
    height: 100%;
  }
  .top {
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: 0.6rem 1.25rem;
    background: var(--surface);
    border-bottom: 1px solid var(--border);
  }
  .brand {
    display: inline-flex;
    align-items: center;
    gap: 0.6rem;
    font-weight: 700;
    font-size: 1.05rem;
    color: var(--text);
    text-decoration: none;
  }
  .logo {
    width: 1.5rem;
    height: 1.5rem;
    border-radius: 7px;
    background: var(--accent-gradient);
    box-shadow: var(--btn-glow);
  }
  nav {
    display: flex;
    gap: 0.25rem;
  }
  nav a {
    padding: 0.35rem 0.8rem;
    border-radius: var(--radius-s);
    color: var(--text-muted);
    font-weight: 550;
    text-decoration: none;
  }
  nav a:hover {
    background: var(--surface-2);
  }
  nav a[aria-current='page'],
  nav a[aria-current='true'] {
    background: var(--accent-soft);
    color: var(--accent);
  }
  .content {
    min-height: 0;
  }
  .scroll {
    height: 100%;
    overflow-y: auto;
  }
</style>
