import { useRef } from 'react'
import { AuthApiError, AuthClient } from '../auth/api/client'
import { errorMessage, firstFieldMessage } from '../auth/api/errors'

export const bookingClient = new AuthClient()
export const bookingPath = '/api/v1/bookings/'
export const appointmentPath = '/app/appointments'
export type Page<T> = { results: T[]; next: string | null; previous: string | null }

export function bookingError(error: unknown) {
  return error instanceof AuthApiError ? firstFieldMessage(error) ?? errorMessage(error) : errorMessage(error)
}

export function bookingAccessLost(error: unknown) {
  return error instanceof AuthApiError && (
    [401, 403, 404].includes(error.status) || error.code === 'session_changed'
  )
}

export function useBookingCommand() {
  const intent = useRef<{ fingerprint: string; key: string } | undefined>(undefined)
  return async function post<T>(path: string, body: object, revision?: string) {
    const fingerprint = JSON.stringify([path, revision, body])
    if (intent.current?.fingerprint !== fingerprint) {
      intent.current = { fingerprint, key: crypto.randomUUID() }
    }
    const key = intent.current.key
    try {
      const result = await bookingClient.tenantRequest<T>(path, { method: 'POST', body, revision, idempotencyKey: key })
      if (intent.current?.key === key) intent.current = undefined
      return result
    } catch (error) {
      if (error instanceof AuthApiError && error.status >= 400 && error.status < 500 && intent.current?.key === key) {
        intent.current = undefined
      }
      throw error
    }
  }
}

export type Summary = {
  id: string
  staff_profile_id: string
  provider_label: string
  state: 'HELD' | 'CONFIRMED' | 'EXPIRED' | 'CANCELLED'
  phase: 'HELD' | 'UPCOMING' | 'ONGOING' | 'PAST' | 'EXPIRED' | 'CANCELLED'
  starts_at: string
  ends_at: string
  revision: string
  can_recover: boolean
}

export type Appointment = Summary & {
  tenant_id: string
  tenant_label: string
  participant_role: 'CUSTOMER' | 'PROVIDER'
  customer_name?: string
  original_starts_at: string
  total_tomans: string
  price_unit: 'TOMAN'
  deposit_policy: string
  hold_expires_at: string | null
  checkout_supported?: boolean
  has_request_history: boolean
  allowed_actions: string[]
  items: {name: string; description: string; duration_minutes: number; price_tomans: string}[]
}
