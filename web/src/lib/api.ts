// The one place the UI talks HTTP. Same origin; the launcher's HttpOnly cookie carries the token.

/** One item of a 422 answer. Plan changes add `page_id`, the page the message is about. */
export interface ApiDetail {
  loc: unknown[]
  msg: string
  page_id?: string | null
}

export interface ApiErrorExtra {
  code?: string
  fields?: Record<string, string>
  detail?: ApiDetail[]
  /** Where a subject that cannot be removed is used ("picture ill-2", "beat b3"). */
  usages?: string[]
}

export class ApiError extends Error {
  readonly status: number
  readonly code?: string
  /** Field messages keyed by dotted path ("generation.design_versions"); "" for the whole form. */
  readonly fields?: Record<string, string>
  /** Every item of a 422, not only the first per field (a plan can have several per page). */
  readonly detail?: ApiDetail[]
  /** Where a subject that cannot be removed is used (409 `in_use`): "picture ill-2", "panel pn1", "beat b3". */
  readonly usages?: string[]

  constructor(status: number, message: string, extra: ApiErrorExtra = {}) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.code = extra.code
    this.fields = extra.fields
    this.detail = extra.detail
    this.usages = extra.usages
  }
}

const CANNOT_REACH =
  'Cannot reach the BookCreator service. Close the app and open it again.'

function plain(message: string): string {
  return message.replace(/^Value error, /, '')
}

function fieldsFrom(detail: unknown): Record<string, string> {
  const fields: Record<string, string> = {}
  if (!Array.isArray(detail)) return fields
  for (const item of detail) {
    const loc: unknown[] = Array.isArray(item?.loc) ? item.loc : []
    const path = (loc[0] === 'body' ? loc.slice(1) : loc).join('.')
    if (!(path in fields)) fields[path] = plain(String(item?.msg ?? 'Not valid'))
  }
  return fields
}

async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  const init: RequestInit = { method, credentials: 'same-origin', headers: {} }
  if (body instanceof FormData) {
    init.body = body // the browser adds the multipart boundary
  } else if (body !== undefined) {
    ;(init.headers as Record<string, string>)['Content-Type'] = 'application/json'
    init.body = JSON.stringify(body)
  }
  let response: Response
  try {
    response = await fetch(`/api${path}`, init)
  } catch {
    throw new ApiError(0, CANNOT_REACH)
  }
  let data: unknown = null
  try {
    data = await response.json()
  } catch {
    // an empty or non-JSON body: handled below by status
  }
  if (response.ok) return data as T
  const payload = (data ?? {}) as { code?: string; message?: string; detail?: unknown; usages?: unknown }
  if (response.status === 422) {
    const fields = fieldsFrom(payload.detail)
    const detail = Array.isArray(payload.detail) ? (payload.detail as ApiDetail[]) : undefined
    throw new ApiError(422, 'Some values are not valid.', { fields, detail })
  }
  throw new ApiError(response.status, payload.message || `The request failed (${response.status}).`, {
    code: payload.code,
    usages: Array.isArray(payload.usages) ? payload.usages.map(String) : undefined,
  })
}

/** A page of text (the preview is an HTML document). A failed request is an `ApiError`. */
async function text(path: string): Promise<string> {
  let response: Response
  try {
    response = await fetch(`/api${path}`, { credentials: 'same-origin' })
  } catch {
    throw new ApiError(0, CANNOT_REACH)
  }
  if (response.ok) return response.text()
  let message = `The request failed (${response.status}).`
  let code: string | undefined
  try {
    const payload = (await response.json()) as { code?: string; message?: string }
    message = payload.message || message
    code = payload.code
  } catch {
    // not JSON: keep the generic message
  }
  throw new ApiError(response.status, message, { code })
}

export const api = {
  text,
  get: <T>(path: string) => request<T>('GET', path),
  put: <T>(path: string, body?: unknown) => request<T>('PUT', path, body),
  post: <T>(path: string, body?: unknown) => request<T>('POST', path, body),
  /** Send files (multipart). */
  upload: <T>(path: string, form: FormData) => request<T>('POST', path, form),
  del: <T = unknown>(path: string, body?: unknown) => request<T>('DELETE', path, body),
}

/** The launcher opens `/?token=...`; once the cookie is set the token has no business in the address. */
export function stripTokenFromUrl(): void {
  const url = new URL(window.location.href)
  if (!url.searchParams.has('token')) return
  url.searchParams.delete('token')
  window.history.replaceState(null, '', url.pathname + url.search + url.hash)
}
