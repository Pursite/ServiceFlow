import { language } from './index'

export function formatLocale() {
  return language() === 'fa' ? 'fa-IR-u-ca-gregory' : 'en'
}

export function formatDate(value: string) {
  return new Intl.DateTimeFormat(formatLocale(), { dateStyle: 'medium', calendar: 'gregory' }).format(new Date(value))
}

export function formatCount(value: number | bigint) {
  return new Intl.NumberFormat(formatLocale()).format(value)
}

export function formatList(values: string[]) {
  return new Intl.ListFormat(formatLocale()).format(values)
}
