import { language } from './index'

export function formatLocale() {
  return language() === 'fa' ? 'fa-IR-u-ca-gregory' : 'en'
}

export function formatDate(value: string) {
  return new Intl.DateTimeFormat(formatLocale(), { dateStyle: 'medium', calendar: 'gregory' }).format(new Date(value))
}

export function formatCount(value: number) {
  return new Intl.NumberFormat(formatLocale()).format(value)
}

export function formatList(values: string[]) {
  return new Intl.ListFormat(formatLocale()).format(values)
}

export function formatAmount(value: string) {
  if (!/^\d+(?:\.\d+)?$/.test(value)) return value
  const [whole, fraction] = value.split('.')
  const formatter = new Intl.NumberFormat(formatLocale())
  const digits = new Intl.NumberFormat(formatLocale(), { useGrouping: false })
  const decimal = formatter.formatToParts(1.2).find((part) => part.type === 'decimal')?.value ?? '.'
  return formatter.format(BigInt(whole)) + (fraction ? decimal + [...fraction].map((digit) => digits.format(Number(digit))).join('') : '')
}
