import { currentStatus, describeProgress, type ProgressItem } from '../ask/progress'
import { useMessages } from '../i18n/lang'

interface Props {
  progress: readonly ProgressItem[]
}

/** Хід роботи: поточний рядок («Шукаю: …») і, окремо, усе, що вже було. */
export function Progress({ progress }: Props) {
  const m = useMessages()
  const done = progress.slice(0, -1)
  return (
    <div className="progress">
      <p className="progress-now" role="status">
        <span className="pulse" aria-hidden="true" />
        {currentStatus(progress, m)}
      </p>
      {done.length > 0 && (
        <ul className="progress-trail">
          {done.map((item, i) => (
            <li key={i}>{describeProgress(item, m)}</li>
          ))}
        </ul>
      )}
    </div>
  )
}
