import { useState, type SubmitEvent } from 'react'
import { codeStore } from '../api/accessCode'
import { ApiError } from '../api/client'
import { listDocuments } from '../api/endpoints'
import { describeError } from '../errors/describeError'

interface Props {
  /** Чому повернули сюди, якщо це не перший вхід (код стерся, змінився, не підійшов). */
  notice: string | null
  onUnlocked: () => void
}

/** Екран коду доступу. Код перевіряється справжнім запитом до захищеного ендпоінта. */
export function AccessGate({ notice, onUnlocked }: Props) {
  const [code, setCode] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  async function onSubmit(event: SubmitEvent<HTMLFormElement>) {
    event.preventDefault()
    setError(null)
    setBusy(true)
    codeStore.set(code.trim())
    try {
      await listDocuments()
      onUnlocked()
    } catch (failure) {
      codeStore.clear() // неперевірений код не лишаємо
      setError(
        failure instanceof ApiError && failure.status === 401
          ? 'Код не підійшов. Перевірте, чи правильно ви його скопіювали.'
          : describeError(failure),
      )
    } finally {
      setBusy(false)
    }
  }

  const message = error ?? notice
  return (
    <main className="panel gate">
      <h1>Запитай документ</h1>
      <p className="muted">
        Це закритий демонстраційний сервіс. Введіть код доступу, який вам дали разом із посиланням.
      </p>
      <form onSubmit={onSubmit}>
        <div className="field">
          <label htmlFor="access-code">Код доступу</label>
          <input
            id="access-code"
            type="password"
            value={code}
            onChange={(e) => setCode(e.target.value)}
            autoComplete="off"
            autoFocus
            disabled={busy}
          />
        </div>
        {message !== null && (
          <p className="banner" role="alert">
            {message}
          </p>
        )}
        <button type="submit" disabled={busy || code.trim() === ''}>
          {busy ? 'Перевіряю…' : 'Увійти'}
        </button>
      </form>
    </main>
  )
}
