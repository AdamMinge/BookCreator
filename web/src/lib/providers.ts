// The choices the settings screens offer. Providers are named by the ids the backends register.

export const TEXT_PROVIDERS = [
  { id: 'local', label: 'Local (this computer)' },
  { id: 'anthropic', label: 'Anthropic' },
  { id: 'openai', label: 'OpenAI' },
  { id: 'codex', label: 'Codex CLI' },
  { id: 'ollama', label: 'Ollama' },
]

export const IMAGE_PROVIDERS = [
  { id: 'openai', label: 'OpenAI' },
  { id: 'local', label: 'Local GPU' },
]

export const QUALITIES = [
  { id: 'low', label: 'Low' },
  { id: 'medium', label: 'Medium' },
  { id: 'high', label: 'High' },
]

// The local engine's quality setting: longer takes more time for more detail. No times are
// promised (they depend on the GPU), only the trade.
export const LOCAL_QUALITIES = [
  { id: 'fast', label: 'Fast: quicker, less detail' },
  { id: 'balanced', label: 'Balanced' },
  { id: 'best', label: 'Best: slower, more detail' },
  { id: 'custom', label: 'Custom (advanced)' },
]

export const FONTS = [
  { id: 'serif', label: 'Serif' },
  { id: 'sans', label: 'Sans serif' },
  { id: 'comic', label: 'Comic lettering' },
]
