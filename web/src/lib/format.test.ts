import { describe, expect, it } from 'vitest'
import { formatWait } from './format'
import { uk } from '../i18n/messages'

describe('formatWait', () => {
  it.each([
    [0, '0 с'],
    [1, '1 с'],
    [45, '45 с'],
    [60, '1 хв'],
    [61, '1 хв 1 с'],
    [125, '2 хв 5 с'],
    [3599, '59 хв 59 с'],
    [3600, '1 год'],
    [3660, '1 год 1 хв'],
    [50400, '14 год'],
    [50401, '14 год'],
    [52980, '14 год 43 хв'],
  ])('%i с → %s', (seconds, expected) => {
    expect(formatWait(seconds, uk)).toBe(expected)
  })

  it('дробові секунди округлює вгору, від\'ємні вважає нулем', () => {
    expect(formatWait(0.2, uk)).toBe('1 с')
    expect(formatWait(-5, uk)).toBe('0 с')
  })
})
