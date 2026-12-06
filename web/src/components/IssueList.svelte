<script lang="ts">
  import { STEPS, hrefFor } from '../lib/stores'
  import type { CheckIssue, Severity } from '../lib/types'

  let { bookId, issues }: { bookId: string; issues: CheckIssue[] } = $props()

  const GROUPS: { severity: Severity; label: string }[] = [
    { severity: 'error', label: 'Errors' },
    { severity: 'warning', label: 'Warnings' },
    { severity: 'info', label: 'Accepted as is and notes' },
  ]

  const groups = $derived(
    GROUPS.map((g) => ({ ...g, items: issues.filter((i) => i.severity === g.severity) })).filter((g) => g.items.length > 0),
  )

  const stepLabel = (step: string) => STEPS.find((s) => s.id === step)?.label ?? step
  // Where an issue is fixed: its step, with what to look at there.
  const href = (issue: CheckIssue) =>
    hrefFor({ name: 'book', id: bookId, step: issue.step, ...(issue.target ? { focus: issue.target } : {}) })
</script>

{#if issues.length === 0}
  <p class="muted">Nothing to fix.</p>
{:else}
  {#each groups as group (group.severity)}
    <div role="group" aria-label={group.label} class="group {group.severity}">
      <h3>{group.label} <span class="count">{group.items.length}</span></h3>
      <ul>
        {#each group.items as issue, i (i)}
          <li>
            <span class="message">
              {#if issue.code === 'accepted_image'}<span class="badge done">Accepted as is</span>{/if}
              {issue.message}
            </span>
            <a class="btn small quiet" href={href(issue)}>Go to {stepLabel(issue.step)}</a>
          </li>
        {/each}
      </ul>
    </div>
  {/each}
{/if}

<style>
  .group {
    border-left: 4px solid var(--line);
    padding-left: 0.9rem;
    display: grid;
    gap: 0.4rem;
  }
  .group.error {
    border-left-color: var(--danger);
  }
  .group.warning {
    border-left-color: var(--attention);
  }
  h3 {
    margin: 0;
    font-size: 1rem;
  }
  .count {
    color: var(--ink-2);
    font-weight: 500;
  }
  ul {
    list-style: none;
    margin: 0;
    padding: 0;
    display: grid;
    gap: 0.35rem;
  }
  li {
    display: flex;
    gap: 0.75rem;
    align-items: baseline;
    justify-content: space-between;
  }
  .message {
    flex: 1;
  }
  a {
    white-space: nowrap;
    text-decoration: none;
  }
</style>
