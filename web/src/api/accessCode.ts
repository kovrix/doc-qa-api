/**
 * Код доступу до API: його вводить людина на екрані, а не вшито в збірку.
 *
 * Усе, що потрапляє у фронтенд через VITE_..., лежить у JS-файлах і видно кожному, хто відкрив
 * сайт, тож код там був би не захистом, а підказкою.
 *
 * Код тримаємо в sessionStorage: він живе лише у вкладці й зникає разом із нею. Це НЕ захист від
 * XSS: скрипт, що потрапив на сторінку, читає sessionStorage так само, як localStorage.
 */

const KEY = 'access_code'

/**
 * Усі звернення до сховища під захистом: у приватному режимі чи при переповненні браузер
 * кидає виняток не лише на доступі до `sessionStorage`, а й на getItem/setItem. Застосунок без
 * сховища працює далі (код живе в пам'яті, а після перезавантаження доведеться ввести його знову).
 */
function attempt<T>(action: (storage: Storage) => T): T | null {
  try {
    return typeof sessionStorage === 'undefined' ? null : action(sessionStorage)
  } catch {
    return null
  }
}

// Кеш у пам'яті: працює і там, де сховища нема (тести в Node)
let code: string | null = attempt((storage) => storage.getItem(KEY))

export const codeStore = {
  get(): string | null {
    return code
  },
  set(value: string): void {
    code = value
    attempt((storage) => storage.setItem(KEY, value))
  },
  clear(): void {
    code = null
    attempt((storage) => storage.removeItem(KEY))
  },
}
