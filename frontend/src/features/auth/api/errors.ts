import { AuthApiError } from './client'
import { phoneOtpUnavailableMessage } from '../availability'
import type { FieldErrors } from './types'

export const invalidCode = 'Incorrect verification code. Please try again.'
export const expiredCode = 'This verification code has expired. Request a new code.'

export class AnonymousSessionConflict extends AuthApiError {
  constructor() {
    super('forbidden', 403)
  }
}

const fieldMessages: Record<string, string> = {
  email: 'Enter a valid email address.',
  phone_number: 'Enter a valid international phone number.',
  password: 'Enter a password between 15 and 128 characters.',
  new_password: 'Enter a password between 15 and 128 characters.',
  confirm_password: 'Enter the same password again.',
  code: 'Enter the six-digit verification code.',
  current_password: 'Enter your current password.',
}

const messages: Record<string, string> = {
  phone_otp_unavailable: phoneOtpUnavailableMessage,
  invalid_credentials: 'The email or password is incorrect.',
  invalid_proof: 'Verification has expired or was already used. Start again.',
  email_verification_unavailable: 'This email cannot be verified for recovery.',
  password_state_conflict: 'This operation requires an account password.',
  invalid_otp: invalidCode,
  invalid_flow: 'This verification session has ended. Start again to request a new code.',
  invalid_challenge: 'This verification request is no longer current. Start again to request a new code.',
  identity_conflict: 'This contact could not be used. Try a different contact or sign in.',
  session_changed: 'Your session changed. Please try again.',
  authentication_required: 'Sign in to continue.',
  csrf_failed: 'The request could not be verified. Refresh this page and try again.',
  forbidden: 'This action is unavailable in your current session.',
  rate_limited: 'Too many requests. Please wait before trying again.',
  network_error: 'Could not connect to ServiceFlow. Check your connection and try again.',
  security_unavailable: 'Authentication is temporarily unavailable. Please try again shortly.',
  weak_password: 'Choose a stronger password. Avoid common or entirely numeric passwords and personal information.',
  password_reuse: 'Choose a password different from your current password.',
  mutation_pending: 'Wait for your current request to finish.',
}

export const fallbackError = 'Something went wrong. Please try again.'

export function errorMessage(error: unknown): string {
  if (!(error instanceof AuthApiError)) return fallbackError
  if (error.status >= 500) return messages.security_unavailable
  if (error.status === 429) return messages.rate_limited
  return Object.hasOwn(messages, error.code) ? messages[error.code] : fallbackError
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
        if (!Object.hasOwn(fieldMessages, field)) continue
        fields[field] = field === 'confirm_password' && codes.includes('password_mismatch')
          ? 'Passwords do not match.'
          : fieldMessages[field]
      }
      return Object.keys(fields).length ? { fields } : { fields, notice: 'Check the submitted fields.' }
    }
  }
  return { fields, notice: errorMessage(error) }
}
