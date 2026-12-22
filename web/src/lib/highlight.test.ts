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
