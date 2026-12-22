import { useCallback, useEffect, useReducer, useRef } from 'react'
import { streamAsk } from '../api/ask'
import { ApiError } from '../api/client'
import { askReducer, initialAskState } from '../ask/reducer'
import { toErrorView } from '../errors/describeError'
import { useCountdown } from './useCountdown'

/** Запит до /ask: тримає стан у редʼюсері, а читання потоку і скасування бере на себе. */
export function useAsk() {
  const [state, dispatch] = useReducer(askReducer, initialAskState)
  const controller = useRef<AbortController | null>(null)
  const countdown = useCountdown()
  const startCountdown = countdown.start

  const ask = useCallback(async (question: string, documentId: number | null) => {
    controller.current?.abort() // новий запит скасовує попередній
    const mine = new AbortController()
    controller.current = mine
    dispatch({ type: 'start', question })
    try {
      for await (const event of streamAsk(question, documentId, mine.signal)) {
        if (mine.signal.aborted) return
        dispatch({ type: 'event', event })
      }
      // Потік закрився. Якщо відповіді чи помилки перед цим не було, це обрив
      if (!mine.signal.aborted) dispatch({ type: 'connection_lost' })
    } catch (error) {
      if (mine.signal.aborted) return
      if (error instanceof ApiError && error.status !== 0) {
        const view = toErrorView(error)
        dispatch({ type: 'http_error', message: view.message, retryAfter: view.retryAfter })
        if (view.retryAfter !== null) startCountdown(view.retryAfter)
      } else {
        dispatch({ type: 'connection_lost' })
      }
    }
  }, [startCountdown])

  const cancel = useCallback(() => {
    controller.current?.abort()
    controller.current = null
    dispatch({ type: 'reset' })
  }, [])

  // Закрили сторінку: не тримати з'єднання
  useEffect(() => () => controller.current?.abort(), [])

  /** Секунди до дозволеного повтору після 429 (0, коли чекати нічого). */
  return { state, ask, cancel, waitRemaining: countdown.remaining }
}
