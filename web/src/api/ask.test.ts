import { beforeEach, describe, expect, it, vi } from 'vitest'
import { codeStore } from './accessCode'
import { parseAskEvent, streamAsk } from './ask'
import { ApiError, setUnauthorizedHandler } from './client'
import type { AskEvent } from './types'

const msg = (event: string, data: unknown) => ({ event, data: JSON.stringify(data), id: null })

const ANSWER_DATA = {
  status: 'answered',
  found: true,
  answer: 'Дніпро',
  citations: [
    {
      document_id: 1,
      document_title: 'Ріки',
      chunk_id: 5,
      quote: 'Дніпро',
      start: 10,
      end: 16,
    },
  ],
  steps: 2,
  searches: 1,
}

describe('parseAskEvent', () => {
  it('step', () => {
    expect(parseAskEvent(msg('step', { step: 2, max_steps: 4 }))).toEqual({
      type: 'step',
      step: 2,
      maxSteps: 4,
    })
  })

  it('search рахує знайдені фрагменти й переймає documentId', () => {
    const data = { step: 1, query: 'q', document_id: 7, hits: [{ chunk_id: 1 }, { chunk_id: 2 }] }
    expect(parseAskEvent(msg('search', data))).toEqual({
      type: 'search',
      step: 1,
      query: 'q',
      documentId: 7,
      hits: 2,
    })
  })

  it('search без document_id це null', () => {
    const data = { step: 1, query: 'q', document_id: null, hits: [] }
    expect(parseAskEvent(msg('search', data))).toMatchObject({ documentId: null, hits: 0 })
  })

  it('rejected', () => {
    expect(parseAskEvent(msg('rejected', { step: 1, problems: ['a', 'b'] }))).toEqual({
      type: 'rejected',
      step: 1,
      problems: ['a', 'b'],
    })
  })

  it('answer з цитатами', () => {
    expect(parseAskEvent(msg('answer', ANSWER_DATA))).toEqual({ type: 'answer', answer: ANSWER_DATA })
  })

  it('error', () => {
    expect(parseAskEvent(msg('error', { code: 'llm_refused', message: 'm' }))).toEqual({
      type: 'error',
      code: 'llm_refused',
      message: 'm',
    })
  })

  it('done', () => {
    expect(parseAskEvent(msg('done', {}))).toEqual({ type: 'done' })
  })

  it.each([
    ['невідома подія (новіший сервер)', msg('progress', { x: 1 })],
    ['step без полів', msg('step', {})],
    ['search без hits', msg('search', { step: 1, query: 'q' })],
    ['rejected з не-рядками', msg('rejected', { step: 1, problems: [1] })],
    ['answer із чужим статусом', msg('answer', { ...ANSWER_DATA, status: 'weird' })],
    ['answer з цитатою без start', msg('answer', { ...ANSWER_DATA, citations: [{ chunk_id: 1 }] })],
    ['error без коду', msg('error', { message: 'm' })],
    ['не JSON', { event: 'step', data: '{oops', id: null }],
    ['JSON не об\'єкт', msg('step', [1, 2])],
  ])('%s → null', (_name, message) => {
    expect(parseAskEvent(message)).toBeNull()
  })
})

const encoder = new TextEncoder()

/** Відповідь fetch із потоком байтів, порізаним на задані шматки. */
function streamResponse(chunks: Uint8Array[], status = 200): Response {
  const body = new ReadableStream<Uint8Array>({
    start(controller) {
      for (const chunk of chunks) controller.enqueue(chunk)
      controller.close()
    },
  })
  return new Response(body, { status, headers: { 'Content-Type': 'text/event-stream' } })
}

async function collect(iterator: AsyncGenerator<AskEvent>): Promise<AskEvent[]> {
  const events: AskEvent[] = []
  for await (const event of iterator) events.push(event)
  return events
}

const STREAM =
  'event: step\ndata: {"step":1,"max_steps":4}\n\n' +
  ': ping\n\n' +
  `event: answer\ndata: ${JSON.stringify(ANSWER_DATA)}\n\n` +
  'event: done\ndata: {}\n\n'

