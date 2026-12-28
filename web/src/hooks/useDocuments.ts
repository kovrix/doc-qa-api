import { useCallback, useEffect, useState } from 'react'
import { listDocuments } from '../api/endpoints'
import type { DocumentSummary } from '../api/types'

/** Список документів: завантаження, помилка (з повтором) і локальні оновлення після дій. */
export function useDocuments() {
  // null означає «ще завантажується»
  const [documents, setDocuments] = useState<DocumentSummary[] | null>(null)
  // Помилку тримаємо сирою (в обгортці, бо cause може бути будь-чим): текст підбирається при показі
  const [error, setError] = useState<{ cause: unknown } | null>(null)
  const [attempt, setAttempt] = useState(0)

  useEffect(() => {
    let cancelled = false
    listDocuments()
      .then((loaded) => {
        if (cancelled) return
        setDocuments(loaded)
        setError(null)
      })
      .catch((failure: unknown) => {
        if (!cancelled) setError({ cause: failure })
      })
    return () => {
      cancelled = true
    }
  }, [attempt])

  const retry = useCallback(() => {
    setError(null)
    setAttempt((n) => n + 1)
  }, [])

  /** Новий документ іде першим: сервер теж віддає найновіші зверху. */
  const add = useCallback((created: DocumentSummary) => {
    setDocuments((current) => [created, ...(current ?? [])])
  }, [])

  const remove = useCallback((id: number) => {
    setDocuments((current) => current?.filter((d) => d.id !== id) ?? null)
  }, [])

  return { documents, error, retry, add, remove }
}
