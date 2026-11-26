import { useCallback, useEffect, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { AuthApiError, AuthClient } from '../api/client'
import { AnonymousSessionConflict, errorMessage } from '../api/errors'
import type { AuthSession } from '../api/types'
import { SessionContext } from './session-context'
import type { SessionEffect } from './session-context'

export function SessionProvider({ children }: { children: ReactNode }) {
  const [client] = useState(() => new AuthClient())
  const [session, setSession] = useState<AuthSession>()
  const [sessionError, setSessionError] = useState<string>()
  const [busy, setBusy] = useState(false)
  const locked = useRef(false)

  const refreshSession = useCallback(async () => {
    if (locked.current) return
    locked.current = true
    setBusy(true)
    setSessionError(undefined)
    try {
      setSession(await client.session())
    } catch (error) {
      setSession(undefined)
      setSessionError(errorMessage(error))
    } finally {
      locked.current = false
      setBusy(false)
    }
  }, [client])

  useEffect(() => {
    void refreshSession()
  }, [refreshSession])

  async function mutate<T>(action: (api: AuthClient) => Promise<T>, effect?: SessionEffect) {
    if (locked.current) throw new AuthApiError('mutation_pending')
    locked.current = true
    setBusy(true)
    try {
      let result: T
      try {
        result = await action(client)
      } catch (error) {
        if (error instanceof AuthApiError && (
          error.status >= 500 || error.code === 'network_error' || error.code === 'invalid_response' ||
          error.code === 'session_changed' || error.code === 'authentication_required' || error.code === 'forbidden'
        )) {
          // An uncertain mutation may have changed the session. Reconcile without replaying it.
          client.clearCsrf()
          const checked = await client.session().catch(() => undefined)
          if (checked) setSession(checked)
          if (error.status === 403 && error.code === 'forbidden' && checked?.state === 'anonymous') {
            throw new AnonymousSessionConflict()
          }
        }
        throw error
      }
      if (effect) {
        // Login, logout and recovery can rotate cookies even when the browser stays anonymous.
        if (effect === 'fresh-anonymous') await client.refreshCsrf()
        else await client.refreshCsrf().catch(() => undefined)
        let confirmed: AuthSession
        try {
          confirmed = await client.session()
        } catch (error) {
          if (effect !== 'fresh-anonymous') {
            setSession(undefined)
            setSessionError(errorMessage(error))
          }
          throw error
        }
        setSession(confirmed)
        const expected = effect === 'authenticate' ? 'authenticated' : 'anonymous'
        if (confirmed.state !== expected) throw new AuthApiError('session_changed', 409)
      }
      return result
    } finally {
      locked.current = false
      setBusy(false)
    }
  }

  return (
    <SessionContext.Provider value={{ session, sessionError, busy, isBusy: () => locked.current, refreshSession, mutate }}>
      {children}
    </SessionContext.Provider>
  )
}
