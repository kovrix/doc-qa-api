import { useSyncExternalStore } from 'react'
import { allMessages, type Lang, type Messages } from './messages'

const KEY = 'ui_lang'

function isLang(value: unknown): value is Lang {
  return value === 'uk' || value === 'en'
}

/**
 * Яка мова спершу: те, що людина вибрала сама, а якщо не вибирала, то мова браузера. Українська
 * лише для українських браузерів, решта отримує англійську.
 */
export function detectLang(stored: string | null, browserLanguages: readonly string[]): Lang {
  if (isLang(stored)) return stored
  return browserLanguages.some((tag) => tag.toLowerCase().startsWith('uk')) ? 'uk' : 'en'
}

/** Звернення до сховища під захистом: у приватному режимі браузер кидає виняток (див. accessCode). */
function attempt<T>(action: (storage: Storage) => T): T | null {
  try {
    return typeof localStorage === 'undefined' ? null : action(localStorage)
  } catch {
    return null
  }
}

function browserLanguages(): readonly string[] {
  if (typeof navigator === 'undefined') return []
  return navigator.languages?.length > 0 ? navigator.languages : [navigator.language]
}

/** Мова сторінки для читачів екрана й заголовок вкладки, щоб вони не лишались чужою мовою. */
function applyToDocument(lang: Lang): void {
  if (typeof document === 'undefined') return
  document.documentElement.lang = lang
  document.title = allMessages[lang].appName
}

let current: Lang = detectLang(
  attempt((storage) => storage.getItem(KEY)),
  browserLanguages(),
)
applyToDocument(current)

const listeners = new Set<() => void>()

/** Зовнішній стор для useSyncExternalStore: мова одна на всю сторінку й переживає перезавантаження. */
export const langStore = {
  get: (): Lang => current,

  set(next: Lang): void {
    if (next === current) return
    current = next
    attempt((storage) => storage.setItem(KEY, next))
    applyToDocument(next)
    listeners.forEach((listener) => listener())
  },

  subscribe(listener: () => void): () => void {
    listeners.add(listener)
    return () => listeners.delete(listener)
  },
}

/** Тексти поточної мови. Компонент, що показує текст, бере їх звідси й сам оновлюється при зміні. */
export function useMessages(): Messages {
  return allMessages[useSyncExternalStore(langStore.subscribe, langStore.get)]
}
