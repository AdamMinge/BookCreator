import { render, screen } from '@testing-library/svelte'
import { describe, expect, it, vi } from 'vitest'
import type { BeatText, Character } from '../lib/types'
import TextEditor from './TextEditor.svelte'

const max = { id: 'max', name: 'Max' } as Character
const beat = (id: string): BeatText => ({ id, narration: 'N', lines: [{ speaker: 'max', text: 'Hi' }] }) as BeatText

describe('TextEditor', () => {
  it('gives every speaker control its own id, also when several beats each have a first line', () => {
    render(TextEditor, { beats: [beat('b1'), beat('b2')], characters: [max], language: 'en', onedit: vi.fn(), onleave: vi.fn() })
    const ids = screen.getAllByRole('combobox').map((c) => c.id)
    expect(ids).toHaveLength(2)
    expect(new Set(ids).size).toBe(2)
  })
})
