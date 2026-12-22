import { describe, expect, it } from 'vitest'
import { currentStatus, describeProgress, pluralUk } from './progress'

describe('pluralUk', () => {
  it.each([
    [0, 'фрагментів'],
    [1, 'фрагмент'],
    [2, 'фрагменти'],
    [4, 'фрагменти'],
    [5, 'фрагментів'],
    [11, 'фрагментів'],
    [12, 'фрагментів'],
    [14, 'фрагментів'],
    [21, 'фрагмент'],
    [22, 'фрагменти'],
    [101, 'фрагмент'],
    [111, 'фрагментів'],
  ])('%i → %s', (n, expected) => {
    expect(pluralUk(n, 'фрагмент', 'фрагменти', 'фрагментів')).toBe(expected)
  })
})

describe('describeProgress', () => {
  it('крок моделі', () => {
    expect(describeProgress({ kind: 'step', step: 2, maxSteps: 4 })).toBe(
      'Модель думає (крок 2 із 4)',
    )
  })

  it('пошук із результатами показує запит і кількість', () => {
    expect(describeProgress({ kind: 'search', query: 'довжина Дніпра', hits: 3 })).toBe(
      'Шукаю: «довжина Дніпра», знайдено 3 фрагменти',
    )
  })

  it('пошук без результатів', () => {
    expect(describeProgress({ kind: 'search', query: 'Марс', hits: 0 })).toBe(
      'Шукаю: «Марс», нічого не знайдено',
    )
  })

  it('відхилена чернетка', () => {
    expect(describeProgress({ kind: 'rejected', problems: ['x'] })).toContain('перевірку')
  })
})

describe('currentStatus', () => {
  it('до першої події запит лише надіслано', () => {
    expect(currentStatus([])).toBe('Запит надіслано')
  })

  it('далі показує останній пункт', () => {
    expect(
      currentStatus([
        { kind: 'step', step: 1, maxSteps: 4 },
        { kind: 'search', query: 'q', hits: 1 },
      ]),
    ).toBe('Шукаю: «q», знайдено 1 фрагмент')
  })
})
