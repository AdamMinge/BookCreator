import { get } from 'svelte/store'
import { describe, expect, it } from 'vitest'
import { closeRequest, installCloseHook } from './closePrompt'

describe('window.bookcreatorBeforeClose', () => {
  it('asks the user and resolves with the choice', async () => {
    installCloseHook(window)
    const answer = window.bookcreatorBeforeClose!()
    expect(get(closeRequest)).not.toBeNull()
    get(closeRequest)!.choose('finish')
    await expect(answer).resolves.toBe('finish')
    expect(get(closeRequest)).toBeNull()
  })

  it('answers stay to an earlier question when asked again', async () => {
    installCloseHook(window)
    const first = window.bookcreatorBeforeClose!()
    const second = window.bookcreatorBeforeClose!()
    await expect(first).resolves.toBe('stay')
    get(closeRequest)!.choose('cancel')
    await expect(second).resolves.toBe('cancel')
  })
})
