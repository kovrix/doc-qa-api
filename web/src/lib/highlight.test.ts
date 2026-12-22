import { describe, expect, it } from 'vitest'
import { splitHighlight } from './highlight'

const TEXT = 'Дніпро — ріка. Київ стоїть на Дніпрі.'

describe('splitHighlight', () => {
  it('ділить на до, виділене й після', () => {
    const start = TEXT.indexOf('Київ')
    const result = splitHighlight(TEXT, start, start + 'Київ стоїть'.length)
    expect(result).toEqual({ before: 'Дніпро — ріка. ', marked: 'Київ стоїть', after: ' на Дніпрі.' })
  })

  it('частини разом дають початковий текст', () => {
    const { before, marked, after } = splitHighlight(TEXT, 3, 9)
    expect(before + marked + after).toBe(TEXT)
  })

  it('виділення від початку й до кінця тексту', () => {
    expect(splitHighlight(TEXT, 0, TEXT.length)).toEqual({ before: '', marked: TEXT, after: '' })
  })

  it('кінець за межами тексту обрізається', () => {
    expect(splitHighlight('abcdef', 4, 999)).toEqual({ before: 'abcd', marked: 'ef', after: '' })
  })

  it.each([
    ['порожній діапазон', 3, 3],
    ['початок після кінця', 5, 2],
    ['від\'ємний початок', -1, 4],
    ['початок за межами тексту', 50, 60],
    ['не ціле число', 1.5, 4],
    ['NaN', Number.NaN, 4],
  ])('%s: без виділення', (_name, start, end) => {
    expect(splitHighlight('abcdef', start, end)).toEqual({ before: 'abcdef', marked: '', after: '' })
  })
})

describe('splitHighlight: позиції сервера рахують символи Python (кодові точки)', () => {
  // Емодзі в JS це дві одиниці UTF-16, а в Python один символ: по slice зсув на кожен емодзі
  const QUOTE = '🌊🌊🌊 Вступ про воду.'
  const TEXT = `${QUOTE} Далі йде інший текст.`
  const length = (s: string) => Array.from(s).length // як len() у Python

  it('емодзі на початку цитати: виділяється вся цитата, а не її обрізок', () => {
    const result = splitHighlight(TEXT, 0, length(QUOTE))
    expect(result).toEqual({ before: '', marked: QUOTE, after: ' Далі йде інший текст.' })
  })

  it('емодзі перед цитатою не зсувають її початок', () => {
    const text = `🌊🌊🌊 Вступ. ${QUOTE}`
    const start = length('🌊🌊🌊 Вступ. ')
    const result = splitHighlight(text, start, start + length(QUOTE))
    expect(result).toEqual({ before: '🌊🌊🌊 Вступ. ', marked: QUOTE, after: '' })
  })

  it('емодзі всередині цитати', () => {
    const text = 'Хвиля 🌊 і ще одна 🌊 тут.'
    const start = length('Хвиля ')
    const result = splitHighlight(text, start, start + length('🌊 і ще одна 🌊'))
    expect(result.marked).toBe('🌊 і ще одна 🌊')
    expect(result.after).toBe(' тут.')
  })

  it('кінець за межами тексту обрізається по кодових точках', () => {
    expect(splitHighlight('a🌊b', 1, 99)).toEqual({ before: 'a', marked: '🌊b', after: '' })
  })

  it('початок за межами тексту порівнюється з довжиною в кодових точках', () => {
    // 2 кодові точки, але .length дорівнює 3: start 2 уже за межами
    expect(splitHighlight('a🌊', 2, 3)).toEqual({ before: 'a🌊', marked: '', after: '' })
  })

  it('частини разом дають початковий текст', () => {
    const { before, marked, after } = splitHighlight(TEXT, 2, 9)
    expect(before + marked + after).toBe(TEXT)
  })
})

