<script lang="ts">
  import AppSidebar from './components/AppSidebar.svelte'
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
  <AppSidebar />
  <div class="column">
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
    display: flex;
    height: 100%;
  }
  .column {
    flex: 1;
    display: grid;
    grid-template-rows: auto minmax(0, 1fr);
    min-width: 0;
    min-height: 0;
  }
  .content {
    min-height: 0;
  }
  .scroll {
    height: 100%;
    overflow-y: auto;
    /* the containing block of absolutely positioned content, so the pane clips it rather than the window */
    position: relative;
  }
</style>
