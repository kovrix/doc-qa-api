export interface Highlighted {
  before: string
  marked: string
  after: string
}

/**
 * Ділить текст на три частини для підсвічування [start, end). Некоректний діапазон (від'ємний,
 * порожній, за межами тексту) не кидає помилки: весь текст лишається без виділення, бо краще
 * показати документ, ніж зламати екран через цитату.
 */
export function splitHighlight(text: string, start: number, end: number): Highlighted {
  const valid = Number.isInteger(start) && Number.isInteger(end) && start >= 0 && start < end
  if (!valid || start >= text.length) return { before: text, marked: '', after: '' }
  const stop = Math.min(end, text.length)
  return { before: text.slice(0, start), marked: text.slice(start, stop), after: text.slice(stop) }
}
