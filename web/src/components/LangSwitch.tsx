import { useSyncExternalStore } from 'react'
import { langStore } from '../i18n/lang'
import type { Lang } from '../i18n/messages'

const OPTIONS: { lang: Lang; label: string }[] = [
  { lang: 'uk', label: 'UK' },
  { lang: 'en', label: 'EN' },
]

/** Перемикач мови інтерфейсу. Назва групи двомовна: її читають до того, як мову вибрано. */
export function LangSwitch() {
  const current = useSyncExternalStore(langStore.subscribe, langStore.get)
  return (
    <div className="lang-switch" role="group" aria-label="Мова / Language">
      {OPTIONS.map(({ lang, label }) => (
        <button
          key={lang}
          type="button"
          lang={lang}
          aria-pressed={current === lang}
          onClick={() => langStore.set(lang)}
        >
          {label}
        </button>
      ))}
    </div>
  )
}
