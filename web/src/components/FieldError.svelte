<script lang="ts">
  let { id, message }: { id?: string; message?: string | null } = $props()
</script>

{#if message}
  <p {id} class="field-error" role="alert">{message}</p>
{/if}

<style>
  .field-error {
    margin-top: 0.3rem;
    color: var(--tone-bad-fg);
    font-size: 0.875rem;
  }
</style>
