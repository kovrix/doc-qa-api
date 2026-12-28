import { describe, expect, it } from 'vitest'
import { ApiError } from '../api/client'
import type { FieldError } from '../api/types'
import { describeError, describeStreamError, toErrorView } from './describeError'
import { uk } from '../i18n/messages'

function validation(...errors: Partial<FieldError>[]): ApiError {
  return new ApiError(
    422,
    errors.map((e) => ({ type: 'string_too_short', loc: ['body', 'title'], msg: '', ...e })),
  )
}

describe('describeError', () => {
  it('не ApiError це загальне повідомлення', () => {
    expect(describeError(new Error('boom'), uk)).toBe('Щось пішло не так. Спробуйте ще раз.')
  })

  it.each([
    [0, "Немає зв'язку"],
    [404, 'Такого документа вже немає'],
    [413, 'Текст завеликий'],
    [502, 'Документ не збережено'],
    [503, 'перевантажений'],
    [500, 'Помилка на сервері'],
  ])('статус %s', (status, fragment) => {
    expect(describeError(new ApiError(status), uk)).toContain(fragment)
  })

  it('невідомий 4xx додає код', () => {
    expect(describeError(new ApiError(418), uk)).toContain('(код 418)')
  })

  it('422 без деталей просить перевірити дані', () => {
    expect(describeError(new ApiError(422), uk)).toBe('Перевірте введені дані.')
  })

  it('422: порожнє поле називає по-людськи', () => {
    const error = validation({ type: 'string_too_short', loc: ['body', 'question'], ctx: { min_length: 1 } })
    expect(describeError(error, uk)).toBe('Поле «Питання» не може бути порожнім.')
  })

  it('422: надто довге поле каже межу', () => {
    const error = validation({ type: 'string_too_long', loc: ['body', 'title'], ctx: { max_length: 200 } })
    expect(describeError(error, uk)).toBe('Поле «Назва» занадто довге (максимум 200).')
  })

  it('422: текст із самих пробілів (value_error) теж зрозумілий', () => {
    const error = validation({ type: 'value_error', loc: ['body', 'text'] })
    expect(describeError(error, uk)).toBe('Поле «Текст» не може бути порожнім.')
  })

  it('422: відсутнє поле', () => {
    expect(describeError(validation({ type: 'missing', loc: ['body', 'text'] }), uk)).toBe(
      "Поле «Текст»: обов'язкове.",
    )
  })

  it('422: невідоме поле й тип не ламають повідомлення', () => {
    const error = validation({ type: 'int_parsing', loc: ['body', 'other'] })
    expect(describeError(error, uk)).toBe('Значення: некоректне значення.')
  })

  it('422: бере першу з кількох помилок', () => {
    const error = validation({ loc: ['body', 'title'], ctx: { min_length: 1 } }, { loc: ['body', 'text'] })
    expect(describeError(error, uk)).toContain('«Назва»')
  })
})

describe('describeStreamError', () => {
  it.each([
    ['llm_rate_limited', 'перевантажена'],
    ['llm_refused', 'відмовилась'],
    ['llm_truncated', 'обірвалась'],
    ['llm_invalid_output', 'непридатному'],
    ['llm_unavailable', 'недоступна'],
    ['internal_error', 'помилка'],
  ])('код %s', (code, fragment) => {
    expect(describeStreamError(code, 'english text', uk)).toContain(fragment)
  })

  it('невідомий код: текст сервера, а якщо його нема, загальне повідомлення', () => {
    expect(describeStreamError('new_code', 'Something new', uk)).toBe('Something new')
    expect(describeStreamError('new_code', '', uk)).toBe('Щось пішло не так. Спробуйте ще раз.')
  })
})

describe('401 і 429', () => {
  it('401: код не підійшов або потрібен', () => {
    expect(describeError(new ApiError(401), uk)).toBe('Код доступу не підійшов або відсутній.')
  })

  it('429 від ліміту за адресою: скільки чекати бере з Retry-After', () => {
    const view = toErrorView(new ApiError(429, 'x', 42, 'rate_limited'), uk)
    expect(view).toEqual({ message: 'Забагато запитів з вашої адреси.', retryAfter: 42 })
  })

  it('429 від денної стелі каже про весь сервіс', () => {
    const view = toErrorView(new ApiError(429, 'x', 50400, 'daily_limit'), uk)
    expect(view.message).toBe('Денний ліміт питань для всього сервісу вичерпано.')
    expect(view.retryAfter).toBe(50400)
  })

  it('429 без Retry-After чекає хвилину', () => {
    expect(toErrorView(new ApiError(429), uk).retryAfter).toBe(60)
  })

  it('429 без коду причини це звичайний ліміт за адресою', () => {
    expect(toErrorView(new ApiError(429, null, 10), uk).message).toBe('Забагато запитів з вашої адреси.')
  })

  it('інші помилки без часу очікування', () => {
    expect(toErrorView(new ApiError(404), uk).retryAfter).toBeNull()
    expect(toErrorView(new Error('x'), uk).retryAfter).toBeNull()
  })

  it('describeError віддає лише текст і для 429', () => {
    expect(describeError(new ApiError(429, null, 10, 'rate_limited'), uk)).toBe('Забагато запитів з вашої адреси.')
  })
})

