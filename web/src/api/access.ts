import { codeStore } from './accessCode'
import { setUnauthorizedHandler } from './client'

/**
 * Чи заблоковано застосунок екраном коду доступу.
 *
 * Це зовнішній стор, підключений на рівні модуля, а не стан React: ефекти дочірніх компонентів
 * виконуються раніше за ефекти батька, тож обробник 401, зареєстрований в useEffect компонента
 * App, пропустив би найперший запит документів. App лише читає стор через useSyncExternalStore.
 */
export interface AccessState {
  readonly locked: boolean
  /**
   * Чому повернули на екран коду (код не підійшов чи застарів). null: просто потрібен код.
   * Це ключ, а не текст: текст береться з повідомлень поточної мови там, де його показують.
   */
  readonly notice: typeof CODE_REJECTED | null
}

export const CODE_REJECTED = 'code_rejected'

let state: AccessState = { locked: false, notice: null }
const listeners = new Set<() => void>()

function set(next: AccessState): void {
  state = next
  listeners.forEach((listener) => listener())
}

export const accessStore = {
  get: (): AccessState => state,

  subscribe(listener: () => void): () => void {
    listeners.add(listener)
    return () => listeners.delete(listener)
  },

  /** hadCode: запит ішов із кодом, і сервер його відхилив. Без коду це просто «потрібен код». */
  lock(hadCode: boolean): void {
    codeStore.clear() // відхилений код не лишаємо
    set({ locked: true, notice: hadCode ? CODE_REJECTED : null })
  },

  unlock(): void {
    set({ locked: false, notice: null })
  },
}

// Будь-який 401 від API веде на екран коду, з якого б місця він не прийшов
setUnauthorizedHandler((hadCode) => accessStore.lock(hadCode))
