import type { Messages } from '../i18n/messages'

/** «15 грудня 2026» / «15 December 2026» для дати зі сервера (ISO 8601). Некоректну повертає як є. */
export function formatDate(iso: string, m: Messages): string {
  const date = new Date(iso)
  return Number.isNaN(date.getTime())
    ? iso
    : date.toLocaleDateString(m.locale, { day: 'numeric', month: 'long', year: 'numeric' })
}

/**
 * Час очікування людською мовою: «45 с», «2 хв 5 с», «14 год 3 хв». Секунди відкидаємо там, де
 * вони вже не важливі (від години).
 */
export function formatWait(seconds: number, m: Messages): string {
  const total = Math.max(0, Math.ceil(seconds))
  if (total < 60) return m.wait.seconds(total)
  if (total < 3600) {
    const minutes = Math.floor(total / 60)
    const rest = total % 60
    return rest === 0 ? m.wait.minutes(minutes) : m.wait.minutesSeconds(minutes, rest)
  }
  const hours = Math.floor(total / 3600)
  const minutes = Math.floor((total % 3600) / 60)
  return minutes === 0 ? m.wait.hours(hours) : m.wait.hoursMinutes(hours, minutes)
}
