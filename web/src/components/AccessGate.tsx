import { useState, type SubmitEvent } from 'react'
import { codeStore } from '../api/accessCode'
import { ApiError } from '../api/client'
import { listDocuments } from '../api/endpoints'
import { CODE_REJECTED } from '../api/access'
import { describeError } from '../errors/describeError'
import { useMessages } from '../i18n/lang'
import { LangSwitch } from './LangSwitch'

interface Props {
  /** Чому повернули сюди, якщо це не перший вхід (код стерся, змінився, не підійшов). */
  notice: typeof CODE_REJECTED | null
  onUnlocked: () => void
}

/** Екран коду доступу. Код перевіряється справжнім запитом до захищеного ендпоінта. */
export function AccessGate({ notice, onUnlocked }: Props) {
  const [code, setCode] = useState('')
  const [busy, setBusy] = useState(false)
  const m = useMessages()
  // Помилку тримаємо сирою, а текст підбираємо при показі: зміна мови його оновлює
  const [failure, setFailure] = useState<{ cause: unknown } | null>(null)

  async function onSubmit(event: SubmitEvent<HTMLFormElement>) {
    event.preventDefault()
    setFailure(null)
    setBusy(true)
    codeStore.set(code.trim())
    try {
      await listDocuments()
      onUnlocked()
    } catch (cause) {
      codeStore.clear() // неперевірений код не лишаємо
      setFailure({ cause })
    } finally {
      setBusy(false)
    }
  }

  const message =
    failure !== null
      ? failure.cause instanceof ApiError && failure.cause.status === 401
        ? m.codeWrong
        : describeError(failure.cause, m)
      : notice === CODE_REJECTED
        ? m.codeRejected
        : null
  return (
    <main className="panel gate">
      <div className="title-row">
        <h1>{m.appName}</h1>
        <LangSwitch />
      </div>
      <p className="muted">{m.gateIntro}</p>
      <form onSubmit={onSubmit}>
        <div className="field">
          <label htmlFor="access-code">{m.accessCode}</label>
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
          {busy ? m.checking : m.signIn}
        </button>
      </form>
    </main>
  )
}
