import { useEffect, useRef, useState } from 'react'
import { getDocument } from '../api/endpoints'
import type { DocumentDetail } from '../api/types'
import { describeError } from '../errors/describeError'
import { useMessages } from '../i18n/lang'
import { splitHighlight } from '../lib/highlight'

export interface ViewerTarget {
  documentId: number
  title: string
  /** Що підсвітити: півінтервал [start, end) і цитата для підпису. Без нього лише читання. */
  highlight?: { start: number; end: number; quote: string }
}

interface Props {
  target: ViewerTarget
  onClose: () => void
}

type Loaded =
  | { status: 'loading' }
  | { status: 'error'; cause: unknown }
  | { status: 'ready'; document: DocumentDetail }

/**
 * Документ у модальному вікні з підсвіченим фрагментом. Рендериться заново для кожної цілі
 * (у батька key), тож стан завантаження не треба скидати вручну.
 */
export function DocumentViewer({ target, onClose }: Props) {
  const m = useMessages()
  const dialog = useRef<HTMLDialogElement>(null)
  const mark = useRef<HTMLElement>(null)
  const [loaded, setLoaded] = useState<Loaded>({ status: 'loading' })

  useEffect(() => {
    dialog.current?.showModal() // фокус у вікні, Esc закриває, решта сторінки неактивна
  }, [])

  useEffect(() => {
    const controller = new AbortController()
    getDocument(target.documentId, controller.signal)
      .then((document) => setLoaded({ status: 'ready', document }))
      .catch((error: unknown) => {
        if (!controller.signal.aborted) setLoaded({ status: 'error', cause: error })
      })
    return () => controller.abort()
  }, [target.documentId])

  const ready = loaded.status === 'ready'
  useEffect(() => {
    // Довгий документ: підсвічений фрагмент має опинитись у полі зору
    if (ready) mark.current?.scrollIntoView({ block: 'center' })
  }, [ready])

  const parts =
    loaded.status === 'ready'
      ? splitHighlight(
          loaded.document.text,
          target.highlight?.start ?? -1,
          target.highlight?.end ?? -1,
        )
      : null

  return (
    <dialog ref={dialog} className="viewer" aria-labelledby="viewer-title" onClose={onClose}>
      <header className="viewer-head">
        <h2 id="viewer-title">{target.title}</h2>
        <button type="button" className="secondary" onClick={() => dialog.current?.close()}>
          {m.close}
        </button>
      </header>
      {target.highlight !== undefined && (
        <p className="viewer-quote">{m.quoteLabel(target.highlight.quote)}</p>
      )}
      {loaded.status === 'loading' && <p className="muted">{m.loadingDocument}</p>}
      {loaded.status === 'error' && (
        <p className="banner" role="alert">
          {describeError(loaded.cause, m)}
        </p>
      )}
      {parts !== null && (
        <pre className="doc-text">
          {parts.before}
          {parts.marked !== '' && (
            <mark ref={mark} className="cited">
              {parts.marked}
            </mark>
          )}
          {parts.after}
        </pre>
      )}
    </dialog>
  )
}
