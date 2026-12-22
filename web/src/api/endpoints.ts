import { request } from './client'
import type { DocumentDetail, DocumentSummary } from './types'

export function listDocuments(): Promise<DocumentSummary[]> {
  return request<DocumentSummary[]>('/documents')
}

export function getDocument(id: number, signal?: AbortSignal): Promise<DocumentDetail> {
  return request<DocumentDetail>(`/documents/${id}`, { signal })
}

export function createDocument(title: string, text: string): Promise<DocumentSummary> {
  return request<DocumentSummary>('/documents', { method: 'POST', body: { title, text } })
}

export function deleteDocument(id: number): Promise<void> {
  return request<void>(`/documents/${id}`, { method: 'DELETE' })
}
