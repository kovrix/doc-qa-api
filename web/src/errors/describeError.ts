import { ApiError } from '../api/client'
import type { FieldError } from '../api/types'

const GENERIC = 'Щось пішло не так. Спробуйте ще раз.'

/** Назви полів, як їх бачить людина (у запитах вони англійською). */
const FIELD_LABELS: Record<string, string> = {
  title: 'Назва',
  text: 'Текст',
  question: 'Питання',
  document_id: 'Документ',
}

function fieldLabel(error: FieldError): string | null {
  const last = error.loc[error.loc.length - 1]
  return typeof last === 'string' ? (FIELD_LABELS[last] ?? null) : null
}

function fieldMessage(error: FieldError): string {
  const label = fieldLabel(error)
  const subject = label === null ? 'Значення' : `Поле «${label}»`
  const { min_length: min, max_length: max } = error.ctx ?? {}
  switch (error.type) {
    case 'missing':
      return `${subject}: обов'язкове.`
    case 'too_short':
    case 'string_too_short':
      return min === 1 ? `${subject} не може бути порожнім.` : `${subject} занадто коротке.`
    case 'too_long':
    case 'string_too_long':
      return typeof max === 'number' ? `${subject} занадто довге (максимум ${max}).` : `${subject} занадто довге.`
    case 'value_error':
      // Порожній текст із самих пробілів: сервер відповідає value_error
      return `${subject} не може бути порожнім.`
    default:
      return `${subject}: некоректне значення.`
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

/** Помилка звичайного запиту (завантаження, видалення, питання до початку потоку) людською мовою. */
export function describeError(error: unknown): string {
  return toErrorView(error).message
}

export function toErrorView(error: unknown): ErrorView {
  if (error instanceof ApiError && error.status === 429) {
    return {
      message:
        error.code === 'daily_limit'
          ? 'Денний ліміт питань для всього сервісу вичерпано.'
          : 'Забагато запитів з вашої адреси.',
      retryAfter: error.retryAfter ?? DEFAULT_RETRY_AFTER,
    }
  }
  return { message: messageFor(error), retryAfter: null }
}

function messageFor(error: unknown): string {
  if (!(error instanceof ApiError)) return GENERIC

  switch (error.status) {
    case 0:
      return "Немає зв'язку з сервером. Перевірте з'єднання й спробуйте ще раз."
    case 401:
      return 'Код доступу не підійшов або відсутній.'
    case 404:
      return 'Такого документа вже немає. Оновіть список.'
    case 413:
      return 'Текст завеликий. Розбийте його на кілька документів.'
    case 422: {
      const first = Array.isArray(error.detail) ? error.detail[0] : undefined
      return first === undefined ? 'Перевірте введені дані.' : fieldMessage(first)
    }
    case 502:
      return 'Сервіс розпізнавання тексту не відповів. Документ не збережено, спробуйте ще раз.'
    case 503:
      return 'Сервіс розпізнавання тексту перевантажений. Зачекайте хвилину й повторіть.'
    default:
      return error.status >= 500
        ? 'Помилка на сервері. Спробуйте пізніше.'
        : `${GENERIC} (код ${error.status})`
  }
}

/**
 * Помилка, що прийшла подією `error` посеред потоку. Код стабільний, а текст сервера англійською
 * й загальний, тож показуємо власний, а текст сервера лише як запасний.
 */
export function describeStreamError(code: string, serverMessage: string): string {
  switch (code) {
    case 'llm_rate_limited':
      return 'Модель зараз перевантажена. Зачекайте хвилину й спробуйте ще раз.'
    case 'llm_refused':
      return 'Модель відмовилась відповідати на це питання. Спробуйте сформулювати його інакше.'
    case 'llm_truncated':
      return 'Відповідь обірвалась через ліміт довжини. Спробуйте поставити коротше чи вужче питання.'
    case 'llm_invalid_output':
      return 'Модель повернула відповідь у непридатному вигляді. Спробуйте ще раз.'
    case 'llm_unavailable':
      return 'Модель недоступна. Спробуйте пізніше.'
    case 'internal_error':
      return 'На сервері сталася помилка. Спробуйте ще раз.'
    default:
      return serverMessage === '' ? GENERIC : serverMessage
  }
}
