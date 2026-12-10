import { render, screen, waitFor } from '@testing-library/svelte'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../lib/api')>()),
  api: { get: vi.fn(), put: vi.fn(), post: vi.fn(), del: vi.fn() },
}))

import { api, ApiError } from '../lib/api'
import OpenAIKeyField from './OpenAIKeyField.svelte'

const NONE = { saved: false, where: null, hint: '' }
const SAVED = { saved: true, where: 'keyring', hint: '1234' }
const KEY = 'sk-proj-abcdefghij1234'

beforeEach(() => {
  vi.mocked(api.get).mockResolvedValue(NONE)
})

describe('OpenAIKeyField', () => {
  it('saves a key, then shows only that it is saved and its last characters', async () => {
    vi.mocked(api.put).mockResolvedValue(SAVED)
    render(OpenAIKeyField)
    const box = await screen.findByLabelText('OpenAI API key')
    expect(box).toHaveAttribute('type', 'password')
    expect(screen.getByRole('button', { name: 'Save key' })).toBeDisabled()
    await userEvent.type(box, KEY)
    await userEvent.click(screen.getByRole('button', { name: 'Save key' }))
    expect(api.put).toHaveBeenCalledWith('/openai-key', { value: KEY })
    expect(await screen.findByText(/Saved in your system’s keyring/)).toHaveTextContent('ends in 1234')
    expect(box).toHaveValue('')
  })

  it('saves with Enter', async () => {
    vi.mocked(api.put).mockResolvedValue(SAVED)
    render(OpenAIKeyField)
    await userEvent.type(await screen.findByLabelText('OpenAI API key'), `${KEY}{Enter}`)
    expect(api.put).toHaveBeenCalledWith('/openai-key', { value: KEY })
  })

  it('says when the key only lasts until the app closes', async () => {
    vi.mocked(api.get).mockResolvedValue({ saved: true, where: 'session', hint: '1234' })
    render(OpenAIKeyField)
    expect(await screen.findByText(/until you close BookCreator/)).toBeInTheDocument()
  })

  it('removes the key', async () => {
    vi.mocked(api.get).mockResolvedValue(SAVED)
    vi.mocked(api.del).mockResolvedValue(NONE)
    render(OpenAIKeyField)
    await userEvent.click(await screen.findByRole('button', { name: 'Remove key' }))
    expect(api.del).toHaveBeenCalledWith('/openai-key')
    expect(await screen.findByText('No key is saved yet.')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Remove key' })).not.toBeInTheDocument()
  })

  it('shows why a key was refused and keeps what was typed', async () => {
    vi.mocked(api.put).mockRejectedValue(
      new ApiError(422, 'Some values are not valid.', { fields: { value: 'This does not look like an API key.' } }),
    )
    render(OpenAIKeyField)
    const box = await screen.findByLabelText('OpenAI API key')
    await userEvent.type(box, 'nope{Enter}')
    await waitFor(() => expect(screen.getByText('This does not look like an API key.')).toBeInTheDocument())
    expect(box).toHaveValue('nope')
    expect(box).toHaveAttribute('aria-invalid', 'true')
  })
})
