import { currentStatus, describeProgress, type ProgressItem } from '../ask/progress'

interface Props {
  progress: readonly ProgressItem[]
}

/** Хід роботи: поточний рядок («Шукаю: …») і, окремо, усе, що вже було. */
export function Progress({ progress }: Props) {
  const done = progress.slice(0, -1)
  return (
    <div className="progress">
      <p className="progress-now" role="status">
        <span className="pulse" aria-hidden="true" />
        {currentStatus(progress)}
      </p>
      {done.length > 0 && (
        <ul className="progress-trail">
          {done.map((item, i) => (
            <li key={i}>{describeProgress(item)}</li>
          ))}
        </ul>
      )}
    </div>
  )
}
