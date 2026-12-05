import { useCallback, useEffect, useRef, useState } from 'react'
import { AuthApiError } from '../auth/api/client'
import { isDenied, message } from './api'

export function useRefresh<T>(
  load: (signal: AbortSignal) => Promise<T>,
  onDenied: () => void,
  cadence = 0,
) {
  const [loaded, setLoaded] = useState<{ load: typeof load; value: T }>()
  const [error, setError] = useState('')
  const retry = useRef<() => void>(() => undefined)
  const cancel = useRef<() => void>(() => undefined)
  const refresh = useCallback(() => retry.current(), [])
  const suspend = useCallback(() => cancel.current(), [])

  useEffect(() => {
    let running: AbortController | undefined
    let timer: number | undefined
    let failures = 0
    let notBefore = 0
    let disposed = false
    let paused = false
    function schedule(delay: number) {
      window.clearTimeout(timer)
      if (cadence && !disposed && !paused && document.visibilityState !== 'hidden') {
        timer = window.setTimeout(start, delay)
      }
    }
    function start() {
      if (disposed || paused || running || document.visibilityState === 'hidden') return
      if (Date.now() < notBefore) {
        schedule(notBefore - Date.now())
        return
      }
      window.clearTimeout(timer)
      const controller = new AbortController()
      running = controller
      void load(controller.signal).then(result => {
        if (controller.signal.aborted) return
        setLoaded({ load, value: result })
        setError('')
        failures = 0
        notBefore = 0
      }).catch((failure: unknown) => {
        if (controller.signal.aborted) return
        if (isDenied(failure)) {
          setLoaded(undefined)
          disposed = true
          onDenied()
          return
        }
        if (failure instanceof AuthApiError && failure.status === 404) setLoaded(undefined)
        setError(message(failure))
        failures += 1
        const wait = failure instanceof AuthApiError ? failure.retryAfter : undefined
        notBefore = Date.now() + (wait === undefined ? Math.min(120_000, (cadence || 15_000) * 2 ** failures) : wait * 1000)
      }).finally(() => {
        if (running !== controller) return
        running = undefined
        schedule(Math.max(cadence, notBefore - Date.now()))
      })
    }
    function visibility() {
      if (document.visibilityState === 'hidden') {
        window.clearTimeout(timer)
        running?.abort()
        running = undefined
      } else {
        start()
      }
    }
    retry.current = () => { paused = false; start() }
    cancel.current = () => {
      paused = true
      window.clearTimeout(timer)
      running?.abort()
      running = undefined
    }
    document.addEventListener('visibilitychange', visibility)
    window.addEventListener('focus', start)
    start()
    return () => {
      disposed = true
      cancel.current()
      document.removeEventListener('visibilitychange', visibility)
      window.removeEventListener('focus', start)
    }
  }, [cadence, load, onDenied])
  return { data: loaded?.load === load ? loaded.value : undefined, error, refresh, suspend }
}
