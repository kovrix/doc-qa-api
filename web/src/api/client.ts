import { codeStore } from './accessCode'
import type { FieldError } from './types'

/**
 * Куди слати запити.
 * - dev: `/api`, цей префікс пересилає на бекенд проксі Vite (див. vite.config.ts), CORS не потрібен;
 * - збірка: порожній рядок, тобто той самий origin і кореневі шляхи (/documents, /ask): сторінку
 *   віддає сам FastAPI (DOC_QA_FRONTEND_DIR), тож API з нею на одному домені;
 * - VITE_API_URL перевизначає обидва (фронтенд на окремому хості: тоді потрібен CORS на бекенді).
 */
export const API_URL: string = import.meta.env.VITE_API_URL ?? (import.meta.env.DEV ? '/api' : '')

export type ErrorDetail = string | FieldError[] | null

/** Помилка API. status 0 означає, що відповіді не було зовсім (мережа, сервер вимкнений). */
export class ApiError extends Error {
  readonly status: number
  readonly detail: ErrorDetail
  /** Через скільки секунд повторити (заголовок Retry-After, лише для 429). */
  readonly retryAfter: number | null
  /** Машинний код причини з тіла відповіді (429: rate_limited чи daily_limit). */
  readonly code: string | null

  constructor(
    status: number,
    detail: ErrorDetail = null,
    retryAfter: number | null = null,
    code: string | null = null,
  ) {
    super(typeof detail === 'string' ? detail : `HTTP ${status}`)
    this.name = 'ApiError'
    this.status = status
    this.detail = detail
    this.retryAfter = retryAfter
    this.code = code
  }
}

/** hadCode: чи ішов із запитом код доступу (повідомлення «код не підійшов» інакше, ніж «потрібен код»). */
type UnauthorizedHandler = (hadCode: boolean) => void

let onUnauthorized: UnauthorizedHandler | null = null

/** Хто слухає «сервер вимагає код»: App стирає код і показує екран введення. */
export function setUnauthorizedHandler(handler: UnauthorizedHandler | null): void {
  onUnauthorized = handler
}

/** Додає код доступу до заголовків, якщо він є. Повертає, чи додав. */
export function applyAccessCode(headers: Headers): boolean {
  const code = codeStore.get()
  if (code === null) return false
  headers.set('Authorization', `Bearer ${code}`)
  return true
}

function isFieldError(value: unknown): value is FieldError {
  if (typeof value !== 'object' || value === null) return false
  const item = value as Record<string, unknown>
  return typeof item.type === 'string' && Array.isArray(item.loc) && typeof item.msg === 'string'
}

function extractDetail(body: unknown): ErrorDetail {
  if (typeof body !== 'object' || body === null || !('detail' in body)) return null
  const { detail } = body
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail)) return detail.filter(isFieldError)
  return null
}

function extractCode(body: unknown): string | null {
  if (typeof body !== 'object' || body === null || !('code' in body)) return null
  return typeof body.code === 'string' ? body.code : null
}

function parseRetryAfter(header: string | null): number | null {
  if (header === null) return null
  const seconds = Number(header)
  return Number.isFinite(seconds) && seconds > 0 ? Math.ceil(seconds) : null
}

/**
 * Помилкова відповідь як ApiError. Будь-який 401 означає «потрібен (інший) код доступу», тож
 * тут же повідомляємо про це App: де б не сталась помилка, людина потрапить на екран коду.
 */
export async function toApiError(response: Response, hadCode: boolean): Promise<ApiError> {
  const retryAfter = parseRetryAfter(response.headers.get('Retry-After'))
  let detail: ErrorDetail = null
  let code: string | null = null
  try {
    const body: unknown = await response.json()
    detail = extractDetail(body)
    code = extractCode(body)
  } catch {
    // Тіло не JSON (наприклад, 502 від проксі): лишається лише статус
  }
  if (response.status === 401) onUnauthorized?.(hadCode)
  return new ApiError(response.status, detail, retryAfter, code)
}

export interface RequestOptions {
  method?: string
  body?: unknown
  signal?: AbortSignal
}

export async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const { method = 'GET', body, signal } = options

  const headers = new Headers({ Accept: 'application/json' })
  let payload: BodyInit | undefined
  if (body !== undefined) {
    headers.set('Content-Type', 'application/json')
    payload = JSON.stringify(body)
  }
  const hadCode = applyAccessCode(headers)

  let response: Response
  try {
    response = await fetch(`${API_URL}${path}`, { method, headers, body: payload, signal })
  } catch (error) {
    if (signal?.aborted) throw error // скасування не помилка мережі
    throw new ApiError(0)
  }

  if (response.ok) {
    if (response.status === 204) return undefined as T
    return (await response.json()) as T
  }
  throw await toApiError(response, hadCode)
}
