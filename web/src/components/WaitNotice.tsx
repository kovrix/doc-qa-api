import { useMessages } from '../i18n/lang'
import { formatWait } from '../lib/format'

interface Props {
  message: string
  /** Скільки секунд лишилось чекати. 0: можна повторювати. */
  remaining: number
}

/** Помилка 429 із живим відліком: скільки ще чекати, а потім «можна ще раз». */
export function WaitNotice({ message, remaining }: Props) {
  const m = useMessages()
  return (
    <p className="banner banner-warn" role="alert">
      {message}{' '}
      {remaining > 0 ? m.tryAgainIn(formatWait(remaining, m)) : m.canTryAgain}
    </p>
  )
}
