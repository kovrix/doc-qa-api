import { useState } from 'react'
import { deleteDocument } from '../api/endpoints'
import { ApiError } from '../api/client'
import type { DocumentSummary } from '../api/types'
import { describeError } from '../errors/describeError'
import { useMessages } from '../i18n/lang'
import { formatDate } from '../lib/format'

interface Props {
  documents: DocumentSummary[]
  onOpen: (document: DocumentSummary) => void
  onDeleted: (id: number) => void
}

export function DocumentList({ documents, onOpen, onDeleted }: Props) {
  // Видалення з підтвердженням на місці: без вікна confirm, яке блокує сторінку
  const [confirming, setConfirming] = useState<number | null>(null)
  const [deleting, setDeleting] = useState<number | null>(null)
  const m = useMessages()
  const [error, setError] = useState<{ cause: unknown } | null>(null)

  async function onDelete(id: number) {
    setError(null)
    setDeleting(id)
    try {
      await deleteDocument(id)
      onDeleted(id)
    } catch (failure) {
      // Уже видалено в іншому вікні: з екрана прибираємо, але кажемо про це
      if (failure instanceof ApiError && failure.status === 404) onDeleted(id)
      setError({ cause: failure })
    } finally {
      setDeleting(null)
      setConfirming(null)
    }
  }

  return (
    <>
      {error !== null && (
        <p className="banner" role="alert">
          {describeError(error.cause, m)}
        </p>
      )}
      <ul className="docs">
        {documents.map((doc) => (
          <li key={doc.id} className="doc">
            <button type="button" className="doc-open" onClick={() => onOpen(doc)}>
              <span className="doc-title">{doc.title}</span>
              <span className="muted small">
                {m.fragments(doc.chunks)}, {formatDate(doc.created_at, m)}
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
                  {deleting === doc.id ? m.deleting : m.confirmDelete}
                </button>
                <button type="button" className="secondary" onClick={() => setConfirming(null)}>
                  {m.cancelDelete}
                </button>
              </span>
            ) : (
              <button
                type="button"
                className="secondary"
                aria-label={m.deleteDocumentLabel(doc.title)}
                onClick={() => setConfirming(doc.id)}
              >
                {m.deleteDocument}
              </button>
            )}
          </li>
        ))}
      </ul>
    </>
  )
}
