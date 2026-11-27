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
  return String(minutes).padStart(2, '0') + ':' + String(seconds % 60).padStart(2, '0')
}
