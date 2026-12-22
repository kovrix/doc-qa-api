/** Типи відповідей бекенду (див. api_schemas.py). */

export interface DocumentSummary {
  id: number
  title: string
  created_at: string
  chunks: number
}

export interface DocumentDetail extends DocumentSummary {
  /** Відновлений із чанків: start/end цитат вказують саме в цей текст. */
  text: string
}

/** Елемент `detail` у відповіді 422 (формат FastAPI). */
export interface FieldError {
  type: string
  loc: (string | number)[]
  msg: string
  ctx?: Record<string, unknown>
}

export interface Citation {
  document_id: number
  document_title: string
  chunk_id: number
  quote: string
  /** Півінтервал [start, end) у тексті документа, як його завантажили. Одиниця це символ Python
   *  (кодова точка Unicode), а не одиниця UTF-16 у JS: див. lib/highlight.ts. */
  start: number
  end: number
}

export type AnswerStatus = 'answered' | 'not_found' | 'unverified' | 'step_limit'

export interface AnswerData {
  status: AnswerStatus
  found: boolean
  answer: string
  citations: Citation[]
  steps: number
  searches: number
}

/** Події, які шле POST /ask. Остання завжди done. */
export type AskEvent =
  | { type: 'step'; step: number; maxSteps: number }
  | { type: 'search'; step: number; query: string; documentId: number | null; hits: number }
  | { type: 'rejected'; step: number; problems: string[] }
  | { type: 'answer'; answer: AnswerData }
  | { type: 'error'; code: string; message: string }
  | { type: 'done' }
