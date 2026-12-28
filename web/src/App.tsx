import { useRef, useState, useSyncExternalStore } from 'react'
import { accessStore } from './api/access'
import { codeStore } from './api/accessCode'
import type { Citation, DocumentSummary } from './api/types'
import { AccessGate } from './components/AccessGate'
import { AnswerView } from './components/AnswerView'
import { AskForm } from './components/AskForm'
import { DocumentList } from './components/DocumentList'
import { DocumentViewer, type ViewerTarget } from './components/DocumentViewer'
import { LangSwitch } from './components/LangSwitch'
import { UploadForm } from './components/UploadForm'
import { useAsk } from './hooks/useAsk'
import { useDocuments } from './hooks/useDocuments'
import { describeError } from './errors/describeError'
import { useMessages } from './i18n/lang'

export default function App() {
  const access = useSyncExternalStore(accessStore.subscribe, accessStore.get)
  if (access.locked) return <AccessGate notice={access.notice} onUnlocked={accessStore.unlock} />
  return <Workspace />
}

function Workspace() {
  const m = useMessages()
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
      <aside className="panel docs-panel" aria-label={m.documents}>
        <div className="title-row">
          <h1>{m.appName}</h1>
          <div className="title-actions">
            <LangSwitch />
            {signedIn && (
              <button type="button" className="secondary" onClick={() => accessStore.lock(false)}>
                {m.signOut}
              </button>
            )}
          </div>
        </div>
        <h2>{m.documents}</h2>
        {documents === null && error === null && <p className="muted">{m.loading}</p>}
        {error !== null && (
          <div className="notice notice-error" role="alert">
            <p>{describeError(error.cause, m)}</p>
            <button type="button" className="secondary" onClick={retry}>
              {m.retry}
            </button>
          </div>
        )}
        {empty && <p className="empty">{m.noDocumentsYet}</p>}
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
