import i18next from 'i18next'
import { initReactI18next } from 'react-i18next'
import { applyDirection, getPreference } from './language'
import type { Language } from './language'

type Catalog = Record<string, Record<string, string>>
const translations = import.meta.glob<{ default: Record<string, string> }>('./locales/*/*.json', { eager: true })
const resources = { en: {} as Catalog, fa: {} as Catalog }
for (const [path, module] of Object.entries(translations)) {
  const [, , locale, filename] = path.split('/')
  resources[locale as Language][filename.slice(0, -5)] = module.default
}

export const i18n = i18next.createInstance()
void i18n.use(initReactI18next).init({
  resources,
  lng: getPreference(),
  supportedLngs: ['fa', 'en'],
  fallbackLng: 'en',
  defaultNS: 'common',
  ns: Object.keys(resources.en),
  initAsync: false,
  interpolation: { escapeValue: false },
})

export function language(): Language {
  return i18n.language === 'fa' ? 'fa' : 'en'
}

export function applyLanguage(locale: Language) {
  applyDirection(locale)
  if (language() !== locale) void i18n.changeLanguage(locale)
}

export function tr(key: string, values?: Record<string, string | number>) {
  return i18n.t(key, values ?? {})
}

const feedbackKeys = new Map<string, string>()
for (const catalogs of Object.values(resources)) {
  for (const [namespace, messages] of Object.entries(catalogs)) {
    for (const [key, value] of Object.entries(messages)) {
      if (!value.includes('{{')) feedbackKeys.set(value, namespace + ':' + key)
    }
  }
}

export function feedback(value: string) {
  const key = feedbackKeys.get(value)
  return key ? tr(key) : value
}
