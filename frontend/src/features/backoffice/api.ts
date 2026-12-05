import { AuthApiError, AuthClient } from '../auth/api/client'
import { errorMessage } from '../auth/api/errors'
import { tr } from '../../i18n'

export const ownerRoot = '/api/v1/backoffice/owner/'
export const supportRoot = '/api/v1/support/'
export const api = new AuthClient()
export const t = (key: string) => tr('backoffice:' + key)
export type Role = 'SITE_OWNER' | 'PLATFORM_SUPPORT'
export type Session = { role: Role; account_id: number; expires_at: string; capabilities: string[] }
export type Row = Record<string, unknown>
export type Page<T = Row> = {
  results: T[]
  next: string | null
  previous?: string | null
  acknowledgment?: string
  evaluated_at?: string
}
export const endpoint = (role: Role) => role === 'SITE_OWNER' ? ownerRoot : supportRoot
export const workspace = (role: Role) => role === 'SITE_OWNER' ? '/backoffice/owner' : '/backoffice/support'
export const routeRole = (role: string): Role => role === 'owner' ? 'SITE_OWNER' : 'PLATFORM_SUPPORT'
export function isDenied(error: unknown) {
  return error instanceof AuthApiError && (error.status === 401 || (error.status === 403 && !["invalid_credentials", "csrf_failed"].includes(error.code)))
}
export function message(error: unknown) {
  if (error instanceof AuthApiError && error.code === 'invalid_credentials') return t('invalid_credentials')
  if (error instanceof AuthApiError && error.code === 'owner_code_reused') return t('code_used')
  return errorMessage(error)
}
export function pageURL(path: string, cursor: string) {
  const url = new URL(path, window.location.origin)
  url.searchParams.set('cursor', cursor)
  return url.pathname + url.search
}
