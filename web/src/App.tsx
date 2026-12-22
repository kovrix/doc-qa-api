import { useRef, useState, useSyncExternalStore } from 'react'
import { accessStore } from './api/access'
import { codeStore } from './api/accessCode'
import type { Citation, DocumentSummary } from './api/types'
import { AccessGate } from './components/AccessGate'
import { AnswerView } from './components/AnswerView'
import { AskForm } from './components/AskForm'
import { DocumentList } from './components/DocumentList'
import { DocumentViewer, type ViewerTarget } from './components/DocumentViewer'
import { UploadForm } from './components/UploadForm'
import { useAsk } from './hooks/useAsk'
import { useDocuments } from './hooks/useDocuments'

export default function App() {
  const access = useSyncExternalStore(accessStore.subscribe, accessStore.get)
  if (access.locked) return <AccessGate notice={access.notice} onUnlocked={accessStore.unlock} />
  return <Workspace />
}

function Workspace() {
  const { documents, error, retry, add, remove } = useDocuments()
  const { state, ask, cancel, waitRemaining } = useAsk()
  const [viewer, setViewer] = useState<ViewerTarget | null>(null)
  // Що питали востаннє: «Спробувати ще раз» повторює саме це
  const last = useRef<{ question: string; documentId: number | null } | null>(null)
  // Кнопка «Вийти» має сенс, лише якщо сервер просить код (у dev без коду його нема)
  const signedIn = codeStore.get() !== null

  function onAsk(question: string, documentId: number | null) {
    last.current = { question, documentId }
    void ask(question, documentId)
  }

  function onRetry() {
    if (last.current !== null) void ask(last.current.question, last.current.documentId)
  }

  function openDocument(doc: DocumentSummary) {
    setViewer({ documentId: doc.id, title: doc.title })
  }

  function openCitation(citation: Citation) {
    setViewer({
      documentId: citation.document_id,
      title: citation.document_title,
      highlight: { start: citation.start, end: citation.end, quote: citation.quote },
    })
  }

  function onDeleted(id: number) {
    remove(id)
    setViewer((current) => (current?.documentId === id ? null : current))
  }

  const empty = documents !== null && documents.length === 0

  return (
    <div className="app">
      <aside className="panel docs-panel" aria-label="Документи">
        <div className="title-row">
          <h1>Запитай документ</h1>
          {signedIn && (
            <button type="button" className="secondary" onClick={() => accessStore.lock(false)}>
              Вийти
            </button>
          )}
        </div>
        <h2>Документи</h2>
        {documents === null && error === null && <p className="muted">Завантажую…</p>}
        {error !== null && (
          <div className="notice notice-error" role="alert">
            <p>{error}</p>
            <button type="button" className="secondary" onClick={retry}>
              Спробувати ще раз
            </button>
          </div>
        )}
        {empty && (
          <p className="empty">
            Документів ще немає. Додайте текст нижче, і за ним можна буде ставити питання.
          </p>
        )}
        {documents !== null && documents.length > 0 && (
          <DocumentList documents={documents} onOpen={openDocument} onDeleted={onDeleted} />
        )}
        <UploadForm onCreated={add} />
      </aside>

      <main className="panel main-panel">
        <AskForm
          documents={documents ?? []}
          running={state.phase === 'running'}
          disabled={documents === null || empty}
          locked={waitRemaining > 0}
          onAsk={onAsk}
          onCancel={cancel}
        />
        <AnswerView
          state={state}
          onOpenCitation={openCitation}
          onRetry={onRetry}
          waitRemaining={waitRemaining}
        />
      </main>

      {viewer !== null && (
        <DocumentViewer
          key={`${viewer.documentId}-${viewer.highlight?.start ?? 'plain'}`}
          target={viewer}
          onClose={() => setViewer(null)}
        />
      )}
    </div>
  )
}
