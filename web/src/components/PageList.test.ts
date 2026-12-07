import { render, screen } from '@testing-library/svelte'
import { describe, expect, it, vi } from 'vitest'
import type { PagePlan } from '../lib/types'
import PageList from './PageList.svelte'

function plan(beatIds: string[][]): PagePlan {
  return {
    pages: beatIds.map((ids, i) => ({
      id: `page-${i + 1}`,
      template: 'image_above_text',
      panels: [{ id: `panel-${i + 1}`, beat_ids: ids, illustration_id: `ill-${i + 1}`, narration: '', lines: [] }],
    })),
    illustrations: beatIds.map((_, i) => ({
      id: `ill-${i + 1}`,
      kind: 'scene' as const,
      description: `Scene ${i + 1}`,
      cast: [],
      aspect_ratio: 1,
    })),
  }
}

function show(beatIds: string[][]) {
  render(PageList, {
    plan: plan(beatIds),
    problems: [],
    characters: [],
    templates: ['image_above_text'],
    disabled: false,
    onedit: vi.fn(),
    onmove: vi.fn(),
    ontemplate: vi.fn(),
    onsplit: vi.fn(),
    onmerge: vi.fn(),
  })
}

describe('PageList', () => {
  it('does not show internal ids such as b1', () => {
    show([['b1'], ['b2', 'b3'], ['beat-7f3a']])
    const list = screen.getByRole('list', { name: 'Pages' })
    expect(list).not.toHaveTextContent(/\bb\d\b/)
    expect(list).not.toHaveTextContent('beat-7f3a')
    expect(list).toHaveTextContent('Story part 1')
    expect(list).toHaveTextContent('Story parts 2, 3')
    expect(list).toHaveTextContent('1 story part')
  })

  it('says so when a page has no story text behind it', () => {
    show([[]])
    expect(screen.getByRole('list', { name: 'Pages' })).toHaveTextContent('no story parts')
  })
})
