import { ApiError } from '../api/client'
import type { FieldError } from '../api/types'
import type { Messages } from '../i18n/messages'

function fieldLabel(error: FieldError, m: Messages): string | null {
  const last = error.loc[error.loc.length - 1]
  return typeof last === 'string' ? (m.fieldLabels[last] ?? null) : null
}

function fieldMessage(error: FieldError, m: Messages): string {
  const label = fieldLabel(error, m)
  const subject = label === null ? m.fieldUnknown : m.fieldNamed(label)
  const { min_length: min, max_length: max } = error.ctx ?? {}
  switch (error.type) {
    case 'missing':
      return m.required(subject)
    case 'too_short':
    case 'string_too_short':
      return min === 1 ? m.notEmpty(subject) : m.tooShort(subject)
    case 'too_long':
    case 'string_too_long':
      return m.tooLong(subject, typeof max === 'number' ? max : null)
    case 'value_error':
      // Порожній текст із самих пробілів: сервер відповідає value_error
      return m.notEmpty(subject)
    default:
      return m.invalid(subject)
  }
}

/** Що показати людині: повідомлення і, для 429, скільки секунд чекати. */
export interface ErrorView {
  message: string
  /** Секунди до повтору. Не null лише для 429. */
  retryAfter: number | null
}

/** Скільки чекати, якщо сервер не сказав сам. */
const DEFAULT_RETRY_AFTER = 60

/**
 * Скільки секунд чекати до повтору: не null лише для 429. Окремо від тексту, бо від мови не
 * залежить, а помилки в стані зберігаються «сирими» й перекладаються при показі.
 */
export function retryAfterOf(error: unknown): number | null {
  return error instanceof ApiError && error.status === 429
    ? (error.retryAfter ?? DEFAULT_RETRY_AFTER)
    : null
}

/** Помилка звичайного запиту (завантаження, видалення, питання до початку потоку) людською мовою. */
export function describeError(error: unknown, m: Messages): string {
  return toErrorView(error, m).message
}

export function toErrorView(error: unknown, m: Messages): ErrorView {
  const retryAfter = retryAfterOf(error)
  if (retryAfter !== null && error instanceof ApiError) {
    return {
      message: error.code === 'daily_limit' ? m.dailyLimit : m.tooManyRequests,
      retryAfter,
    }
  }
  return { message: messageFor(error, m), retryAfter: null }
}

function messageFor(error: unknown, m: Messages): string {
  if (!(error instanceof ApiError)) return m.generic

  switch (error.status) {
    case 0:
      return m.noConnection
    case 401:
      return m.unauthorized
    case 404:
      return m.documentGone
    case 413:
      return m.tooLarge
    case 422: {
      const first = Array.isArray(error.detail) ? error.detail[0] : undefined
      return first === undefined ? m.checkInput : fieldMessage(first, m)
    }
    case 502:
      return m.embeddingDown
    case 503:
      return m.embeddingBusy
    default:
      return error.status >= 500 ? m.serverError : m.genericWithCode(error.status)
  }
}

/**
 * Помилка, що прийшла подією `error` посеред потоку. Код стабільний, а текст сервера англійською
 * й загальний, тож показуємо власний, а текст сервера лише як запасний.
 */
export function describeStreamError(code: string, serverMessage: string, m: Messages): string {
  const known = m.streamErrors[code]
  if (known !== undefined) return known
  return serverMessage === '' ? m.generic : serverMessage
}
