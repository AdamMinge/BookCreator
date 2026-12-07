import { describe, expect, it } from 'vitest'
import { ApiError } from './api'
import { message } from './errors'

describe('message', () => {
  it('is the text of an error', () => {
    expect(message(new Error('Cannot reach the service.'))).toBe('Cannot reach the service.')
    expect(message(new ApiError(409, 'The pictures were made from older inputs.'))).toBe('The pictures were made from older inputs.')
  })

  it('says something plain for anything else', () => {
    expect(message('boom')).toBe('That did not work.')
    expect(message(undefined, 'Could not load the story.')).toBe('Could not load the story.')
  })
})
