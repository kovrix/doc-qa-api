import type { AnswerData, AskEvent } from '../api/types'
import type { ProgressItem } from './progress'

interface Run {
  question: string
  /** Усе, що модель встигла зробити: кроки, пошуки, відхилені чернетки. */
  progress: ProgressItem[]
}

/**
 * Усі стани екрана питання. Кожен із вимог має свою фазу:
 * - running: триває, показуємо хід роботи;
 * - finished: прийшла відповідь (`answer.status`: answered, not_found, unverified, step_limit);
 * - failed: сервер повідомив про збій моделі посеред потоку (подія error);
 * - disconnected: потік урвався, не доживши до відповіді (progress порожній, якщо не з'єднались);
 * - rejected: запит відхилено до початку потоку (404, 422, 429, 5xx).
 */
export type AskState =
  | { phase: 'idle' }
  | ({ phase: 'running' } & Run)
  | ({ phase: 'finished'; answer: AnswerData } & Run)
  | ({ phase: 'failed'; code: string; message: string } & Run)
  | ({ phase: 'disconnected' } & Run)
  | { phase: 'rejected'; question: string; error: unknown; retryAfter: number | null }

export type AskAction =
  | { type: 'start'; question: string }
  | { type: 'event'; event: AskEvent }
  /** Потік закрився без відповіді, або не вдалося з'єднатись. */
  | { type: 'connection_lost' }
  /**
   * Сервер відповів помилкою до початку потоку. retryAfter: скільки чекати (429). Помилку
   * зберігаємо сирою: текст підбирається при показі, тож зміна мови його не залишає старим.
   */
  | { type: 'http_error'; error: unknown; retryAfter: number | null }
  | { type: 'reset' }

export const initialAskState: AskState = { phase: 'idle' }

function toProgress(event: AskEvent): ProgressItem | null {
  switch (event.type) {
    case 'step':
      return { kind: 'step', step: event.step, maxSteps: event.maxSteps }
    case 'search':
      return { kind: 'search', query: event.query, hits: event.hits }
    case 'rejected':
      return { kind: 'rejected', problems: event.problems }
    default:
      return null
  }
}

export function askReducer(state: AskState, action: AskAction): AskState {
  switch (action.type) {
    case 'start':
      return { phase: 'running', question: action.question, progress: [] }
    case 'reset':
      return initialAskState
    case 'http_error':
      return state.phase === 'running'
        ? {
            phase: 'rejected',
            question: state.question,
            error: action.error,
            retryAfter: action.retryAfter,
          }
        : state
  }

  // Далі лише для запиту, що ще триває: запізнілі події після відповіді, скасування чи
  // нового запиту нічого не міняють
  if (state.phase !== 'running') return state

  if (action.type === 'connection_lost') {
    return { phase: 'disconnected', question: state.question, progress: state.progress }
  }

  const { event } = action
  switch (event.type) {
    case 'answer':
      return { phase: 'finished', answer: event.answer, question: state.question, progress: state.progress }
    case 'error':
      return {
        phase: 'failed',
        code: event.code,
        message: event.message,
        question: state.question,
        progress: state.progress,
      }
    case 'done':
      // done без answer і без error: потік закінчився, не давши результату
      return { phase: 'disconnected', question: state.question, progress: state.progress }
    default: {
      const item = toProgress(event)
      return item === null ? state : { ...state, progress: [...state.progress, item] }
    }
  }
}
