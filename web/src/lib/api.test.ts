import { afterEach, describe, expect, it, vi } from 'vitest'
import { api, ApiError, stripTokenFromUrl } from './api'

function respond(status: number, body: unknown) {
  return vi.spyOn(globalThis, 'fetch').mockResolvedValue(
    new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } }),
  )
}

afterEach(() => vi.restoreAllMocks())

async function failure(call: Promise<unknown>): Promise<ApiError> {
  return (await call.then(
    () => {
      throw new Error('expected the call to fail')
    },
    (e: unknown) => e,
  )) as ApiError
}

describe('api.text', () => {
  it('returns the body as text', async () => {
    const spy = vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response('<p>hi</p>', { status: 200 }))
    await expect(api.text('/books/a/preview?page=3')).resolves.toBe('<p>hi</p>')
    expect(spy.mock.calls[0][0]).toBe('/api/books/a/preview?page=3')
  })

  it('turns a failure into an ApiError with the server message', async () => {
    respond(404, { code: 'not_found', message: 'There is no page 9' })
    const error = await failure(api.text('/books/a/preview?page=9'))
    expect(error).toMatchObject({ status: 404, message: 'There is no page 9', code: 'not_found' })
  })
})

describe('api errors', () => {
  it('keeps where a subject is used when it cannot be removed', async () => {
    respond(409, { code: 'in_use', message: 'Garden is used in picture ill-2.', usages: ['picture ill-2', 'beat b3'] })
    const error = await failure(api.del('/books/a/places/garden'))
    expect(error).toMatchObject({ status: 409, code: 'in_use', usages: ['picture ill-2', 'beat b3'] })
  })
})

describe('api', () => {
  it('sends JSON to /api and returns the parsed answer', async () => {
    const fetchSpy = respond(200, { ok: true })
    await expect(api.put('/settings', { a: 1 })).resolves.toEqual({ ok: true })
    const [url, init] = fetchSpy.mock.calls[0]
    expect(url).toBe('/api/settings')
    expect(init).toMatchObject({ method: 'PUT', credentials: 'same-origin', body: '{"a":1}' })
  })

  it('uploads files as multipart without forcing a content type', async () => {
    const fetchSpy = respond(200, { ok: true })
    const form = new FormData()
    form.append('file', new File(['x'], 'me.png'))
    await api.upload('/books/b/characters/c/photos', form)
    const [url, init] = fetchSpy.mock.calls[0]
    expect(url).toBe('/api/books/b/characters/c/photos')
    expect(init?.body).toBe(form)
    expect(init?.headers).not.toHaveProperty('Content-Type')
  })

  it('maps a 422 to field messages', async () => {
    respond(422, {
      detail: [
        { loc: ['body', 'generation', 'design_versions'], msg: 'Input should be greater than 0' },
        { loc: ['body', 'title'], msg: 'Value error, The title is empty' },
        { loc: ['body'], msg: 'Value error, page_size is not a size of the format' },
      ],
    })
    const error = await failure(api.post('/books', {}))
    expect(error).toBeInstanceOf(ApiError)
    expect(error.status).toBe(422)
    expect(error.fields).toEqual({
      'generation.design_versions': 'Input should be greater than 0',
      title: 'The title is empty',
      '': 'page_size is not a size of the format',
    })
  })

  it('keeps every item of a 422, so several problems on one page are all shown', async () => {
    respond(422, {
      detail: [
        { loc: ['body', 'pages', 'page-2'], msg: 'first', page_id: 'page-2' },
        { loc: ['body', 'pages', 'page-2'], msg: 'second', page_id: 'page-2' },
        { loc: ['body', 'plan'], msg: 'whole plan', page_id: null },
      ],
    })
    const error = await failure(api.post('/books/b/plan/pages/move', {}))
    expect(error.fields).toEqual({ 'pages.page-2': 'first', plan: 'whole plan' })
    expect(error.detail?.map((d) => [d.page_id, d.msg])).toEqual([
      ['page-2', 'first'],
      ['page-2', 'second'],
      [null, 'whole plan'],
    ])
  })

  it('keeps the code and message of other errors', async () => {
    respond(409, { code: 'changed_on_disk', message: 'The book changed on disk' })
    const error = await failure(api.put('/books/x/settings', {}))
    expect(error).toMatchObject({ status: 409, message: 'The book changed on disk', code: 'changed_on_disk' })
  })

  it('explains a service that cannot be reached', async () => {
    vi.spyOn(globalThis, 'fetch').mockRejectedValue(new TypeError('Failed to fetch'))
    const error = await failure(api.get('/library'))
    expect(error).toMatchObject({ status: 0 })
    expect(error.message).toMatch(/Cannot reach/)
  })

  it('sends a body with del when given one', async () => {
    const fetchSpy = respond(200, { ok: true })
    await api.del('/library', { path: '/b' })
    expect(fetchSpy.mock.calls[0][1]).toMatchObject({ method: 'DELETE', body: '{"path":"/b"}' })
  })
})

describe('stripTokenFromUrl', () => {
  it('removes the token from the address bar but keeps the route', () => {
    window.history.replaceState(null, '', '/?token=secret#/settings')
    stripTokenFromUrl()
    expect(window.location.search).toBe('')
    expect(window.location.hash).toBe('#/settings')
    expect(window.location.href).not.toContain('secret')
  })

  it('keeps other query parameters', () => {
    window.history.replaceState(null, '', '/?a=1&token=secret')
    stripTokenFromUrl()
    expect(window.location.search).toBe('?a=1')
  })
})
