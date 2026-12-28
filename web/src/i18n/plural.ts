/** Слово в потрібній формі для числа: 1 фрагмент, 2 фрагменти, 5 фрагментів, 11 фрагментів. */
export function pluralUk(n: number, one: string, few: string, many: string): string {
  const mod10 = n % 10
  const mod100 = n % 100
  if (mod10 === 1 && mod100 !== 11) return one
  if (mod10 >= 2 && mod10 <= 4 && (mod100 < 12 || mod100 > 14)) return few
  return many
}

/** Англійська: лише однина й множина (0 chunks, 1 chunk, 2 chunks). */
export function pluralEn(n: number, one: string, other: string): string {
  return n === 1 ? one : other
}
