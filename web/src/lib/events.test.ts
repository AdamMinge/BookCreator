import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

class FakeSocket {
  static all: FakeSocket[] = []
  onopen: (() => void) | null = null
  onmessage: ((m: { data: string }) => void) | null = null
  onclose: (() => void) | null = null
  closed = false
  constructor(public url: string) {
    FakeSocket.all.push(this)
  }
  close() {
    this.closed = true
    this.onclose?.()
  }
  send(event: object) {
    this.onmessage?.({ data: JSON.stringify(event) })
  }
}

beforeEach(() => {
  FakeSocket.all = []
  vi.stubGlobal('WebSocket', FakeSocket)
})
afterEach(() => {
  vi.unstubAllGlobals()
  vi.useRealTimers()
})

describe('events', () => {
  it('shares one socket, filters by book and closes after the last unsubscribe', async () => {
    const { subscribe } = await import('./events')
    const a = vi.fn()
    const all = vi.fn()
    const offA = subscribe('a', a)
    const offAll = subscribe(null, all)
    expect(FakeSocket.all).toHaveLength(1)
    expect(FakeSocket.all[0].url).toMatch(/^ws:\/\/[^/]+\/api\/events$/) // no token: the cookie carries it

    const socket = FakeSocket.all[0]
    socket.send({ type: 'job', book_id: 'a' })
    socket.send({ type: 'job', book_id: 'b' })
    socket.send({ type: 'note', book_id: null })
    expect(a.mock.calls.map(([e]) => e.book_id)).toEqual(['a', null])
    expect(all).toHaveBeenCalledTimes(3)

    offA()
    expect(socket.closed).toBe(false)
    offAll()
    expect(socket.closed).toBe(true)
  })

  it('reconnects after the connection drops while somebody listens', async () => {
    vi.useFakeTimers()
    const { subscribe } = await import('./events')
    const off = subscribe(null, vi.fn())
    FakeSocket.all[0].onclose?.()
    await vi.advanceTimersByTimeAsync(600)
    expect(FakeSocket.all).toHaveLength(2)
    off()
  })
})
