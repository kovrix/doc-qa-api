import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { codeStore } from './accessCode'
import { ApiError, request, setUnauthorizedHandler } from './client'

/** Підміняє fetch відповіддю з потрібним статусом, тілом і заголовками. */
function mockFetch(status: number, body?: unknown, headers: Record<string, string> = {}) {
  const payload = body === undefined ? null : typeof body === 'string' ? body : JSON.stringify(body)
  const fetchMock = vi.fn().mockResolvedValue(new Response(payload, { status, headers }))
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

function sentHeaders(fetchMock: ReturnType<typeof vi.fn>): Headers {
  return (fetchMock.mock.calls[0] as [string, RequestInit])[1].headers as Headers
}

async function catchError(promise: Promise<unknown>): Promise<ApiError> {
  try {
    await promise
  } catch (error) {
    if (error instanceof ApiError) return error
    throw error
  }
  throw new Error('очікувалась ApiError, а запит вдався')
}

beforeEach(() => {
  codeStore.clear()
  setUnauthorizedHandler(null)
})

afterEach(() => {
  setUnauthorizedHandler(null)
})

describe('request: код доступу', () => {
  it('додає Authorization: Bearer, якщо код є', async () => {
    codeStore.set('abc123')
    const fetchMock = mockFetch(200, [])

    await request('/documents')

    expect(sentHeaders(fetchMock).get('Authorization')).toBe('Bearer abc123')
  })

  it('без коду заголовка нема', async () => {
    const fetchMock = mockFetch(200, [])
    await request('/documents')
    expect(sentHeaders(fetchMock).has('Authorization')).toBe(false)
  })

  it('401 повідомляє, що запит ішов із кодом', async () => {
    codeStore.set('wrong')
    mockFetch(401, { detail: 'Invalid or missing access code.' })
    const handler = vi.fn()
    setUnauthorizedHandler(handler)

    const error = await catchError(request('/documents'))

    expect(error.status).toBe(401)
    expect(handler).toHaveBeenCalledExactlyOnceWith(true)
  })

  it('401 без коду теж повідомляє, але позначає, що коду не було', async () => {
    mockFetch(401, { detail: 'Invalid or missing access code.' })
    const handler = vi.fn()
    setUnauthorizedHandler(handler)

    await catchError(request('/documents'))

    expect(handler).toHaveBeenCalledExactlyOnceWith(false)
  })

  it('інші помилки обробник 401 не кличуть', async () => {
    mockFetch(500)
    const handler = vi.fn()
    setUnauthorizedHandler(handler)
    await catchError(request('/documents'))
    expect(handler).not.toHaveBeenCalled()
  })
})

describe('request: 429', () => {
  it('читає Retry-After у секундах і код причини з тіла', async () => {
    mockFetch(
      429,
      { detail: 'Too many questions from your address.', code: 'rate_limited' },
      { 'Retry-After': '42' },
    )
    const error = await catchError(request('/ask', { method: 'POST', body: {} }))
    expect(error).toMatchObject({
      status: 429,
      retryAfter: 42,
      code: 'rate_limited',
      detail: 'Too many questions from your address.',
    })
  })

  it('денна стеля має свій код', async () => {
    mockFetch(429, { detail: 'x', code: 'daily_limit' }, { 'Retry-After': '50400' })
    expect(await catchError(request('/ask'))).toMatchObject({ code: 'daily_limit', retryAfter: 50400 })
  })

  it.each([['0'], ['-5'], ['abc'], ['']])('некоректний Retry-After «%s» дає null', async (value) => {
    mockFetch(429, { detail: 'x' }, { 'Retry-After': value })
    expect((await catchError(request('/ask'))).retryAfter).toBeNull()
  })

  it('дробове значення округлюється вгору', async () => {
    mockFetch(429, { detail: 'x' }, { 'Retry-After': '1.2' })
    expect((await catchError(request('/ask'))).retryAfter).toBe(2)
  })

  it('без заголовка retryAfter null', async () => {
    mockFetch(429, { detail: 'x' })
    expect((await catchError(request('/ask'))).retryAfter).toBeNull()
  })
})

describe('request: решта', () => {
  it('мережа недоступна це ApiError зі status 0', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('Failed to fetch')))
    expect(await catchError(request('/documents'))).toMatchObject({ status: 0 })
  })

  it('тіло не JSON (502 від проксі) лишає лише статус', async () => {
    mockFetch(502, '<html>Bad Gateway</html>')
    expect(await catchError(request('/documents'))).toMatchObject({ status: 502, detail: null })
  })

  it('422 віддає список помилок полів', async () => {
    const detail = [{ type: 'missing', loc: ['body', 'title'], msg: 'Field required' }]
    mockFetch(422, { detail })
    expect((await catchError(request('/documents', { method: 'POST', body: {} }))).detail).toEqual(detail)
  })

  it('204 повертає undefined', async () => {
    mockFetch(204)
    expect(await request('/documents/1', { method: 'DELETE' })).toBeUndefined()
  })

  it('надсилає JSON з Content-Type', async () => {
    const fetchMock = mockFetch(201, { id: 1 })
    await request('/documents', { method: 'POST', body: { title: 'T' } })
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit]
    expect(url).toBe('/api/documents')
    expect(init.body).toBe('{"title":"T"}')
    expect(sentHeaders(fetchMock).get('Content-Type')).toBe('application/json')
  })
})
