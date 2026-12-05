// The choices the settings screens offer. Providers are named by the ids the backends register.

export const TEXT_PROVIDERS = [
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

export const FONTS = [
  { id: 'serif', label: 'Serif' },
  { id: 'sans', label: 'Sans serif' },
  { id: 'comic', label: 'Comic lettering' },
]
