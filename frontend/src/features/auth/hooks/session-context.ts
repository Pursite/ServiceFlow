import { createContext, useContext } from 'react'
import type { AuthClient } from '../api/client'
import type { AuthSession } from '../api/types'

export type SessionEffect = 'authenticate' | 'anonymous' | 'fresh-anonymous'

export type SessionContextValue = {
  session?: AuthSession
  sessionError?: { cause: unknown }
  busy: boolean
  isBusy: () => boolean
  refreshSession: () => Promise<void>
  mutate: <T>(action: (client: AuthClient) => Promise<T>, effect?: SessionEffect) => Promise<T>
}

export const SessionContext = createContext<SessionContextValue | undefined>(undefined)

export function useSession() {
  const service = useContext(SessionContext)
  if (!service) throw new Error('SessionProvider is missing')
  return service
}
