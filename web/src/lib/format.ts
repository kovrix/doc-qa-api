/** «15 грудня 2026» для дати зі сервера (ISO 8601). Некоректну дату повертає як є. */
export function formatDate(iso: string): string {
  const date = new Date(iso)
  return Number.isNaN(date.getTime())
    ? iso
    : date.toLocaleDateString('uk-UA', { day: 'numeric', month: 'long', year: 'numeric' })
}
