export interface Highlighted {
  before: string
  marked: string
  after: string
}

/**
 * Ділить текст на три частини для підсвічування [start, end).
 *
 * Позиції від сервера це індекси символів Python, тобто кодові точки Unicode. Метод `slice` у JS
 * рахує одиниці UTF-16, де емодзі та інші символи поза BMP займають по дві одиниці, тож кожен
 * такий символ зсунув би діапазон. Тому ріжемо за кодовими точками (`Array.from`).
 *
 * Некоректний діапазон (від'ємний, порожній, за межами тексту) не кидає помилки: весь текст
 * лишається без виділення, бо краще показати документ, ніж зламати екран через цитату.
 */
export function splitHighlight(text: string, start: number, end: number): Highlighted {
  const valid = Number.isInteger(start) && Number.isInteger(end) && start >= 0 && start < end
  if (!valid) return { before: text, marked: '', after: '' }
  const chars = Array.from(text)
  if (start >= chars.length) return { before: text, marked: '', after: '' }
  const stop = Math.min(end, chars.length)
  return {
    before: chars.slice(0, start).join(''),
    marked: chars.slice(start, stop).join(''),
    after: chars.slice(stop).join(''),
  }
}
