import { useState } from 'react'
import { deleteDocument } from '../api/endpoints'
import { ApiError } from '../api/client'
import type { DocumentSummary } from '../api/types'
import { describeError } from '../errors/describeError'
import { formatDate } from '../lib/format'
import { pluralUk } from '../ask/progress'

interface Props {
  documents: DocumentSummary[]
  onOpen: (document: DocumentSummary) => void
  onDeleted: (id: number) => void
}

export function DocumentList({ documents, onOpen, onDeleted }: Props) {
  // Видалення з підтвердженням на місці: без вікна confirm, яке блокує сторінку
  const [confirming, setConfirming] = useState<number | null>(null)
  const [deleting, setDeleting] = useState<number | null>(null)
  const [error, setError] = useState<string | null>(null)

  async function onDelete(id: number) {
    setError(null)
    setDeleting(id)
    try {
      await deleteDocument(id)
      onDeleted(id)
    } catch (failure) {
      // Уже видалено в іншому вікні: з екрана прибираємо, але кажемо про це
      if (failure instanceof ApiError && failure.status === 404) onDeleted(id)
      setError(describeError(failure))
    } finally {
      setDeleting(null)
      setConfirming(null)
    }
  }

  return (
    <>
      {error !== null && (
        <p className="banner" role="alert">
          {error}
        </p>
      )}
      <ul className="docs">
        {documents.map((doc) => (
          <li key={doc.id} className="doc">
            <button type="button" className="doc-open" onClick={() => onOpen(doc)}>
              <span className="doc-title">{doc.title}</span>
              <span className="muted small">
                {doc.chunks} {pluralUk(doc.chunks, 'фрагмент', 'фрагменти', 'фрагментів')},{' '}
                {formatDate(doc.created_at)}
              </span>
            </button>
            {confirming === doc.id ? (
              <span className="doc-confirm">
                <button
                  type="button"
                  className="danger"
                  onClick={() => onDelete(doc.id)}
                  disabled={deleting === doc.id}
                >
                  {deleting === doc.id ? 'Видаляю…' : 'Так, видалити'}
                </button>
                <button type="button" className="secondary" onClick={() => setConfirming(null)}>
                  Ні
                </button>
              </span>
            ) : (
              <button
                type="button"
                className="secondary"
                aria-label={`Видалити «${doc.title}»`}
                onClick={() => setConfirming(doc.id)}
              >
                Видалити
              </button>
            )}
          </li>
        ))}
      </ul>
    </>
  )
}
