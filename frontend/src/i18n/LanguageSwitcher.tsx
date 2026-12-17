import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { applyLanguage, language, preloadLanguage, tr } from './index'
import { getPreference, savePreference } from './language'
import type { Language } from './language'
import '../../../backend/static/serviceflow/language-selector.css'

const options = [
  { locale: 'fa', direction: 'rtl', label: 'فارسی' },
  { locale: 'en', direction: 'ltr', label: 'English' },
] as const

export function FloatingLanguageSwitcher() {
  return <div className="site-language"><LanguageSwitcher /></div>
}

export function LanguageSwitcher() {
  useTranslation()
  const selector = useRef<HTMLDetailsElement>(null)
  const trigger = useRef<HTMLElement>(null)
  const [error, setError] = useState(false)
  const [loading, setLoading] = useState(false)
  const active = language()
  const current = options.find((option) => option.locale === active)!

  useEffect(() => {
    const sync = () => { void applyLanguage(getPreference()).catch(() => setError(true)) }
    const closeOutside = (event: MouseEvent) => {
      const element = selector.current
      if (element?.open && event.target instanceof Node && !element.contains(event.target)) element.open = false
    }
    window.addEventListener('focus', sync)
    window.addEventListener('pageshow', sync)
    document.addEventListener('click', closeOutside)
    return () => {
      window.removeEventListener('focus', sync)
      window.removeEventListener('pageshow', sync)
      document.removeEventListener('click', closeOutside)
    }
  }, [])

  function close() {
    if (selector.current) selector.current.open = false
    trigger.current?.focus()
  }

  async function choose(locale: Language) {
    setLoading(true)
    setError(false)
    try {
      await preloadLanguage(locale)
      if (!savePreference(locale)) { setError(true); return }
      await applyLanguage(locale)
      close()
    } catch {
      setError(true)
    } finally {
      setLoading(false)
    }
  }

  return <details ref={selector} className="language-selector" onKeyDown={(event) => {
    if (event.key !== 'Escape' || !selector.current?.open) return
    event.stopPropagation()
    close()
  }}>
    <summary ref={trigger} aria-label={`${tr('common:language')} · ${current.label}`}>
      <svg aria-hidden="true" viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" strokeWidth="1.55">
        <circle cx="12" cy="12" r="9" />
        <ellipse cx="12" cy="12" rx="4" ry="9" />
        <path d="M3 12h18" />
      </svg>
      <span>{current.label}</span>
      <svg className="language-chevron" aria-hidden="true" viewBox="0 0 12 12" width="10" height="10" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round">
        <path d="m3 5 3 3 3-3" />
      </svg>
    </summary>
    <div className="language-selector-options">
      <ul>{options.map(({ locale, label, direction }) => <li key={locale}>
        <button type="button" lang={locale} dir={direction} aria-current={active === locale || undefined} disabled={loading} onClick={() => void choose(locale)}>{label}</button>
      </li>)}</ul>
      {error && <p role="alert">{tr('common:language_save_failed')}</p>}
    </div>
  </details>
}
