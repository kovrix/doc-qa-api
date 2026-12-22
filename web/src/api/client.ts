import type { FieldError } from './types'

/** За замовчуванням /api: у dev цей префікс пересилає на бекенд проксі Vite (CORS не потрібен). */
export const API_URL: string = import.meta.env.VITE_API_URL ?? '/api'

export type ErrorDetail = string | FieldError[] | null

/** Помилка API. status 0 означає, що відповіді не було зовсім (мережа, сервер вимкнений). */
export class ApiError extends Error {
  readonly status: number
  readonly detail: ErrorDetail

  constructor(status: number, detail: ErrorDetail = null) {
    super(typeof detail === 'string' ? detail : `HTTP ${status}`)
    this.name = 'ApiError'
    this.status = status
    this.detail = detail
  }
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

export async function toApiError(response: Response): Promise<ApiError> {
  let detail: ErrorDetail = null
  try {
    detail = extractDetail(await response.json())
  } catch {
    // Тіло не JSON (наприклад, 502 від проксі): лишається лише статус
  }
  return new ApiError(response.status, detail)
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
  throw await toApiError(response)
}
