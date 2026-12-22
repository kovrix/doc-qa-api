import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { accessStore, CODE_REJECTED } from './access'
import { codeStore } from './accessCode'
import { request } from './client'

beforeEach(() => {
  codeStore.clear()
  accessStore.unlock()
})

afterEach(() => {
  codeStore.clear()
  accessStore.unlock()
})

describe('accessStore', () => {
  it('спершу не заблоковано', () => {
    expect(accessStore.get()).toEqual({ locked: false, notice: null })
  })

  it('lock без коду: просто потрібен код, без докору', () => {
    accessStore.lock(false)
    expect(accessStore.get()).toEqual({ locked: true, notice: null })
  })

  it('lock після відхиленого коду: з поясненням, і код стирається', () => {
    codeStore.set('wrong')
    accessStore.lock(true)
    expect(accessStore.get()).toEqual({ locked: true, notice: CODE_REJECTED })
    expect(codeStore.get()).toBeNull()
  })

  it('«Вийти» (lock) стирає код', () => {
    codeStore.set('abc')
    accessStore.lock(false)
    expect(codeStore.get()).toBeNull()
  })

  it('unlock знімає блокування й пояснення', () => {
    accessStore.lock(true)
    accessStore.unlock()
    expect(accessStore.get()).toEqual({ locked: false, notice: null })
  })

  it('повідомляє підписникам про зміни й дозволяє відписатись', () => {
    const listener = vi.fn()
    const unsubscribe = accessStore.subscribe(listener)
    accessStore.lock(false)
    accessStore.unlock()
    expect(listener).toHaveBeenCalledTimes(2)

    unsubscribe()
    accessStore.lock(false)
    expect(listener).toHaveBeenCalledTimes(2)
  })
})

describe('401 від API веде на екран коду', () => {
  function respond(status: number) {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('{"detail":"x"}', { status })))
  }

  it('запит без коду: екран коду без докору', async () => {
    respond(401)
    await request('/documents').catch(() => undefined)
    expect(accessStore.get()).toEqual({ locked: true, notice: null })
  })

  it('запит зі старим кодом: екран коду з поясненням', async () => {
    codeStore.set('old')
    respond(401)
    await request('/documents').catch(() => undefined)
    expect(accessStore.get()).toEqual({ locked: true, notice: CODE_REJECTED })
  })

  it('інші статуси екрана коду не викликають', async () => {
    respond(429)
    await request('/documents').catch(() => undefined)
    respond(500)
    await request('/documents').catch(() => undefined)
    expect(accessStore.get().locked).toBe(false)
  })
})
