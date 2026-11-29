import { formatLocale } from '../../../i18n/format'
import { useEffect, useReducer } from 'react'

export function useCountdown(deadline: number) {
  const [, tick] = useReducer((count: number) => count + 1, 0)
  const seconds = Math.max(0, Math.ceil((deadline - Date.now()) / 1000))

  useEffect(() => {
    if (!seconds) return
    const timer = window.setTimeout(tick, Math.max(20, deadline - Date.now() - (seconds - 1) * 1000))
    return () => window.clearTimeout(timer)
  }, [deadline, seconds])

  return seconds
}

export function countdownLabel(seconds: number) {
  const minutes = Math.floor(seconds / 60)
  const digits = new Intl.NumberFormat(formatLocale(), { minimumIntegerDigits: 2, useGrouping: false })
  return digits.format(minutes) + ':' + digits.format(seconds % 60)
}
