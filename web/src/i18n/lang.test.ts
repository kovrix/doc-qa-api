import { afterEach, describe, expect, it, vi } from 'vitest'
import { detectLang, langStore } from './lang'

describe('detectLang', () => {
  it('вибір людини сильніший за мову браузера', () => {
    expect(detectLang('en', ['uk-UA'])).toBe('en')
    expect(detectLang('uk', ['en-US'])).toBe('uk')
  })

  it('без вибору: українська лише для українського браузера', () => {
    expect(detectLang(null, ['uk-UA', 'en'])).toBe('uk')
    expect(detectLang(null, ['en-US'])).toBe('en')
    expect(detectLang(null, ['de-DE', 'pl'])).toBe('en')
    expect(detectLang(null, [])).toBe('en')
  })

  it('регістр у позначці мови не важливий', () => {
    expect(detectLang(null, ['UK'])).toBe('uk')
  })

  it('невідоме збережене значення ігнорується', () => {
    expect(detectLang('fr', ['uk'])).toBe('uk')
    expect(detectLang('', ['en'])).toBe('en')
  })
})

describe('langStore', () => {
  const original = langStore.get()
  afterEach(() => {
    vi.unstubAllGlobals()
    langStore.set(original)
  })

  it('set змінює мову й повідомляє підписників, а повторне те саме значення нічого не шле', () => {
    const other = original === 'uk' ? 'en' : 'uk'
    const listener = vi.fn()
    const unsubscribe = langStore.subscribe(listener)

    langStore.set(other)
    expect(langStore.get()).toBe(other)
    expect(listener).toHaveBeenCalledTimes(1)

    langStore.set(other)
    expect(listener).toHaveBeenCalledTimes(1)

    unsubscribe()
    langStore.set(original)
    expect(listener).toHaveBeenCalledTimes(1)
  })

  it('вибір зберігається у localStorage', () => {
    const setItem = vi.fn()
    vi.stubGlobal('localStorage', { getItem: () => null, setItem, removeItem: () => undefined })
    langStore.set(original === 'uk' ? 'en' : 'uk')
    expect(setItem).toHaveBeenCalledWith('ui_lang', original === 'uk' ? 'en' : 'uk')
  })

  it('сховище, що кидає виняток (приватний режим), мову не ламає', () => {
    vi.stubGlobal('localStorage', {
      getItem: () => {
        throw new Error('blocked')
      },
      setItem: () => {
        throw new Error('blocked')
      },
    })
    const other = original === 'uk' ? 'en' : 'uk'
    expect(() => langStore.set(other)).not.toThrow()
    expect(langStore.get()).toBe(other)
  })
})