describe('streamAsk', () => {
  it('відправляє питання й document_id POST-ом і читає всі події', async () => {
    const fetchMock = vi.fn().mockResolvedValue(streamResponse([encoder.encode(STREAM)]))
    vi.stubGlobal('fetch', fetchMock)

    const events = await collect(streamAsk('Що за ріка?', 3, new AbortController().signal))

    expect(events.map((e) => e.type)).toEqual(['step', 'answer', 'done'])
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit]
    expect(url).toBe('/api/ask')
    expect(init.method).toBe('POST')
    expect(JSON.parse(init.body as string)).toEqual({ question: 'Що за ріка?', document_id: 3 })
  })

  it('кирилиця, розрізана посеред байтів, не псується', async () => {
    const bytes = encoder.encode(STREAM)
    // Різ усередині «Дніпро» (кожна літера це два байти): шукаємо непарну позицію
    const cut = bytes.findIndex((_, i) => i > 0 && bytes[i - 1] === 0xd0 && bytes[i] !== undefined) + 0
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(streamResponse([bytes.slice(0, cut), bytes.slice(cut)])),
    )

    const events = await collect(streamAsk('q', null, new AbortController().signal))

    const answer = events.find((e) => e.type === 'answer')
    expect(answer).toMatchObject({ answer: { answer: 'Дніпро' } })
  })

  it('по одному байту', async () => {
    const chunks = Array.from(encoder.encode(STREAM), (b) => new Uint8Array([b]))
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(streamResponse(chunks)))

    const events = await collect(streamAsk('q', null, new AbortController().signal))

    expect(events.map((e) => e.type)).toEqual(['step', 'answer', 'done'])
  })

  it('404 до початку потоку це ApiError із повідомленням сервера', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(
        new Response(JSON.stringify({ detail: 'Document 9 not found' }), { status: 404 }),
      ),
    )
    const error = await collect(streamAsk('q', 9, new AbortController().signal)).catch((e: unknown) => e)
    expect(error).toBeInstanceOf(ApiError)
    expect(error).toMatchObject({ status: 404, detail: 'Document 9 not found' })
  })

  it('сервер недоступний це ApiError зі status 0', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('Failed to fetch')))
    const error = await collect(streamAsk('q', null, new AbortController().signal)).catch((e: unknown) => e)
    expect(error).toMatchObject({ status: 0 })
  })

  it('обрив з\'єднання посеред потоку це ApiError зі status 0', async () => {
    // Спершу доставляється шматок, і лише потім з'єднання рветься (як у справжній мережі)
    let pulls = 0
    const body = new ReadableStream<Uint8Array>({
      pull(controller) {
        pulls += 1
        if (pulls === 1) {
          controller.enqueue(encoder.encode('event: step\ndata: {"step":1,"max_steps":4}\n\n'))
        } else {
          controller.error(new TypeError('network error'))
        }
      },
    })
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(body)))

    const seen: AskEvent[] = []
    const run = async () => {
      for await (const event of streamAsk('q', null, new AbortController().signal)) seen.push(event)
    }

    await expect(run()).rejects.toMatchObject({ status: 0 })
    expect(seen.map((e) => e.type)).toEqual(['step']) // те, що встигло дійти, не губиться
  })

  it('скасування завершує потік без помилки', async () => {
    const controller = new AbortController()
    vi.stubGlobal(
      'fetch',
      vi.fn().mockImplementation(() => {
        controller.abort()
        return Promise.reject(new DOMException('aborted', 'AbortError'))
      }),
    )
    expect(await collect(streamAsk('q', null, controller.signal))).toEqual([])
  })

  it('потік, що закрився без done, просто закінчується (це бачить редʼюсер)', async () => {
    const chunk = encoder.encode('event: step\ndata: {"step":1,"max_steps":4}\n\n')
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(streamResponse([chunk])))
    const events = await collect(streamAsk('q', null, new AbortController().signal))
    expect(events.map((e) => e.type)).toEqual(['step'])
  })
})

describe('streamAsk: код доступу й відмови до початку потоку', () => {
  beforeEach(() => {
    codeStore.clear()
    setUnauthorizedHandler(null)
  })

  it('надсилає код у заголовку Authorization', async () => {
    codeStore.set('abc123')
    const fetchMock = vi.fn().mockResolvedValue(streamResponse([encoder.encode(STREAM)]))
    vi.stubGlobal('fetch', fetchMock)

    await collect(streamAsk('q', null, new AbortController().signal))

    const init = (fetchMock.mock.calls[0] as [string, RequestInit])[1]
    expect((init.headers as Headers).get('Authorization')).toBe('Bearer abc123')
  })

  it('401 до початку потоку: ApiError і сигнал «потрібен код»', async () => {
    codeStore.set('wrong')
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(new Response('{"detail":"Invalid or missing access code."}', { status: 401 })),
    )
    const handler = vi.fn()
    setUnauthorizedHandler(handler)

    const error = await collect(streamAsk('q', null, new AbortController().signal)).catch((e: unknown) => e)

    expect(error).toMatchObject({ status: 401 })
    expect(handler).toHaveBeenCalledExactlyOnceWith(true)
  })

  it('429 до початку потоку несе Retry-After і код причини', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(
        new Response('{"detail":"x","code":"daily_limit"}', {
          status: 429,
          headers: { 'Retry-After': '3600' },
        }),
      ),
    )
    const error = await collect(streamAsk('q', null, new AbortController().signal)).catch((e: unknown) => e)
    expect(error).toMatchObject({ status: 429, retryAfter: 3600, code: 'daily_limit' })
  })
})

