import type { Citation } from '../api/types'
import type { AskState } from '../ask/reducer'
import { pluralUk } from '../ask/progress'
import { describeStreamError } from '../errors/describeError'
import { Progress } from './Progress'
import { WaitNotice } from './WaitNotice'

interface Props {
  state: AskState
  onOpenCitation: (citation: Citation) => void
  onRetry: () => void
  /** Секунди до дозволеного повтору після 429; 0, коли чекати нічого. */
  waitRemaining: number
}

function Retry({ onRetry, disabled = false }: { onRetry: () => void; disabled?: boolean }) {
  return (
    <button type="button" className="secondary" onClick={onRetry} disabled={disabled}>
      Спробувати ще раз
    </button>
  )
}

function Notice({
  tone,
  children,
}: {
  tone: 'warn' | 'error' | 'neutral'
  children: React.ReactNode
}) {
  return (
    <div className={`notice notice-${tone}`} role={tone === 'neutral' ? undefined : 'alert'}>
      {children}
    </div>
  )
}

export function AnswerView({ state, onOpenCitation, onRetry, waitRemaining }: Props) {
  switch (state.phase) {
    case 'idle':
      return null

    case 'running':
      return (
        <section className="result" aria-label="Відповідь">
          <p className="question">{state.question}</p>
          <Progress progress={state.progress} />
        </section>
      )

    case 'rejected':
      return (
        <section className="result" aria-label="Відповідь">
          <p className="question">{state.question}</p>
          {state.retryAfter !== null ? (
            <>
              <WaitNotice message={state.message} remaining={waitRemaining} />
              <Retry onRetry={onRetry} disabled={waitRemaining > 0} />
            </>
          ) : (
            <Notice tone="error">
              <p>{state.message}</p>
            </Notice>
          )}
        </section>
      )

    case 'disconnected':
      return (
        <section className="result" aria-label="Відповідь">
          <p className="question">{state.question}</p>
          <Notice tone="error">
            <p>
              {state.progress.length === 0
                ? "Не вдалося з'єднатися з сервером."
                : "З'єднання розірвалось, поки модель ще працювала. Відповіді нема."}
            </p>
            <Retry onRetry={onRetry} />
          </Notice>
        </section>
      )

    case 'failed':
      return (
        <section className="result" aria-label="Відповідь">
          <p className="question">{state.question}</p>
          <Notice tone="error">
            <p>{describeStreamError(state.code, state.message)}</p>
            <Retry onRetry={onRetry} />
          </Notice>
        </section>
      )

    case 'finished': {
      const { answer } = state
      return (
        <section className="result" aria-label="Відповідь">
          <p className="question">{state.question}</p>

          {answer.status === 'answered' && (
            <>
              <p className="answer">{answer.answer}</p>
              <h3>
                {answer.citations.length}{' '}
                {pluralUk(answer.citations.length, 'цитата', 'цитати', 'цитат')}
              </h3>
              <ul className="citations">
                {answer.citations.map((c, i) => (
                  <li key={`${c.chunk_id}-${c.start}-${i}`}>
                    <button type="button" className="citation" onClick={() => onOpenCitation(c)}>
                      <span className="citation-quote">«{c.quote}»</span>
                      <span className="muted small">{c.document_title}, відкрити в тексті</span>
                    </button>
                  </li>
                ))}
              </ul>
            </>
          )}

          {answer.status === 'not_found' && (
            <Notice tone="neutral">
              {/* Без пошуку (привітання, порожня база) відповідь не про те, чого «немає в документах» */}
              {answer.searches > 0 && <p className="notice-title">У документах цього немає</p>}
              {answer.answer !== '' && <p>{answer.answer}</p>}
            </Notice>
          )}

          {answer.status === 'unverified' && (
            <Notice tone="warn">
              <p className="notice-title">Відповідь не підтверджено цитатами</p>
              <p>Модель навела цитати, яких немає в тексті, тож відповідь не показано.</p>
              <Retry onRetry={onRetry} />
            </Notice>
          )}

          {answer.status === 'step_limit' && (
            <Notice tone="warn">
              <p className="notice-title">Модель не встигла відповісти</p>
              <p>
                Вона використала всі {answer.steps}{' '}
                {pluralUk(answer.steps, 'крок', 'кроки', 'кроків')} і не дійшла до відповіді.
                Спробуйте сформулювати питання конкретніше.
              </p>
              <Retry onRetry={onRetry} />
            </Notice>
          )}
        </section>
      )
    }
  }
}
