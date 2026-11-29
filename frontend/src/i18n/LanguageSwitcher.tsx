import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { applyLanguage, language, tr } from './index'
import { getPreference, savePreference } from './language'

export function LanguageSwitcher() {
  useTranslation()
  const [error, setError] = useState(false)

  useEffect(() => {
    const sync = () => applyLanguage(getPreference())
    window.addEventListener('focus', sync)
    window.addEventListener('pageshow', sync)
    return () => {
      window.removeEventListener('focus', sync)
      window.removeEventListener('pageshow', sync)
    }
  }, [])

  return <div className="language-switcher" role="group" aria-label={tr('common:language')}>
    <button type="button" lang="fa" dir="rtl" aria-pressed={language() === 'fa'} onClick={() => {
      const saved = savePreference('fa')
      setError(!saved)
      if (saved) applyLanguage('fa')
    }}>فارسی</button>
    <button type="button" lang="en" dir="ltr" aria-pressed={language() === 'en'} onClick={() => {
      const saved = savePreference('en')
      setError(!saved)
      if (saved) applyLanguage('en')
    }}>English</button>
    {error && <span role="alert">{tr('common:language_save_failed')}</span>}
  </div>
}
