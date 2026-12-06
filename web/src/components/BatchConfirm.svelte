<script lang="ts">
  import type { ApprovalStatus, BatchEstimate } from '../lib/types'
  import ConfirmDialog from './ConfirmDialog.svelte'

  let {
    estimate,
    skipPilot = false,
    onchoose,
  }: {
    estimate: BatchEstimate
    /** The author is making everything without checking the pilot first. */
    skipPilot?: boolean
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
        { id: 'go', label: 'Generate without approving' },
        { id: 'approve', label: 'Approve and generate', kind: 'primary' },
      ]
    : [
        { id: 'cancel', label: 'Cancel' },
        { id: 'go', label: `Make ${count}`, kind: 'primary' },
      ]}
>
  <div class="details">
    <p class="cost">{cost}</p>
    <p>That is {plural(estimate.scenes, 'picture', 'pictures')}, {plural(estimate.versions, 'version', 'versions')} each.</p>
    {#if estimate.over_limit}
      <p class="over" role="alert">
        This is more than the limit of {estimate.limit} requests for one run. The run will stop after {estimate.limit} requests and the other
        {estimate.after_limit} will not be made. You can start them again as a new run.
      </p>
    {:else}
      <p class="muted">A run stops after {estimate.limit} requests.</p>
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
</style>
