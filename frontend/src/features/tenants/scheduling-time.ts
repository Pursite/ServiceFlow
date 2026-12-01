import { formatLocale } from '../../i18n/format'

export const tehran = 'Asia/Tehran'
const wallFormat = new Intl.DateTimeFormat('en-CA', {
  timeZone: tehran, calendar: 'gregory', numberingSystem: 'latn', hourCycle: 'h23',
  year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit',
})

export function tehranWall(instant: Date) {
  const parts = Object.fromEntries(wallFormat.formatToParts(instant).map(({ type, value }) => [type, value]))
  return `${parts.year}-${parts.month}-${parts.day}T${parts.hour}:${parts.minute}`
}

export function tehranToday() {
  return tehranWall(new Date()).slice(0, 10)
}

export function addDays(day: string, count: number) {
  const value = new Date(day + 'T00:00:00Z')
  value.setUTCDate(value.getUTCDate() + count)
  return value.toISOString().slice(0, 10)
}

export function utcFromWall(wall: string, useLater: boolean) {
  const literal = Date.parse(wall + ':00Z')
  if (!Number.isFinite(literal)) return undefined
  const options = new Set<number>()
  for (const days of [-1, 0, 1]) {
    const sample = literal + days * 86_400_000
    const offset = Date.parse(tehranWall(new Date(sample)) + ':00Z') - sample
    const candidate = literal - offset
    if (tehranWall(new Date(candidate)) === wall) options.add(candidate)
  }
  const values = [...options].sort((a, b) => a - b)
  const value = useLater ? values.at(-1) : values[0]
  return value === undefined ? undefined : new Date(value).toISOString().replace('.000Z', 'Z')
}

export function formatTehran(value: string) {
  return new Intl.DateTimeFormat(formatLocale(), {
    timeZone: tehran, dateStyle: 'medium', timeStyle: 'short',
  }).format(new Date(value))
}
