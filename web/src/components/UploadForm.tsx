import { useState, type ChangeEvent, type SubmitEvent } from 'react'
import { createDocument } from '../api/endpoints'
import type { DocumentSummary } from '../api/types'
import { toErrorView, type ErrorView } from '../errors/describeError'
import { useCountdown } from '../hooks/useCountdown'
import { WaitNotice } from './WaitNotice'

interface Props {
  onCreated: (document: DocumentSummary) => void
}

/** Назва з імені файлу: «Дніпро.txt» → «Дніпро». */
function titleFromFile(name: string): string {
  return name.replace(/\.[^.]+$/, '')
}

export function UploadForm({ onCreated }: Props) {
  const [title, setTitle] = useState('')
  const [text, setText] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<ErrorView | null>(null)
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
    setError(null)
    setBusy(true)
    try {
      onCreated(await createDocument(title, text))
      setTitle('')
      setText('')
    } catch (failure) {
      const view = toErrorView(failure)
      setError(view)
      if (view.retryAfter !== null) countdown.start(view.retryAfter) // 429: скільки чекати
    } finally {
      setBusy(false)
    }
  }

  return (
    <form className="upload" onSubmit={onSubmit}>
      <h2>Додати документ</h2>
      <div className="field">
        <label htmlFor="doc-title">Назва</label>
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
        <label htmlFor="doc-text">Текст</label>
        <textarea
          id="doc-text"
          value={text}
          onChange={(e) => setText(e.target.value)}
          rows={5}
          disabled={busy}
          required
        />
        <label className="file-pick">
          Або виберіть файл .txt чи .md
          <input type="file" accept=".txt,.md,text/plain,text/markdown" onChange={onFile} disabled={busy} />
        </label>
      </div>
      {error !== null &&
        (error.retryAfter !== null ? (
          <WaitNotice message={error.message} remaining={countdown.remaining} />
        ) : (
          <p className="banner" role="alert">
            {error.message}
          </p>
        ))}
      <button
        type="submit"
        disabled={busy || countdown.remaining > 0 || title.trim() === '' || text.trim() === ''}
      >
        {busy ? 'Обробляю текст…' : 'Додати документ'}
      </button>
      {busy && <p className="muted small">Ділю на фрагменти й рахую вектори: це кілька секунд.</p>}
    </form>
  )
}
