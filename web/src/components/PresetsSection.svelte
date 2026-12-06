<script lang="ts">
  import { hrefFor } from '../lib/stores'
</script>

<section class="card section" aria-labelledby="presets-title">
  <h2 id="presets-title">Presets</h2>
  <p class="muted">
    Formats and art styles to start new books from. A preset you change later never changes a book that already uses it.
  </p>
  <p><a class="btn" href={hrefFor({ name: 'presets' })}>Edit presets…</a></p>
</section>

<style>
  .section {
    padding: 1.25rem;
    display: grid;
    gap: 0.6rem;
  }
  p {
    margin: 0;
  }
</style>
