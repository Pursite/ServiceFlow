import i18next from 'i18next'
import { initReactI18next } from 'react-i18next'
import { applyDirection, getPreference } from './language'
import type { Language } from './language'

type Catalog = Record<string, Record<string, string>>
const localeImports = {
  en: () => import('./locales/en'),
  fa: () => import('./locales/fa'),
}
const resources: Partial<Record<Language, Catalog>> = {}
const feedbackKeys = new Map<string, string>()
const loading = new Map<Language, Promise<Catalog>>()

export function preloadLanguage(locale: Language) {
  const available = resources[locale]
  if (available) return Promise.resolve(available)
  const pending = loading.get(locale)
  if (pending) return pending
  const request = localeImports[locale]().then(({ default: catalog }) => {
    resources[locale] = catalog
    for (const [namespace, messages] of Object.entries(catalog)) {
      for (const [key, value] of Object.entries(messages)) {
        if (!value.includes('{{')) feedbackKeys.set(value, namespace + ':' + key)
      }
      if (i18n.isInitialized) i18n.addResourceBundle(locale, namespace, messages)
    }
    return catalog
  }).finally(() => loading.delete(locale))
  loading.set(locale, request)
  return request
}

export const i18n = i18next.createInstance()
const initial = getPreference()
export const translationsReady = preloadLanguage(initial).then(loaded => i18n.use(initReactI18next).init({
  resources,
  lng: initial,
  supportedLngs: ['fa', 'en'],
  fallbackLng: 'en',
  defaultNS: 'common',
  ns: Object.keys(loaded),
  initAsync: false,
  interpolation: { escapeValue: false },
}))

export function language(): Language {
  return i18n.language === 'fa' ? 'fa' : 'en'
}

let languageRequest = 0

export async function applyLanguage(locale: Language) {
  const request = ++languageRequest
  if (!resources[locale]) await preloadLanguage(locale)
  if (!i18n.isInitialized) await translationsReady
  if (request !== languageRequest) return
  applyDirection(locale)
  if (language() !== locale) await i18n.changeLanguage(locale)
}

export function tr(key: string, values?: Record<string, string | number>) {
  return i18n.t(key, values ?? {})
}

export function feedback(value: string) {
  const key = feedbackKeys.get(value)
  return key ? tr(key) : value
}
