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
    GROUPS.map((g) => ({ ...g, items: issues.filter((i) => i.severity === g.severity) }))
      .filter((g) => g.items.length > 0)
      .map((g) => ({ ...g, rows: rowsOf(g.items) })),
  )

  // Notes of the same kind say the same thing about different pages: one line with a count, and
  // the pages in a fold. Said in words for the kinds that are known.
  const SAME: Record<string, (n: number) => string> = {
    low_resolution: (n) => `${n} pictures will print a little soft`,
    stale_image: (n) => `${n} pictures are out of date`,
    accepted_image: (n) => `${n} pictures are accepted as they are`,
    missing_image: (n) => `${n} pictures are missing`,
    bubble_outside_safe: (n) => `${n} speech bubbles reach past the safe margin`,
    missing_glyph: (n) => `${n} pages use letters the book font does not have`,
  }
  // A soft picture is fixed nowhere else (a new version is as soft): no "Go to" link for it.
  const NO_LINK = new Set(['low_resolution'])

  type Row = { kind: 'one'; issue: CheckIssue } | { kind: 'many'; code: string; items: CheckIssue[] }

  function rowsOf(items: CheckIssue[]): Row[] {
    const rows: Row[] = []
    for (const issue of items) {
      const same = rows.find((r): r is Extract<Row, { kind: 'many' }> => r.kind === 'many' && r.code === issue.code)
      if (same) {
        same.items.push(issue)
        continue
      }
      if (items.filter((i) => i.code === issue.code).length > 1) rows.push({ kind: 'many', code: issue.code, items: [issue] })
      else rows.push({ kind: 'one', issue })
    }
    return rows
  }

  const summary = (code: string, items: CheckIssue[]) => SAME[code]?.(items.length) ?? `${items.length} notes like this one: ${items[0].message}`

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
        {#each group.rows as row, i (i)}
          <li>
            {#if row.kind === 'one'}
              <span class="message">
                {#if row.issue.code === 'accepted_image'}<span class="badge">Accepted as is</span>{/if}
                {row.issue.message}
              </span>
              {#if !NO_LINK.has(row.issue.code)}<a class="btn small quiet" href={href(row.issue)}>Go to {stepLabel(row.issue.step)}</a>{/if}
            {:else}
              <details class="message">
                <summary>{summary(row.code, row.items)}</summary>
                <ul class="same">
                  {#each row.items as issue, j (j)}<li>{issue.message}</li>{/each}
                </ul>
              </details>
              {#if !NO_LINK.has(row.code)}
                <a class="btn small quiet" href={hrefFor({ name: 'book', id: bookId, step: row.items[0].step })}>Go to {stepLabel(row.items[0].step)}</a>
              {/if}
            {/if}
          </li>
        {/each}
      </ul>
    </div>
  {/each}
{/if}

<style>
  .group {
    border-left: 4px solid var(--border);
    padding-left: 0.9rem;
    display: grid;
    gap: 0.4rem;
  }
  .group.error {
    border-left-color: var(--tone-bad-fg);
  }
  .group.warning {
    border-left-color: var(--tone-attention-fg);
  }
  h3 {
    margin: 0;
    font-size: 1rem;
  }
  .count {
    color: var(--text-muted);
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
  summary {
    cursor: pointer;
  }
  .same {
    margin: 0.3rem 0 0;
    padding-left: 1.2rem;
    list-style: disc;
    color: var(--text-muted);
    font-size: 0.9rem;
  }
</style>
