import { tr } from '../../../i18n'
import { AuthApiError } from './client'
import { registeredError, registeredField } from '../../../i18n/api-errors'
import type { FieldErrors } from './types'

export const invalidCode = () => tr('errors:incorrect_verification_code_please_try_again')
export const expiredCode = () => tr('errors:this_verification_code_has_expired_request_a_new')

export class AnonymousSessionConflict extends AuthApiError {
  constructor() {
    super('forbidden', 403)
  }
}

const clientMessages: Record<string, string> = {
  phone_otp_unavailable: 'auth:currently_unavailable',
  network_error: 'errors:could_not_connect_to_serviceflow_check_your_connection',
  invalid_credentials: 'errors:the_email_or_password_is_incorrect',
  identity_conflict: 'errors:this_contact_could_not_be_used_try_a',
  forbidden: 'errors:this_action_is_unavailable_in_your_current_session',
  invalid_flow: 'errors:this_verification_session_has_ended_start_again_to',
  invalid_challenge: 'errors:this_verification_request_is_no_longer_current_start',
  invalid_proof: 'errors:verification_has_expired_or_was_already_used_start',
  security_unavailable: 'errors:authentication_is_temporarily_unavailable_please_try_again_shortly',
  mutation_pending: 'errors:wait_for_your_current_request_to_finish',
}

export function firstFieldMessage(error: AuthApiError) {
  for (const [field, codes] of Object.entries(error.fields)) {
    if (codes.length) return registeredField(field, codes[0], error.fieldMessages[field]?.[0])
  }
}

export function errorMessage(error: unknown): string {
  const fallback = tr('errors:something_went_wrong_please_try_again')
  if (!(error instanceof AuthApiError)) return fallback
  if (error.status === 503 && error.code === 'request_failed')
    return tr('errors:authentication_is_temporarily_unavailable_please_try_again_shortly')
  const key = Object.hasOwn(clientMessages, error.code) ? clientMessages[error.code] : undefined
  if (key) return tr(key)
  return firstFieldMessage(error) ?? registeredError(error.code, error.wireMessage)
    ?? (error.status === 429 ? registeredError('rate_limited') : undefined) ?? fallback
}

export function formErrors(error: unknown, passwordField?: 'password' | 'new_password'): {
  notice?: string
  fields: FieldErrors
} {
  const fields: FieldErrors = {}
  if (error instanceof AuthApiError) {
    if (passwordField && (error.code === 'weak_password' || error.code === 'password_reuse')) {
      return { fields: { [passwordField]: errorMessage(error) } }
    }
    if (error.code === 'validation_error') {
      for (const [field, codes] of Object.entries(error.fields)) {
        if (field !== 'non_field_errors' && codes.length)
          fields[field] = registeredField(field, codes[0], error.fieldMessages[field]?.[0])
      }
      return Object.keys(fields).length ? { fields } : { fields, notice: tr('errors:check_the_submitted_fields') }
    }
  }
  return { fields, notice: errorMessage(error) }
}
