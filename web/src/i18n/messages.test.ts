import { describe, expect, it } from 'vitest'
import { ApiError } from '../api/client'
import { currentStatus, describeProgress } from '../ask/progress'
import { describeError, describeStreamError, toErrorView } from '../errors/describeError'
import { formatDate, formatWait } from '../lib/format'
import { allMessages, en, uk, type Messages } from './messages'
import { pluralEn } from './plural'

const CYRILLIC = /[Ѐ-ӿ]/

/** Усі тексти словника: рядки як є, а функції викликані з тестовими аргументами. */
function collect(value: unknown, path = ''): [string, string][] {
  if (typeof value === 'string') return [[path, value]]
  if (typeof value === 'function') {
    const produced = (value as (...args: unknown[]) => unknown)(...sampleArgs(path))
    return typeof produced === 'string' ? [[path, produced]] : []
  }
  if (typeof value === 'object' && value !== null) {
    return Object.entries(value).flatMap(([key, inner]) => collect(inner, path === '' ? key : `${path}.${key}`))
  }
  return []
}

/** Чим викликати функцію-текст: аргументів різного типу й різної кількості вона не потребує. */
function sampleArgs(path: string): unknown[] {
  if (path === 'tooLong') return ['X', 5]
  if (path === 'wait.minutesSeconds' || path === 'wait.hoursMinutes' || path === 'step') return [2, 3]
  if (path === 'searched') return ['Mars', 3]
  if (path === 'deleteDocumentLabel' || path === 'openInText' || path === 'quoteLabel' || path === 'quoted') return ['Mars']
  if (path === 'tryAgainIn') return ['5 s']
  if (path === 'genericWithCode') return [418]
  if (['required', 'notEmpty', 'tooShort', 'invalid', 'fieldNamed'].includes(path)) return ['X']
  return [3]
}

function keysOf(value: unknown, path = ''): string[] {
  if (typeof value === 'object' && value !== null) {
    return Object.entries(value).flatMap(([key, inner]) => keysOf(inner, path === '' ? key : `${path}.${key}`))
  }
  return [path]
}

describe('словники', () => {
  it('в обох мовах однаковий набір текстів', () => {
    expect(keysOf(en).sort()).toEqual(keysOf(uk).sort())
  })

  it.each([
    ['uk', uk],
    ['en', en],
  ] as const)('%s: жоден текст не порожній', (_lang, messages) => {
    for (const [path, text] of collect(messages)) {
      if (path === 'lang' || path === 'locale') continue
      expect(text.trim(), path).not.toBe('')
    }
  })

  it('англійський інтерфейс без жодної кириличної літери', () => {
    for (const [path, text] of collect(en)) {
      expect(CYRILLIC.test(text), `${path}: ${text}`).toBe(false)
    }
  })

  it('український інтерфейс українською, а не залишками англійської', () => {
    // Кожен текст має хоч одну кириличну літеру, окрім технічних значень на кшталт мови й формату дати
    const technical = new Set(['lang', 'locale', 'quoted', 'wait.seconds'])
    for (const [path, text] of collect(uk)) {
      if (technical.has(path)) continue
      expect(CYRILLIC.test(text), `${path}: ${text}`).toBe(true)
    }
  })

  it('кожна мова має своє поле lang і є в реєстрі', () => {
    expect(allMessages.uk.lang).toBe('uk')
    expect(allMessages.en.lang).toBe('en')
  })

  it('тексти з параметрами підставляють їх', () => {
    expect(en.searched('Mars', 0)).toContain('Mars')
    expect(en.deleteDocumentLabel('My doc')).toContain('My doc')
    expect(en.quoteLabel('a quote')).toContain('a quote')
    expect(en.stepLimitBody(4)).toContain('4')
  })
})

describe('англійська множина', () => {
  it.each([
    [0, 'chunks'],
    [1, 'chunk'],
    [2, 'chunks'],
    [11, 'chunks'],
    [21, 'chunks'],
  ])('%i → %s', (n, word) => {
    expect(pluralEn(n, 'chunk', 'chunks')).toBe(word)
  })

  it('фрагменти й цитати', () => {
    expect(en.fragments(1)).toBe('1 chunk')
    expect(en.fragments(18)).toBe('18 chunks')
    expect(en.citations(1)).toBe('1 citation')
    expect(en.citations(3)).toBe('3 citations')
  })
})

