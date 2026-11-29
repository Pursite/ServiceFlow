import { language, tr } from './index'
import registry from './api-messages.json'

type Entries = Record<string, string>

function entry(entries: Entries, key: string) {
  return Object.hasOwn(entries, key) ? entries[key] : undefined
}

export function registeredError(code: string, wireMessage?: string) {
  return translateKnown('variants', wireMessage) ?? entry(registry[language()].messages, code)
}

function translateKnown(group: 'variants' | 'fields' | 'messages', value?: string) {
  if (!value) return undefined
  for (const messages of [registry.en[group], registry.fa[group]]) {
    const key = Object.keys(messages).find((candidate) => entry(messages, candidate) === value)
    if (key) return entry(registry[language()][group], key)
  }
}

export function registeredField(field: string, code: string, wireMessage?: string) {
  const fields = registry[language()].fields
  return translateKnown('variants', wireMessage) ??
    entry(fields, field + '.' + code) ?? entry(fields, code) ?? fields.invalid
}

export function apiFeedback(value: string) {
  for (const group of ['variants', 'fields', 'messages'] as const) {
    const localized = translateKnown(group, value)
    if (localized) return localized
  }
  if (value === 'The request failed.') return tr('errors:something_went_wrong_please_try_again')
  return value
}
