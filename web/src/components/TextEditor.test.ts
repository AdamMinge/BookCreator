import { render, screen, within } from '@testing-library/svelte'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { BeatText, Character } from '../lib/types'
import TextEditor from './TextEditor.svelte'

const max = { id: 'max', name: 'Max' } as Character
const zo = { id: 'zo', name: 'Zo' } as Character
const bun = { id: 'bun', name: 'Bun' } as Character
const beat = (id: string, speaker = 'max'): BeatText => ({ id, narration: 'N', lines: [{ speaker, text: 'Hi' }] }) as BeatText
const HINT = 'To give a line to someone else, add them to the picture first.'

function show(beats: BeatText[], cast: string[]) {
  const onedit = vi.fn()
  render(TextEditor, { beats, characters: [max, zo, bun], cast, language: 'en', onedit, onleave: vi.fn() })
  return onedit
}

const offered = () => within(screen.getByRole('listbox')).getAllByRole('option').map((o) => o.textContent?.trim())

describe('TextEditor', () => {
  it('gives every speaker control its own id, also when several beats each have a first line', () => {
    show([beat('b1'), beat('b2')], ['max'])
    const ids = screen.getAllByRole('combobox').map((c) => c.id)
    expect(ids).toHaveLength(2)
    expect(new Set(ids).size).toBe(2)
  })

  it("speaker list offers only the panel's picture cast, plus the current speaker marked (not in the picture)", async () => {
    show([beat('b1', 'zo')], ['bun', 'max'])
    const speaker = screen.getByRole('combobox', { name: 'Line 1 speaker' })
    expect(speaker).toHaveTextContent('Zo (not in the picture)')
    await userEvent.click(speaker)
    expect(offered()).toEqual(['Bun', 'Max', 'Zo (not in the picture)'])
    expect(screen.getByText(HINT)).toBeInTheDocument()
  })

  it('a speaker who is in the picture is not marked', async () => {
    show([beat('b1', 'max')], ['max', 'zo'])
    await userEvent.click(screen.getByRole('combobox', { name: 'Line 1 speaker' }))
    expect(offered()).toEqual(['Max', 'Zo'])
  })

  it('offers no separate lines where the dialogue is in the prose, and shows a long text whole', () => {
    const long = { id: 'b1', narration: 'A long page of story. '.repeat(20), lines: [] } as unknown as BeatText
    render(TextEditor, { beats: [long], characters: [max], cast: ['max'], language: 'en', prose: true, onedit: vi.fn(), onleave: vi.fn() })
    expect(screen.queryByRole('button', { name: 'Add a line' })).not.toBeInTheDocument()
    expect(screen.queryByText(HINT)).not.toBeInTheDocument()
    expect(Number(screen.getByRole('textbox', { name: 'Narration' }).getAttribute('rows'))).toBeGreaterThan(8)
  })

  it('a new line goes to the first character in the picture', async () => {
    const beats = [beat('b1')]
    const onedit = show(beats, ['zo', 'max'])
    await userEvent.click(screen.getByRole('button', { name: 'Add a line' }))
    expect(onedit).toHaveBeenCalled()
    expect(beats[0].lines[1]).toEqual({ speaker: 'zo', text: '' })
  })

  it('cannot add a line when the picture shows nobody, and says why', () => {
    show([beat('b1')], [])
    const add = screen.getByRole('button', { name: 'Add a line' })
    expect(add).toBeDisabled()
    expect(add).toHaveAccessibleDescription(HINT)
  })
})
