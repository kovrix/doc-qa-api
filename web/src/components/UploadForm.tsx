import { useState, type ChangeEvent, type SubmitEvent } from 'react'
import { createDocument } from '../api/endpoints'
import type { DocumentSummary } from '../api/types'
import { retryAfterOf, toErrorView } from '../errors/describeError'
import { useCountdown } from '../hooks/useCountdown'
import { useMessages } from '../i18n/lang'
import { WaitNotice } from './WaitNotice'

interface Props {
  onCreated: (document: DocumentSummary) => void
}

/** Назва з імені файлу: «Дніпро.txt» → «Дніпро». */
function titleFromFile(name: string): string {
  return name.replace(/\.[^.]+$/, '')
}

export function UploadForm({ onCreated }: Props) {
  const m = useMessages()
  const [title, setTitle] = useState('')
  const [text, setText] = useState('')
  const [busy, setBusy] = useState(false)
  // Помилка сира: текст (і мова) підбираються при показі
  const [failure, setFailure] = useState<{ cause: unknown } | null>(null)
  const countdown = useCountdown()

  async function onFile(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0]
    if (file === undefined) return
    setText(await file.text())
    setTitle((current) => (current.trim() === '' ? titleFromFile(file.name) : current))
    event.target.value = '' // той самий файл можна вибрати ще раз
  }

  async function onSubmit(event: SubmitEvent<HTMLFormElement>) {
    event.preventDefault()
    setFailure(null)
    setBusy(true)
    try {
      onCreated(await createDocument(title, text))
      setTitle('')
      setText('')
    } catch (cause) {
      setFailure({ cause })
      const retryAfter = retryAfterOf(cause)
      if (retryAfter !== null) countdown.start(retryAfter) // 429: скільки чекати
    } finally {
      setBusy(false)
    }
  }

  return (
    <form className="upload" onSubmit={onSubmit}>
      <h2>{m.addDocument}</h2>
      <div className="field">
        <label htmlFor="doc-title">{m.titleField}</label>
        <input
          id="doc-title"
          value={title}
          onChange={(e) => setTitle(e.target.value)}
          maxLength={200}
          disabled={busy}
          required
        />
      </div>
      <div className="field">
        <label htmlFor="doc-text">{m.textField}</label>
        <textarea
          id="doc-text"
          value={text}
          onChange={(e) => setText(e.target.value)}
          rows={5}
          disabled={busy}
          required
        />
        <label className="file-pick">
          {m.pickFile}
          <input type="file" accept=".txt,.md,text/plain,text/markdown" onChange={onFile} disabled={busy} />
        </label>
      </div>
      {failure !== null &&
        (() => {
          const view = toErrorView(failure.cause, m)
          return view.retryAfter !== null ? (
            <WaitNotice message={view.message} remaining={countdown.remaining} />
          ) : (
            <p className="banner" role="alert">
              {view.message}
            </p>
          )
        })()}
      <button
        type="submit"
        disabled={busy || countdown.remaining > 0 || title.trim() === '' || text.trim() === ''}
      >
        {busy ? m.processing : m.addDocument}
      </button>
      {busy && <p className="muted small">{m.processingHint}</p>}
    </form>
  )
}
