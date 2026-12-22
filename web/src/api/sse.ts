/**
 * Розбір потоку server-sent events. Чиста функція без fetch і DOM: їй байдуже, звідки
 * приходять шматки тексту й як вони порізані.
 *
 * Стан між викликами це лише недочитаний хвіст. Подія закінчується порожнім рядком, а мережа
 * ріже потік де завгодно: посеред рядка, посеред `\r\n`, між двома подіями.
 */

/** Одна подія потоку. `event` без поля `event:` це 'message', як у специфікації. */
export interface SseMessage {
  event: string
  data: string
  id: string | null
}

export interface SseState {
  /** Те, що ще не закінчилось порожнім рядком. */
  readonly rest: string
}

export const initialSseState: SseState = { rest: '' }

export interface SseChunkResult {
  state: SseState
  messages: SseMessage[]
}

function parseBlock(block: string): SseMessage | null {
  let event = 'message'
  let id: string | null = null
  const data: string[] = []
  for (const line of block.split('\n')) {
    // Рядок на «:» це коментар. Через нього сервер шле keep-alive «: ping».
    if (line === '' || line.startsWith(':')) continue
    const colon = line.indexOf(':')
    const field = colon === -1 ? line : line.slice(0, colon)
    let value = colon === -1 ? '' : line.slice(colon + 1)
    if (value.startsWith(' ')) value = value.slice(1)
    if (field === 'event') event = value
    else if (field === 'data') data.push(value)
    else if (field === 'id') id = value
    // retry та невідомі поля ігноруємо
  }
  // Блок без даних (самі коментарі) подією не є: ніхто нічого не отримує
  const joined = data.join('\n')
  return joined === '' ? null : { event, data: joined, id }
}

/** Додає шматок тексту до потоку й повертає всі події, що закінчились у ньому. */
export function parseSseChunk(state: SseState, chunk: string): SseChunkResult {
  const text = state.rest + chunk
  // Кінцевий «\r» може бути першою половиною «\r\n» з наступного шматка: тримаємо його
  const held = text.endsWith('\r') ? '\r' : ''
  const normalized = (held ? text.slice(0, -1) : text).replace(/\r\n?/g, '\n')

  const blocks = normalized.split('\n\n')
  const rest = (blocks.pop() ?? '') + held

  const messages: SseMessage[] = []
  for (const block of blocks) {
    const message = parseBlock(block)
    if (message !== null) messages.push(message)
  }
  return { state: { rest }, messages }
}
