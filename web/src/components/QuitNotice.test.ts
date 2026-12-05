import { render, screen } from '@testing-library/svelte'
import { describe, expect, it } from 'vitest'
import QuitNotice from './QuitNotice.svelte'

describe('QuitNotice', () => {
  it('says the current item is being finished after "finish" was chosen', () => {
    render(QuitNotice, { mode: 'finish' })
    expect(screen.getByRole('status')).toHaveTextContent('Finishing the current item…')
  })

  it('says the work is being stopped after "cancel" was chosen', () => {
    render(QuitNotice, { mode: 'cancel' })
    expect(screen.getByRole('status')).toHaveTextContent('Stopping')
  })
})
