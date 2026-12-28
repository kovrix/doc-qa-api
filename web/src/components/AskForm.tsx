import { useState, type SubmitEvent } from 'react'
import type { DocumentSummary } from '../api/types'
import { useMessages } from '../i18n/lang'

interface Props {
  documents: DocumentSummary[]
  running: boolean
  /** Без документів питати нема в кого: форма вимкнена. */
  disabled: boolean
  /** Чекаємо після 429: надсилати ще рано. */
  locked: boolean
  /** Запитання, яке повертається у поле, коли запит треба повторити. */
  onAsk: (question: string, documentId: number | null) => void
  onCancel: () => void
}

export function AskForm({ documents, running, disabled, locked, onAsk, onCancel }: Props) {
  const m = useMessages()
  const [question, setQuestion] = useState('')
  // '' означає «в усіх документах»
  const [scope, setScope] = useState('')
  // Видалений документ більше не можна вибрати: тоді питаємо в усіх
  const scopeId = documents.some((d) => String(d.id) === scope) ? Number(scope) : null

  function onSubmit(event: SubmitEvent<HTMLFormElement>) {
    event.preventDefault()
    onAsk(question.trim(), scopeId)
  }

  return (
    <form className="ask" onSubmit={onSubmit}>
      <div className="field">
        <label htmlFor="question">{m.question}</label>
        <textarea
          id="question"
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
          onKeyDown={(e) => {
            // Enter відправляє, Shift+Enter переносить рядок
            if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
              e.preventDefault()
              e.currentTarget.form?.requestSubmit()
            }
          }}
          rows={2}
          maxLength={2000}
          disabled={disabled}
          placeholder={disabled ? m.questionPlaceholderDisabled : m.questionPlaceholder}
        />
      </div>
      <div className="ask-row">
        <div className="field ask-scope">
          <label htmlFor="scope">{m.scope}</label>
          <select
            id="scope"
            value={scopeId === null ? '' : String(scopeId)}
            onChange={(e) => setScope(e.target.value)}
            disabled={disabled || running}
          >
            <option value="">{m.allDocuments}</option>
            {documents.map((doc) => (
              <option key={doc.id} value={doc.id}>
                {doc.title}
              </option>
            ))}
          </select>
        </div>
        {running ? (
          <button type="button" className="secondary" onClick={onCancel}>
            {m.stop}
          </button>
        ) : (
          <button type="submit" disabled={disabled || locked || question.trim() === ''}>
            {m.ask}
          </button>
        )}
      </div>
    </form>
  )
}
