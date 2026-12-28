import { describe, expect, it } from 'vitest'
import { ApiError } from '../api/client'
import type { AnswerData, AskEvent } from '../api/types'
import { askReducer, initialAskState, type AskAction, type AskState } from './reducer'

const ANSWER: AnswerData = {
  status: 'answered',
  found: true,
  answer: 'Приблизно 2200 км.',
  citations: [],
  steps: 2,
  searches: 1,
}

const STEP: AskEvent = { type: 'step', step: 1, maxSteps: 4 }
const SEARCH: AskEvent = { type: 'search', step: 1, query: 'довжина', documentId: null, hits: 3 }

function run(...actions: AskAction[]): AskState {
  return actions.reduce(askReducer, initialAskState)
}

// Помилки зберігаються сирими: текст підбирається при показі, тож зміна мови його не залишає старим
const tooMany = new ApiError(429, null, 42, 'rate_limited')
const gone = new ApiError(404)

const start: AskAction = { type: 'start', question: 'Яка довжина?' }
const event = (e: AskEvent): AskAction => ({ type: 'event', event: e })

describe('askReducer: звичайний хід', () => {
  it('start переводить у running із порожнім ходом', () => {
    expect(run(start)).toEqual({ phase: 'running', question: 'Яка довжина?', progress: [] })
  })

  it('кроки, пошуки й відхилені чернетки лягають у хід по порядку', () => {
    const state = run(
      start,
      event(STEP),
      event(SEARCH),
      event({ type: 'rejected', step: 2, problems: ['p'] }),
    )
    expect(state).toMatchObject({
      phase: 'running',
      progress: [
        { kind: 'step', step: 1, maxSteps: 4 },
        { kind: 'search', query: 'довжина', hits: 3 },
        { kind: 'rejected', problems: ['p'] },
      ],
    })
  })

  it('answer завершує запит і зберігає хід', () => {
    const state = run(start, event(STEP), event({ type: 'answer', answer: ANSWER }))
    expect(state).toMatchObject({ phase: 'finished', answer: ANSWER, progress: [{ kind: 'step' }] })
  })

  it('done після answer нічого не міняє', () => {
    const finished = run(start, event({ type: 'answer', answer: ANSWER }))
    expect(askReducer(finished, event({ type: 'done' }))).toBe(finished)
  })

  it('закриття потоку після відповіді нічого не міняє', () => {
    const finished = run(start, event({ type: 'answer', answer: ANSWER }), event({ type: 'done' }))
    expect(askReducer(finished, { type: 'connection_lost' })).toBe(finished)
  })
})

describe('askReducer: стани з вимог', () => {
  it.each(['not_found', 'unverified', 'step_limit'] as const)('відповідь зі статусом %s', (status) => {
    const answer: AnswerData = { ...ANSWER, status, found: false, answer: '' }
    expect(run(start, event({ type: 'answer', answer }))).toMatchObject({
      phase: 'finished',
      answer: { status },
    })
  })

  it('подія error дає failed із кодом і не губить хід', () => {
    const state = run(start, event(STEP), event({ type: 'error', code: 'llm_rate_limited', message: 'm' }))
    expect(state).toMatchObject({
      phase: 'failed',
      code: 'llm_rate_limited',
      message: 'm',
      progress: [{ kind: 'step' }],
    })
  })

  it('обрив потоку посеред роботи дає disconnected і зберігає хід', () => {
    const state = run(start, event(STEP), event(SEARCH), { type: 'connection_lost' })
    expect(state).toMatchObject({ phase: 'disconnected', question: 'Яка довжина?' })
    expect(state.phase === 'disconnected' && state.progress).toHaveLength(2)
  })

  it('не з\'єдналися зовсім: disconnected із порожнім ходом', () => {
    expect(run(start, { type: 'connection_lost' })).toMatchObject({
      phase: 'disconnected',
      progress: [],
    })
  })

  it('done без відповіді теж вважається обривом', () => {
    expect(run(start, event(STEP), event({ type: 'done' })).phase).toBe('disconnected')
  })

  it('429 до початку потоку несе, скільки чекати', () => {
    const state = run(start, { type: 'http_error', error: tooMany, retryAfter: 42 })
    expect(state).toEqual({
      phase: 'rejected',
      question: 'Яка довжина?',
      error: tooMany,
      retryAfter: 42,
    })
  })

  it('помилка до початку потоку дає rejected із текстом', () => {
    expect(run(start, { type: 'http_error', error: gone, retryAfter: null }),
    ).toEqual({
      phase: 'rejected',
      question: 'Яка довжина?',
      error: gone,
      retryAfter: null,
    })
  })
})

describe('askReducer: запізнілі дії', () => {
  it('події після скидання ігноруються', () => {
    expect(run(start, { type: 'reset' }, event(STEP), { type: 'connection_lost' })).toEqual(
      initialAskState,
    )
  })

  it('подія зі старого запиту не псує відповідь, що вже прийшла', () => {
    const finished = run(start, event({ type: 'answer', answer: ANSWER }))
    expect(askReducer(finished, event(STEP))).toBe(finished)
    expect(askReducer(finished, event({ type: 'error', code: 'x', message: 'y' }))).toBe(finished)
  })

  it('http_error не зачіпає стан, що вже не running', () => {
    const finished = run(start, event({ type: 'answer', answer: ANSWER }))
    expect(askReducer(finished, { type: 'http_error', error: gone, retryAfter: null })).toBe(finished)
  })

  it('новий start після відповіді починає з чистого ходу', () => {
    const state = run(start, event(STEP), event({ type: 'answer', answer: ANSWER }), {
      type: 'start',
      question: 'Інше?',
    })
    expect(state).toEqual({ phase: 'running', question: 'Інше?', progress: [] })
  })
})
