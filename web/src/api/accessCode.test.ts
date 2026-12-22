import { afterEach, describe, expect, it, vi } from 'vitest'

/** Сховище-підміна для sessionStorage (у Node його нема). */
function fakeStorage(initial: Record<string, string> = {}) {
  const data = new Map(Object.entries(initial))
  return {
    data,
    getItem: (key: string) => data.get(key) ?? null,
    setItem: (key: string, value: string) => void data.set(key, value),
    removeItem: (key: string) => void data.delete(key),
  }
}

afterEach(() => {
  vi.resetModules()
})

describe('codeStore', () => {
  it('без sessionStorage працює з пам\'яті', async () => {
    const { codeStore } = await import('./accessCode')
    expect(codeStore.get()).toBeNull()
    codeStore.set('abc')
    expect(codeStore.get()).toBe('abc')
    codeStore.clear()
    expect(codeStore.get()).toBeNull()
  })

  it('пише код у sessionStorage і стирає його звідти', async () => {
    const storage = fakeStorage()
    vi.stubGlobal('sessionStorage', storage)
    const { codeStore } = await import('./accessCode')

    codeStore.set('abc')
    expect(storage.data.get('access_code')).toBe('abc')
    codeStore.clear()
    expect(storage.data.has('access_code')).toBe(false)
  })

  it('після перезавантаження сторінки бере код зі sessionStorage', async () => {
    vi.stubGlobal('sessionStorage', fakeStorage({ access_code: 'saved' }))
    const { codeStore } = await import('./accessCode')
    expect(codeStore.get()).toBe('saved')
  })

  it('заборонений доступ до сховища (приватний режим) не ламає застосунок', async () => {
    vi.stubGlobal('sessionStorage', {
      getItem: () => {
        throw new DOMException('denied', 'SecurityError')
      },
    })
    const { codeStore } = await import('./accessCode')
    expect(codeStore.get()).toBeNull()
  })

  it('якщо запис у сховище кидає виняток (переповнене), код усе одно лишається в пам\'яті', async () => {
    vi.stubGlobal('sessionStorage', {
      getItem: () => null,
      setItem: () => {
        throw new DOMException('full', 'QuotaExceededError')
      },
      removeItem: () => {
        throw new DOMException('denied', 'SecurityError')
      },
    })
    const { codeStore } = await import('./accessCode')

    expect(() => codeStore.set('abc')).not.toThrow()
    expect(codeStore.get()).toBe('abc')
    expect(() => codeStore.clear()).not.toThrow()
    expect(codeStore.get()).toBeNull()
  })
})
