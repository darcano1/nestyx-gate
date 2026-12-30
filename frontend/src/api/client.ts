import type { paths } from './schema'

/** Every failure of the API, including a gateway that cannot be reached, becomes an ApiError. */
export class ApiError extends Error {
  readonly code: string
  readonly status: number
  readonly fields: readonly { field: string; message: string }[]

  constructor(code: string, message: string, status: number, fields: ApiError['fields'] = []) {
    super(message)
    this.name = 'ApiError'
    this.code = code
    this.status = status
    this.fields = fields
  }
}

type Method = 'get' | 'post' | 'put' | 'patch' | 'delete'
type PathWith<M extends Method> = {
  [P in keyof paths]: paths[P][M] extends { responses: unknown } ? P : never
}[keyof paths]
type Json<R> = R extends { content: { 'application/json': infer T } } ? T : never
type Result<O> = O extends { responses: infer R } ? Json<R[keyof R & (200 | 201)]> : never
type Options<O> = (O extends { parameters: { path: infer P } } ? { path: P } : { path?: undefined }) &
  (O extends { parameters: { query?: infer Q } } ? { query?: Q } : { query?: undefined }) &
  (O extends { requestBody: { content: { 'application/json': infer B } } } ? { body: B } : { body?: undefined })
type Arguments<O> = object extends Options<O> ? [options?: Options<O>] : [options: Options<O>]

let csrfToken = ''
let onSignedOut: () => void = () => undefined
let askForPassword: () => Promise<boolean> = () => Promise.resolve(false)

export function setCsrfToken(token: string) {
  csrfToken = token
}

/** Wires the client to the interface: what to do on 401 and how to ask for the password again. */
export function connectClient(handlers: { signedOut: () => void; askForPassword: () => Promise<boolean> }) {
  onSignedOut = handlers.signedOut
  askForPassword = handlers.askForPassword
}

function errorFrom(status: number, body: unknown): ApiError {
  type Sent = { code?: string; message?: string; details?: { fields?: ApiError['fields'] } }
  const error = (body as { error?: Sent } | null)?.error
  if (error?.code && error.message) return new ApiError(error.code, error.message, status, error.details?.fields)
  return new ApiError('bad_response', `The gateway sent an unexpected answer (HTTP ${status}).`, status)
}

async function send(method: Method, url: string, body: unknown, signal?: AbortSignal): Promise<unknown> {
  const headers: Record<string, string> = { Accept: 'application/json' }
  if (method !== 'get') headers['X-CSRF-Token'] = csrfToken
  if (body !== undefined) headers['Content-Type'] = 'application/json'
  let response: Response
  try {
    response = await fetch(url, {
      method: method.toUpperCase(),
      headers,
      credentials: 'same-origin',
      body: body === undefined ? undefined : JSON.stringify(body),
      signal,
    })
  } catch (cause) {
    if (signal?.aborted) throw cause
    throw new ApiError('unreachable', 'The gateway cannot be reached. Check the connection and try again.', 0)
  }
  const data: unknown = await response.json().catch(() => null)
  if (!response.ok) throw errorFrom(response.status, data)
  return data
}

async function request(
  method: Method,
  template: string,
  options: { path?: object; query?: object; body?: unknown } = {},
  signal?: AbortSignal,
): Promise<unknown> {
  let url = template
  for (const [name, value] of Object.entries(options.path ?? {})) {
    url = url.replace(`{${name}}`, encodeURIComponent(String(value)))
  }
  const query = new URLSearchParams()
  for (const [name, value] of Object.entries(options.query ?? {})) {
    for (const item of Array.isArray(value) ? (value as unknown[]) : [value]) {
      if (item !== undefined && item !== null && item !== '') query.append(name, String(item as string | number))
    }
  }
  if (query.size) url += `?${query}`

  let renewed = false
  for (;;) {
    try {
      return await send(method, url, options.body, signal)
    } catch (error) {
      if (!(error instanceof ApiError)) throw error
      if (error.code === 'not_authenticated') onSignedOut()
      if (error.code === 'confirmation_required') {
        // The gateway wants a recent password entry; ask once, then repeat the same request.
        if (await askForPassword()) continue
        throw new ApiError('confirmation_cancelled', error.message, error.status)
      }
      if (error.code === 'csrf_failed' && !renewed) {
        // Another tab signed in again and replaced the session.
        renewed = true
        const me = (await send('get', '/api/auth/me', undefined)) as { csrf_token: string }
        setCsrfToken(me.csrf_token)
        continue
      }
      throw error
    }
  }
}

/** Saves a file the API produces (CA certificate, audit export). Errors are ApiErrors as usual. */
export async function download(path: '/api/ca.crt' | '/api/audit/export.csv', name: string, query = '') {
  const response = await fetch(query ? `${path}?${query}` : path, { credentials: 'same-origin' })
  if (!response.ok) throw errorFrom(response.status, await response.json().catch(() => null))
  const url = URL.createObjectURL(await response.blob())
  const link = document.createElement('a')
  link.href = url
  link.download = name
  link.click()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}

/** Typed by openapi.json: `api.post('/api/vpns/{vpn_id}/connect', { path: { vpn_id } })`. */
export const api = {
  get: <P extends PathWith<'get'>>(path: P, options?: Options<paths[P]['get']>, signal?: AbortSignal) =>
    request('get', path, options, signal) as Promise<Result<paths[P]['get']>>,
  post: <P extends PathWith<'post'>>(path: P, ...[options]: Arguments<paths[P]['post']>) =>
    request('post', path, options) as Promise<Result<paths[P]['post']>>,
  put: <P extends PathWith<'put'>>(path: P, ...[options]: Arguments<paths[P]['put']>) =>
    request('put', path, options) as Promise<Result<paths[P]['put']>>,
  patch: <P extends PathWith<'patch'>>(path: P, ...[options]: Arguments<paths[P]['patch']>) =>
    request('patch', path, options) as Promise<Result<paths[P]['patch']>>,
  delete: <P extends PathWith<'delete'>>(path: P, ...[options]: Arguments<paths[P]['delete']>) =>
    request('delete', path, options) as Promise<Result<paths[P]['delete']>>,
}