describe('помилки англійською', () => {
  const m: Messages = en

  it('не ApiError це загальне повідомлення', () => {
    expect(describeError(new Error('boom'), m)).toBe('Something went wrong. Please try again.')
  })

  it.each([
    [0, 'Cannot reach the server'],
    [401, 'access code'],
    [404, 'no longer exists'],
    [413, 'too large'],
    [502, 'did not respond'],
    [503, 'overloaded'],
    [500, 'Server error'],
  ])('статус %s', (status, fragment) => {
    expect(describeError(new ApiError(status), m)).toContain(fragment)
  })

  it('невідомий 4xx додає код', () => {
    expect(describeError(new ApiError(418), m)).toContain('(code 418)')
  })

  it('422: порожнє, задовге і відсутнє поле називає по-людськи', () => {
    const detail = (type: string, loc: string, ctx?: Record<string, unknown>) =>
      new ApiError(422, [{ type, loc: ['body', loc], msg: '', ctx }])
    expect(describeError(detail('string_too_short', 'question', { min_length: 1 }), m)).toBe(
      'The “Question” field cannot be empty.',
    )
    expect(describeError(detail('string_too_long', 'title', { max_length: 200 }), m)).toBe(
      'The “Title” field is too long (maximum 200).',
    )
    expect(describeError(detail('missing', 'text'), m)).toBe('The “Text” field: required.')
    expect(describeError(detail('int_parsing', 'other'), m)).toBe('Value: invalid value.')
  })

  it('429: текст залежить від причини, а час очікування від мови не залежить', () => {
    const rate = toErrorView(new ApiError(429, null, 42, 'rate_limited'), m)
    expect(rate).toEqual({ message: 'Too many requests from your address.', retryAfter: 42 })
    const daily = toErrorView(new ApiError(429, null, 50400, 'daily_limit'), m)
    expect(daily.message).toBe('The daily question limit for the whole service has been reached.')
    expect(toErrorView(new ApiError(429, null, 42, 'rate_limited'), uk).retryAfter).toBe(42)
  })

  it('помилки потоку: відомий код має свій текст, невідомий лишає текст сервера', () => {
    expect(describeStreamError('llm_refused', 'x', m)).toContain('declined')
    expect(describeStreamError('new_code', 'Something new', m)).toBe('Something new')
    expect(describeStreamError('new_code', '', m)).toBe('Something went wrong. Please try again.')
  })

  it('одна й та сама помилка по-різному в різних мовах', () => {
    const error = new ApiError(404)
    expect(describeError(error, uk)).not.toBe(describeError(error, en))
  })
})

describe('хід роботи англійською', () => {
  it('крок, пошук із результатами, без результатів і відхилена чернетка', () => {
    expect(describeProgress({ kind: 'step', step: 2, maxSteps: 4 }, en)).toBe('The model is thinking (step 2 of 4)')
    expect(describeProgress({ kind: 'search', query: 'Dnieper length', hits: 3 }, en)).toBe(
      'Searching: “Dnieper length”, found 3 chunks',
    )
    expect(describeProgress({ kind: 'search', query: 'Mars', hits: 1 }, en)).toContain('found 1 chunk')
    expect(describeProgress({ kind: 'search', query: 'Mars', hits: 0 }, en)).toContain('nothing found')
    expect(describeProgress({ kind: 'rejected', problems: ['x'] }, en)).toContain('failed verification')
  })

  it('до першої події запит лише надіслано', () => {
    expect(currentStatus([], en)).toBe('Request sent')
  })
})

describe('час і дата англійською', () => {
  it.each([
    [45, '45 s'],
    [60, '1 min'],
    [125, '2 min 5 s'],
    [3600, '1 h'],
    [52980, '14 h 43 min'],
  ])('%i s → %s', (seconds, expected) => {
    expect(formatWait(seconds, en)).toBe(expected)
  })

  it('дата повним місяцем мови', () => {
    expect(formatDate('2026-12-15T10:00:00Z', en)).toBe('15 December 2026')
    expect(formatDate('not a date', en)).toBe('not a date')
  })
})
