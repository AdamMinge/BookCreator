// One WebSocket for the whole UI, opened when the first listener subscribes.

export interface AppEvent {
  type: string
  book_id: string | null
  [key: string]: unknown
}
export type EventHandler = (event: AppEvent) => void

interface Listener {
  bookId: string | null
  handler: EventHandler
}

const RECONNECT_MS = [500, 1000, 2000, 5000]

const listeners = new Set<Listener>()
const reconnectListeners = new Set<() => void>()
let socket: WebSocket | null = null
let retry = 0
let dropped = false // the connection was lost while somebody listened: events may be missing
let reconnectTimer: ReturnType<typeof setTimeout> | undefined

function wants(listener: Listener, event: AppEvent): boolean {
  // the same rule as the server's hub: everything for null, global events for everybody
  return listener.bookId === null || event.book_id == null || event.book_id === listener.bookId
}

function connect(): void {
  const scheme = window.location.protocol === 'https:' ? 'wss' : 'ws'
  const ws = new WebSocket(`${scheme}://${window.location.host}/api/events`)
  socket = ws
  ws.onopen = () => {
    retry = 0
    if (!dropped) return
    dropped = false
    for (const callback of [...reconnectListeners]) callback()
  }
  ws.onmessage = (message) => {
    let event: AppEvent
    try {
      event = JSON.parse(String(message.data))
    } catch {
      return
    }
    for (const listener of [...listeners]) if (wants(listener, event)) listener.handler(event)
  }
  ws.onclose = () => {
    if (socket === ws) socket = null
    if (listeners.size === 0) return
    dropped = true
    const wait = RECONNECT_MS[Math.min(retry, RECONNECT_MS.length - 1)]
    retry += 1
    reconnectTimer = setTimeout(() => {
      if (listeners.size > 0 && socket === null) connect()
    }, wait)
  }
}

/** Listen to the events of one book (and the global ones), or to all of them with `null`. */
export function subscribe(bookId: string | null, handler: EventHandler): () => void {
  const listener: Listener = { bookId, handler }
  listeners.add(listener)
  if (socket === null && reconnectTimer === undefined) connect()
  return () => {
    listeners.delete(listener)
    if (listeners.size === 0) {
      clearTimeout(reconnectTimer)
      reconnectTimer = undefined
      const ws = socket
      socket = null
      ws?.close()
    }
  }
}

/** Run `callback` each time the socket comes back after a drop (to refetch what was missed). */
export function onReconnect(callback: () => void): () => void {
  reconnectListeners.add(callback)
  return () => {
    reconnectListeners.delete(callback)
  }
}
