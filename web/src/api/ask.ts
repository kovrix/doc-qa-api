import { API_URL, ApiError, applyAccessCode, toApiError } from './client'
import { initialSseState, parseSseChunk, type SseMessage } from './sse'
import type { AnswerData, AnswerStatus, AskEvent } from './types'

const STATUSES: readonly string[] = ['answered', 'not_found', 'unverified', 'step_limit']

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function isCitation(value: unknown): boolean {
  return (
    isRecord(value) &&
    typeof value.document_id === 'number' &&
    typeof value.document_title === 'string' &&
    typeof value.chunk_id === 'number' &&
    typeof value.quote === 'string' &&
    typeof value.start === 'number' &&
    typeof value.end === 'number'
  )
}

function toAnswer(data: Record<string, unknown>): AnswerData | null {
  if (
    typeof data.status !== 'string' ||
    !STATUSES.includes(data.status) ||
    typeof data.found !== 'boolean' ||
    typeof data.answer !== 'string' ||
    !Array.isArray(data.citations) ||
    !data.citations.every(isCitation) ||
    typeof data.steps !== 'number' ||
    typeof data.searches !== 'number'
  ) {
    return null
  }
  return {
    status: data.status as AnswerStatus,
    found: data.found,
    answer: data.answer,
    citations: data.citations as AnswerData['citations'],
    steps: data.steps,
    searches: data.searches,
  }
}

/**
 * Подія SSE перетворюється на типізовану подію запиту. Невідома назва (новіший сервер) або дані
 * не тієї форми дають null: її пропускаємо, а не ламаємо весь запит.
 */
export function parseAskEvent(message: SseMessage): AskEvent | null {
  let data: unknown
  try {
    data = JSON.parse(message.data)
  } catch {
    return null
  }
  if (!isRecord(data)) return null

  switch (message.event) {
    case 'step':
      return typeof data.step === 'number' && typeof data.max_steps === 'number'
        ? { type: 'step', step: data.step, maxSteps: data.max_steps }
        : null
    case 'search':
      return typeof data.step === 'number' && typeof data.query === 'string' && Array.isArray(data.hits)
        ? {
            type: 'search',
            step: data.step,
            query: data.query,
            documentId: typeof data.document_id === 'number' ? data.document_id : null,
            hits: data.hits.length,
          }
        : null
    case 'rejected':
      return typeof data.step === 'number' &&
        Array.isArray(data.problems) &&
        data.problems.every((p) => typeof p === 'string')
        ? { type: 'rejected', step: data.step, problems: data.problems as string[] }
        : null
    case 'answer': {
      const answer = toAnswer(data)
      return answer === null ? null : { type: 'answer', answer }
    }
    case 'error':
      return typeof data.code === 'string' && typeof data.message === 'string'
        ? { type: 'error', code: data.code, message: data.message }
        : null
    case 'done':
      return { type: 'done' }
    default:
      return null
  }
}

/**
 * POST /ask: віддає події по мірі надходження. EventSource тут не годиться, бо він уміє лише GET.
 *
 * Помилки до початку потоку (404 на документ, 422 на питання) приходять як звичайна відповідь і
 * кидаються як ApiError. Обрив з'єднання посеред потоку кидається як ApiError зі status 0.
 * Скасування через signal завершує потік без помилки.
 */
export async function* streamAsk(
  question: string,
  documentId: number | null,
  signal: AbortSignal,
): AsyncGenerator<AskEvent> {
  const headers = new Headers({ 'Content-Type': 'application/json', Accept: 'text/event-stream' })
  const hadCode = applyAccessCode(headers)
  let response: Response
  try {
    response = await fetch(`${API_URL}/ask`, {
      method: 'POST',
      headers,
      body: JSON.stringify({ question, document_id: documentId }),
      signal,
    })
  } catch {
    if (signal.aborted) return
    throw new ApiError(0)
  }
  if (!response.ok) throw await toApiError(response, hadCode)
  if (response.body === null) throw new ApiError(0)

  const reader = response.body.getReader()
  // stream: true склеює багатобайтові символи (кирилицю), розрізані між шматками
  const decoder = new TextDecoder()
  let state = initialSseState
  try {
    for (;;) {
      const { done, value } = await reader.read()
      if (done) return
      const result = parseSseChunk(state, decoder.decode(value, { stream: true }))
      state = result.state
      for (const message of result.messages) {
        const event = parseAskEvent(message)
        if (event !== null) yield event
      }
    }
  } catch (error) {
    if (signal.aborted) return
    if (error instanceof ApiError) throw error
    throw new ApiError(0)
  } finally {
    reader.cancel().catch(() => undefined) // звільнити з'єднання, якщо споживач перестав читати
  }
}
