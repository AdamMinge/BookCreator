<script lang="ts">
  import type { ApprovalStatus, BatchEstimate } from '../lib/types'
  import ConfirmDialog from './ConfirmDialog.svelte'

  let {
    estimate,
    skipPilot = false,
    names = {},
    budgetKnown = true,
    onchoose,
  }: {
    estimate: BatchEstimate
    /** The author is making everything without checking the pilot first. */
    skipPilot?: boolean
    /** What each picture is called ("Page 3"), by id. */
    names?: Record<string, string>
    /** The picture engine's reference limit could be read, so that `over_budget` says something. */
    budgetKnown?: boolean
    onchoose: (choice: 'cancel' | 'go' | 'approve') => void
  } = $props()

  const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`
  const where = $derived(estimate.paid ? 'to OpenAI (paid)' : 'on this computer (free)')
  const cost = $derived(`This will make ${plural(estimate.requests, 'image request', 'image requests')} ${where}.`)
  // The unit is the image request (pictures × versions); the body says how it adds up.
  const count = $derived(plural(estimate.requests, 'image', 'images'))
  const needsApproval = $derived(estimate.approvals.needed)

  const WORDS: Record<string, Record<ApprovalStatus, string>> = {
    story: {
      approved: '',
      changes_not_approved: 'The story has changes you have not approved.',
      not_approved: 'The story has not been approved.',
    },
    plan: {
      approved: '',
      changes_not_approved: 'The page plan has changes you have not approved.',
      not_approved: 'The page plan has not been approved.',
    },
  }
  const overBudget = $derived(estimate.over_budget ?? [])
  // Such a run is refused before any request is made: nothing here would start it.
  const refused = $derived(overBudget.length > 0)
  const unapproved = $derived(
    [WORDS.story[estimate.approvals.story], WORDS.plan[estimate.approvals.plan]].filter(Boolean),
  )
</script>

<ConfirmDialog
  title={needsApproval ? 'Approve these changes and generate?' : `Make ${count}?`}
  dismissId="cancel"
  onchoose={(id) => onchoose(id as 'cancel' | 'go' | 'approve')}
  choices={needsApproval
    ? [
        { id: 'cancel', label: 'Cancel' },
        { id: 'go', label: 'Generate without approving', disabled: refused },
        { id: 'approve', label: 'Approve and generate', kind: 'primary', disabled: refused },
      ]
    : [
        { id: 'cancel', label: 'Cancel' },
        { id: 'go', label: `Make ${count}`, kind: 'primary', disabled: refused },
      ]}
>
  <div class="details">
    <p class="cost">{cost}</p>
    <p>That is {plural(estimate.scenes, 'picture', 'pictures')}, {plural(estimate.versions, 'version', 'versions')} each.</p>
    {#if estimate.checked && !estimate.paid}
      <!-- a free provider remakes a picture whose check fails (a paid one never makes more) -->
      <p class="muted">Pictures with the wrong characters are made again, up to 2 more times.</p>
    {/if}
    {#if estimate.over_limit}
      <p class="over" role="alert">
        This is more than the limit of {estimate.limit} requests for one run. The run will stop after {estimate.limit} requests and the other
        {estimate.after_limit} will not be made. You can start them again as a new run.
      </p>
    {:else}
      <p class="muted">A run stops after {estimate.limit} requests.</p>
    {/if}
    {#if refused}
      <div class="over" role="alert">
        <p>These pictures need more reference images than the picture engine takes, so they cannot be made as they are:</p>
        <ul>
          {#each overBudget as id (id)}<li>{names[id] ?? id}</li>{/each}
        </ul>
        <p>Take a character, place or thing out of them, or use one image per character in each picture. Then try again.</p>
      </div>
    {:else if !budgetKnown}
      <p class="muted">The picture engine's limit on reference images could not be read, so it could not be checked here. It is checked again when the run starts.</p>
    {/if}
    {#if skipPilot}
      <p class="muted">You are skipping the pilot, so you have not checked that the characters look right first.</p>
    {/if}
    {#if needsApproval}
      {#each unapproved as line (line)}<p class="muted">{line}</p>{/each}
      <p class="muted">Approving only marks what you have now as the version you are happy with. You can still change it.</p>
    {/if}
  </div>
</ConfirmDialog>

<style>
  .details {
    display: grid;
    gap: 0.4rem;
  }
  p {
    margin: 0;
  }
  .cost {
    font-weight: 600;
  }
  .over {
    padding: 0.5rem 0.7rem;
    border-radius: var(--radius-sm);
    background: var(--attention-soft);
    color: var(--attention);
  }
  .over ul {
    margin: 0.2rem 0;
    padding-left: 1.25rem;
  }
</style>
