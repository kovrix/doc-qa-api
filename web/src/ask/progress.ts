/** Що показуємо, поки модель працює: «шукаю: …» та інші кроки. Чисті функції. */
import type { Messages } from '../i18n/messages'

export type ProgressItem =
  | { kind: 'step'; step: number; maxSteps: number }
  | { kind: 'search'; query: string; hits: number }
  | { kind: 'rejected'; problems: string[] }

export function describeProgress(item: ProgressItem, m: Messages): string {
  switch (item.kind) {
    case 'step':
      return m.step(item.step, item.maxSteps)
    case 'search':
      return m.searched(item.query, item.hits)
    case 'rejected':
      return m.draftRejected
  }
}

/** Поточний стан одним рядком: останній пункт. До першої події це «Запит надіслано». */
export function currentStatus(progress: readonly ProgressItem[], m: Messages): string {
  const last = progress[progress.length - 1]
  return last === undefined ? m.requestSent : describeProgress(last, m)
}
