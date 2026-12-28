import type { Citation } from '../api/types'
import type { AskState } from '../ask/reducer'
import { describeStreamError, toErrorView } from '../errors/describeError'
import { useMessages } from '../i18n/lang'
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
  const m = useMessages()
  return (
    <button type="button" className="secondary" onClick={onRetry} disabled={disabled}>
      {m.retry}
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
  const m = useMessages()
  switch (state.phase) {
    case 'idle':
      return null

    case 'running':
      return (
        <section className="result" aria-label={m.answerLabel}>
          <p className="question">{state.question}</p>
          <Progress progress={state.progress} />
        </section>
      )

    case 'rejected':
      return (
        <section className="result" aria-label={m.answerLabel}>
          <p className="question">{state.question}</p>
          {state.retryAfter !== null ? (
            <>
              <WaitNotice message={toErrorView(state.error, m).message} remaining={waitRemaining} />
              <Retry onRetry={onRetry} disabled={waitRemaining > 0} />
            </>
          ) : (
            <Notice tone="error">
              <p>{toErrorView(state.error, m).message}</p>
            </Notice>
          )}
        </section>
      )

    case 'disconnected':
      return (
        <section className="result" aria-label={m.answerLabel}>
          <p className="question">{state.question}</p>
          <Notice tone="error">
            <p>
              {state.progress.length === 0 ? m.couldNotConnect : m.connectionLost}
            </p>
            <Retry onRetry={onRetry} />
          </Notice>
        </section>
      )

    case 'failed':
      return (
        <section className="result" aria-label={m.answerLabel}>
          <p className="question">{state.question}</p>
          <Notice tone="error">
            <p>{describeStreamError(state.code, state.message, m)}</p>
            <Retry onRetry={onRetry} />
          </Notice>
        </section>
      )

    case 'finished': {
      const { answer } = state
      return (
        <section className="result" aria-label={m.answerLabel}>
          <p className="question">{state.question}</p>

          {answer.status === 'answered' && (
            <>
              <p className="answer">{answer.answer}</p>
              <h3>{m.citations(answer.citations.length)}</h3>
              <ul className="citations">
                {answer.citations.map((c, i) => (
                  <li key={`${c.chunk_id}-${c.start}-${i}`}>
                    <button type="button" className="citation" onClick={() => onOpenCitation(c)}>
                      <span className="citation-quote">{m.quoted(c.quote)}</span>
                      <span className="muted small">{m.openInText(c.document_title)}</span>
                    </button>
                  </li>
                ))}
              </ul>
            </>
          )}

          {answer.status === 'not_found' && (
            <Notice tone="neutral">
              {/* Без пошуку (привітання, порожня база) відповідь не про те, чого «немає в документах» */}
              {answer.searches > 0 && <p className="notice-title">{m.notFoundTitle}</p>}
              {answer.answer !== '' && <p>{answer.answer}</p>}
            </Notice>
          )}

          {answer.status === 'unverified' && (
            <Notice tone="warn">
              <p className="notice-title">{m.unverifiedTitle}</p>
              <p>{m.unverifiedBody}</p>
              <Retry onRetry={onRetry} />
            </Notice>
          )}

          {answer.status === 'step_limit' && (
            <Notice tone="warn">
              <p className="notice-title">{m.stepLimitTitle}</p>
              <p>{m.stepLimitBody(answer.steps)}</p>
              <Retry onRetry={onRetry} />
            </Notice>
          )}
        </section>
      )
    }
  }
}
