<script lang="ts">
  // The app's sidebar, as in FlowForge: the brand, the main navigation and, while a book is open, that book's steps;
  // a new book, the theme and the collapse button at the foot. Collapsed (the author's choice, kept) or in a narrow
  // window it is a rail of icons.
  import { onMount } from 'svelte'
  import { bookNav } from '../lib/bookNav'
  import { hrefFor, route } from '../lib/stores'
  import Icon from './icons/Icon.svelte'
  import type { IconName } from './icons/icons'
  import Sidebar from './Sidebar.svelte'
  import ThemeToggle from './ThemeToggle.svelte'

  const KEY = 'bookcreator.sidebar'
  const NARROW = '(max-width: 900px)'

  function stored(): boolean {
    try {
      return localStorage.getItem(KEY) === 'collapsed'
    } catch {
      return false
    }
  }

  let collapsed = $state(stored())
  let narrow = $state(false)
  const compact = $derived(collapsed || narrow)

  function setCollapsed(value: boolean) {
    collapsed = value
    try {
      localStorage.setItem(KEY, value ? 'collapsed' : 'expanded')
    } catch {
      // not stored: the choice still holds until the window closes
    }
  }

  onMount(() => {
    const query = window.matchMedia?.(NARROW)
    if (!query) return
    narrow = query.matches
    const change = (event: MediaQueryListEvent) => (narrow = event.matches)
    query.addEventListener('change', change)
    return () => query.removeEventListener('change', change)
  })

  type Item = { name: string; href: string; icon: IconName; current: 'page' | 'true' | undefined }
  const items = $derived<Item[]>([
    {
      name: 'Library',
      href: hrefFor({ name: 'library' }),
      icon: 'library',
      // a book and a new book are inside the library
      current: $route.name === 'library' ? 'page' : $route.name === 'new' || $route.name === 'book' ? 'true' : undefined,
    },
    { name: 'Presets', href: hrefFor({ name: 'presets' }), icon: 'palette', current: $route.name === 'presets' ? 'page' : undefined },
    { name: 'Settings', href: hrefFor({ name: 'settings' }), icon: 'settings', current: $route.name === 'settings' ? 'page' : undefined },
  ])
</script>

<aside class="side" class:compact>
  <a class="brand" href="#/" aria-label="BookCreator, your books" title={compact ? 'BookCreator' : undefined}>
    <span class="logo" aria-hidden="true"><Icon name="book" size={14} /></span>
    <span class="name" class:visually-hidden={compact}>BookCreator</span>
  </a>

  <nav aria-label="Main">
    {#each items as item (item.name)}
      <a href={item.href} aria-current={item.current} title={compact ? item.name : undefined}>
        <Icon name={item.icon} size={16} />
        <span class="label" class:visually-hidden={compact}>{item.name}</span>
      </a>
    {/each}
  </nav>

  <div class="book">
    {#if $bookNav}
      {#if !compact}
        <div class="book-head">
          <p class="eyebrow">Book</p>
          <p class="book-title" title={$bookNav.book.spec.title}>{$bookNav.book.spec.title}</p>
        </div>
      {/if}
      <Sidebar bookId={$bookNav.id} step={$bookNav.step} book={$bookNav.book} stepStatus={$bookNav.stepStatus} {compact} />
    {/if}
  </div>

  <div class="foot">
    <a class="btn primary new" href={hrefFor({ name: 'new' })} title={compact ? 'New book' : undefined}>
      <Icon name="plus" size={16} />
      <span class:visually-hidden={compact}>New book</span>
    </a>
    <div class="tools">
      <ThemeToggle {compact} up />
      {#if !narrow}
        <button
          class="btn quiet small collapse"
          type="button"
          aria-label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
          title={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
          onclick={() => setCollapsed(!collapsed)}
        >
          <Icon name={collapsed ? 'chevron-right' : 'chevron-left'} size={16} />
        </button>
      {/if}
    </div>
  </div>
</aside>

<style>
  .side {
    display: flex;
    flex-direction: column;
    flex: none;
    gap: var(--space-3);
    width: var(--sidebar-w);
    height: 100%;
    min-height: 0;
    padding: var(--space-4) var(--space-3) var(--space-3);
    background: var(--sidebar-bg);
    border-right: 1px solid var(--border);
    transition: width var(--dur) var(--ease);
  }
  .side.compact {
    width: var(--rail-w);
    padding-inline: var(--space-2);
  }
  .brand {
    display: flex;
    align-items: center;
    gap: var(--space-2);
    margin: 0 var(--space-2) var(--space-2);
    color: var(--text);
    font-weight: 700;
    font-size: var(--text-l);
    letter-spacing: -0.01em;
    text-decoration: none;
  }
  .compact .brand {
    justify-content: center;
    margin-inline: 0;
  }
  .logo {
    flex: none;
    display: grid;
    place-items: center;
    width: 24px;
    height: 24px;
    border-radius: 7px;
    background: var(--accent-btn);
    box-shadow: var(--btn-glow);
    color: var(--on-accent);
  }
  nav {
    display: grid;
    gap: 2px;
  }
  nav a {
    display: flex;
    align-items: center;
    gap: var(--space-2);
    padding: 6px var(--space-2);
    border-radius: var(--radius-s);
    color: var(--text);
    text-decoration: none;
    transition: background-color var(--dur-fast) var(--ease);
  }
  nav a:hover {
    background: var(--hover-bg);
  }
  nav a[aria-current='page'],
  nav a[aria-current='true'] {
    background: var(--selected-bg);
    box-shadow: var(--inset-hi), 0 0 0 1px var(--selected-border);
    font-weight: 650;
  }
  .compact nav a {
    justify-content: center;
  }
  .label {
    flex: 1;
  }
  .book {
    flex: 1;
    display: flex;
    flex-direction: column;
    gap: var(--space-2);
    min-height: 0;
    overflow-y: auto;
    padding-top: var(--space-3);
    border-top: 1px solid var(--border);
  }
  .book-head {
    display: grid;
    gap: 2px;
    padding: 0 var(--space-2);
  }
  .book-title {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    font-weight: 650;
  }
  .foot {
    display: grid;
    gap: var(--space-2);
    padding-top: var(--space-3);
    border-top: 1px solid var(--border);
  }
  .new {
    width: 100%;
  }
  .compact .new {
    padding-inline: 0;
  }
  .tools {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: var(--space-2);
  }
  .compact .tools {
    flex-direction: column;
  }
  .collapse {
    padding-inline: 6px;
  }
</style>
