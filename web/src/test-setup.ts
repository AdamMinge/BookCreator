import '@testing-library/jest-dom/vitest'

// jsdom has no layout: a stand-in that never reports a size (components fall back to defaults).
if (typeof globalThis.ResizeObserver === 'undefined') {
  globalThis.ResizeObserver = class {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
  }
}
