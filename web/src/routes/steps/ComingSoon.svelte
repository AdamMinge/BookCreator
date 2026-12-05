<script lang="ts">
  let { title, text }: { title: string; text: string } = $props()
</script>

<section class="soon card">
  <div class="art" aria-hidden="true">✦</div>
  <h1>{title}</h1>
  <p class="muted">{text}</p>
  <p class="muted">This step is coming soon. Your book is saved and will be waiting here.</p>
</section>

<style>
  .soon {
    max-width: 36rem;
    padding: 2.5rem 2rem;
    text-align: center;
    display: grid;
    gap: 0.7rem;
    justify-items: center;
  }
  .art {
    width: 4rem;
    height: 4rem;
    display: grid;
    place-items: center;
    font-size: 1.8rem;
    border-radius: 50%;
    background: var(--accent-soft);
    color: var(--accent);
  }
</style>
