import { svelte } from '@sveltejs/vite-plugin-svelte'
import { svelteTesting } from '@testing-library/svelte/vite'
import { defineConfig } from 'vitest/config'

// The build goes straight into the Python package, which serves it (see api/server.py).
export default defineConfig({
  plugins: [svelte(), svelteTesting()],
  build: {
    outDir: '../src/bookcreator/web_dist',
    emptyOutDir: true,
  },
  test: {
    environment: 'jsdom',
    setupFiles: ['./src/test-setup.ts'],
    include: ['src/**/*.test.ts'],
    restoreMocks: true,
  },
})
