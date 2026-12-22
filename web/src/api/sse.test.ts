import { describe, expect, it } from 'vitest'
import { initialSseState, parseSseChunk, type SseMessage } from './sse'

/** Прогоняє шматки по черзі й збирає всі події, як це робить читач потоку. */
function feed(...chunks: string[]): SseMessage[] {
  let state = initialSseState
  const all: SseMessage[] = []
  for (const chunk of chunks) {
    const result = parseSseChunk(state, chunk)
    state = result.state
    all.push(...result.messages)
  }
  return all
}

const STEP = 'event: step\ndata: {"step":1,"max_steps":4}\n\n'
const DONE = 'event: done\ndata: {}\n\n'

describe('parseSseChunk: одна подія', () => {
  it('читає назву й дані', () => {
    expect(feed(STEP)).toEqual([{ event: 'step', data: '{"step":1,"max_steps":4}', id: null }])
  })

  it('без поля event назва це message', () => {
    expect(feed('data: hi\n\n')).toEqual([{ event: 'message', data: 'hi', id: null }])
  })

  it('дані без пробілу після двокрапки теж читаються', () => {
    expect(feed('data:hi\n\n')[0]?.data).toBe('hi')
  })

  it('кілька рядків data склеює переносом рядка', () => {
    expect(feed('data: a\ndata: b\n\n')[0]?.data).toBe('a\nb')
  })

  it('читає id', () => {
    expect(feed('id: 7\ndata: x\n\n')[0]?.id).toBe('7')
  })

  it('ігнорує невідомі поля й retry', () => {
    expect(feed('retry: 3000\nfoo: bar\ndata: x\n\n')).toEqual([
      { event: 'message', data: 'x', id: null },
    ])
  })

  it('читає кирилицю як є', () => {
    expect(feed('data: {"answer":"Дніпро — ріка"}\n\n')[0]?.data).toBe('{"answer":"Дніпро — ріка"}')
  })
})

describe('parseSseChunk: подія, розрізана на шматки', () => {
  it('посеред значення', () => {
    expect(feed('event: step\ndata: {"step"', ':1,"max_steps":4}\n\n')).toEqual(feed(STEP))
  })

  it('посеред назви поля', () => {
    expect(feed('eve', 'nt: step\nda', 'ta: {"step":1,"max_steps":4}\n\n')).toEqual(feed(STEP))
  })

  it('між двома переносами, що закривають подію', () => {
    expect(feed('event: step\ndata: {"step":1,"max_steps":4}\n', '\n')).toEqual(feed(STEP))
  })

  it('по одному символу', () => {
    expect(feed(...(STEP + DONE))).toEqual(feed(STEP + DONE))
  })

  it('поки подія не закінчилась порожнім рядком, її нема', () => {
    expect(feed('event: step\ndata: {}\n')).toEqual([])
  })

  it('кінцевий «\\r» чекає на «\\n» з наступного шматка і не дає зайвої події', () => {
    expect(feed('data: a\r', '\n\r', '\ndata: b\r\n\r\n')).toEqual([
      { event: 'message', data: 'a', id: null },
      { event: 'message', data: 'b', id: null },
    ])
  })

  it('не сплутає розріз усередині багатобайтового тексту, бо працює з уже декодованим рядком', () => {
    expect(feed('data: Дні', 'про\n\n')[0]?.data).toBe('Дніпро')
  })
})

describe('parseSseChunk: кілька подій в одному шматку', () => {
  it('віддає обидві по порядку', () => {
    expect(feed(STEP + DONE).map((m) => m.event)).toEqual(['step', 'done'])
  })

  it('повна подія і початок наступної', () => {
    const first = parseSseChunk(initialSseState, STEP + 'event: do')
    expect(first.messages.map((m) => m.event)).toEqual(['step'])
    expect(first.state.rest).toBe('event: do')
    expect(parseSseChunk(first.state, 'ne\ndata: {}\n\n').messages.map((m) => m.event)).toEqual([
      'done',
    ])
  })

  it('три події, що закінчуються рівно на межі шматка', () => {
    expect(feed(STEP + DONE, STEP).map((m) => m.event)).toEqual(['step', 'done', 'step'])
  })
})

describe('parseSseChunk: keep-alive і коментарі', () => {
  it('«: ping» не дає події', () => {
    expect(feed(': ping\n\n')).toEqual([])
  })

  it('keep-alive між подіями їх не зачіпає', () => {
    expect(feed(STEP, ': ping\n\n', DONE).map((m) => m.event)).toEqual(['step', 'done'])
  })

  it('keep-alive посеред шматків теж', () => {
    expect(feed(': pi', 'ng\n', '\n', STEP)).toEqual(feed(STEP))
  })

  it('коментар усередині події не псує її', () => {
    expect(feed('event: step\n: заодно\ndata: {}\n\n')).toEqual([
      { event: 'step', data: '{}', id: null },
    ])
  })

  it('подія з порожніми даними не доставляється', () => {
    expect(feed('event: x\ndata:\n\n')).toEqual([])
  })
})

describe('parseSseChunk: стан', () => {
  it('порожній шматок нічого не міняє', () => {
    const state = parseSseChunk(initialSseState, 'data: a').state
    expect(parseSseChunk(state, '')).toEqual({ state, messages: [] })
  })

  it('не мутує попередній стан', () => {
    const before = { rest: 'data: a' }
    parseSseChunk(before, '\n\n')
    expect(before).toEqual({ rest: 'data: a' })
  })
})
