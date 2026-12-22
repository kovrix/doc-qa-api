/** Що показуємо, поки модель працює: «шукаю: …» та інші кроки. Чисті функції. */

export type ProgressItem =
  | { kind: 'step'; step: number; maxSteps: number }
  | { kind: 'search'; query: string; hits: number }
  | { kind: 'rejected'; problems: string[] }

/** Слово в потрібній формі для числа: 1 фрагмент, 2 фрагменти, 5 фрагментів, 11 фрагментів. */
export function pluralUk(n: number, one: string, few: string, many: string): string {
  const mod10 = n % 10
  const mod100 = n % 100
  if (mod10 === 1 && mod100 !== 11) return one
  if (mod10 >= 2 && mod10 <= 4 && (mod100 < 12 || mod100 > 14)) return few
  return many
}

export function describeProgress(item: ProgressItem): string {
  switch (item.kind) {
    case 'step':
      return `Модель думає (крок ${item.step} із ${item.maxSteps})`
    case 'search': {
      const found =
        item.hits === 0
          ? 'нічого не знайдено'
          : `знайдено ${item.hits} ${pluralUk(item.hits, 'фрагмент', 'фрагменти', 'фрагментів')}`
      return `Шукаю: «${item.query}», ${found}`
    }
    case 'rejected':
      return 'Цитати не пройшли перевірку, модель пробує ще раз'
  }
}

/** Поточний стан одним рядком: останній пункт. До першої події це «Запит надіслано». */
export function currentStatus(progress: readonly ProgressItem[]): string {
  const last = progress[progress.length - 1]
  return last === undefined ? 'Запит надіслано' : describeProgress(last)
}
