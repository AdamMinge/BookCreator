import { render, screen } from '@testing-library/svelte'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import PresetPicker from './PresetPicker.svelte'

const style = (id: string, over: Record<string, unknown> = {}) => ({
  id,
  name: id,
  description: `The ${id} look.`,
  palette: ['#112233', '#445566'],
  sample: null,
  sample_url: null,
  builtin: true,
  user: false,
  ...over,
})

describe('PresetPicker styles', () => {
  it('shows the sample picture of a style that has one', () => {
    const { container } = render(PresetPicker, {
      label: 'Art style',
      name: 'style',
      kind: 'style',
      items: [style('storybook', { sample: 'samples/storybook.png', sample_url: '/api/presets/samples/storybook.png' })],
      value: 'storybook',
      onchange: vi.fn(),
    })
    const image = container.querySelector('.thumb img')
    expect(image).not.toBeNull()
    expect(image).toHaveAttribute('src', '/api/presets/samples/storybook.png')
    expect(image).toHaveAttribute('alt', '')
    expect(container.querySelectorAll('.swatch')).toHaveLength(0)
  })

  it('shows the colours of a style that has no sample', () => {
    const { container } = render(PresetPicker, {
      label: 'Art style',
      name: 'style',
      kind: 'style',
      items: [style('watercolor')],
      value: 'watercolor',
      onchange: vi.fn(),
    })
    expect(container.querySelector('.thumb img')).toBeNull()
    expect(container.querySelectorAll('.swatch')).toHaveLength(2)
  })

  it('mixes both in one list and still lets the author choose', async () => {
    const onchange = vi.fn()
    const { container } = render(PresetPicker, {
      label: 'Art style',
      name: 'style',
      kind: 'style',
      items: [style('a', { sample_url: '/api/presets/samples/a.png' }), style('b')],
      value: 'a',
      onchange,
    })
    expect(container.querySelectorAll('.thumb img')).toHaveLength(1)
    expect(container.querySelectorAll('.swatch')).toHaveLength(2)
    await userEvent.click(screen.getByRole('radio', { name: /^b/ }))
    expect(onchange).toHaveBeenCalledWith('b')
  })

  it('falls back to the colours when the picture cannot be loaded', async () => {
    const { container } = render(PresetPicker, {
      label: 'Art style',
      name: 'style',
      kind: 'style',
      items: [style('a', { sample_url: '/api/presets/samples/a.png' })],
      value: 'a',
      onchange: vi.fn(),
    })
    container.querySelector('.thumb img')!.dispatchEvent(new Event('error'))
    await vi.waitFor(() => expect(container.querySelector('.thumb img')).toBeNull())
    expect(container.querySelectorAll('.swatch')).toHaveLength(2)
  })
})
