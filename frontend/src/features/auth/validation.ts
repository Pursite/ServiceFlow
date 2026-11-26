import { parsePhoneNumberFromString } from 'libphonenumber-js/min'
import type { CountryCode } from 'libphonenumber-js/min'
import type { FieldErrors } from './api/types'

export const passwordHint = 'Use 15–128 characters. Avoid common or entirely numeric passwords and personal information.'

export function checkEmail(email: string) {
  if (!email) return 'Enter your email address.'
  // Django canonicalizes international domain names before validating them.
  if (email.length > 254 || !/^[^\s]+@[^\s@]+$/.test(email)) return 'Enter a valid email address.'
}

export function checkPasswords(password: string, confirmation: string, field: 'password' | 'new_password'): FieldErrors {
  const errors: FieldErrors = {}
  const length = Array.from(password).length
  if (!password) errors[field] = 'Enter a password.'
  else if (length < 15) errors[field] = 'Password must be at least 15 characters.'
  else if (length > 128) errors[field] = 'Password must be at most 128 characters.'
  if (!confirmation) errors.confirm_password = 'Confirm your password.'
  else if (password !== confirmation) errors.confirm_password = 'Passwords do not match.'
  return errors
}

export function internationalPhone(value: string, country: CountryCode) {
  const parsed = parsePhoneNumberFromString(value, { defaultCountry: country, extract: false })
  return parsed?.isPossible() && !parsed.ext ? parsed.number : undefined
}

export function maskPhone(value: string) {
  const number = parsePhoneNumberFromString(value)
  const callingCode = number ? '+' + number.countryCallingCode + ' ' : ''
  const national = number?.nationalNumber ?? value
  const visible = Math.min(4, national.length - 1)
  return callingCode + '•'.repeat(Math.min(6, national.length - visible)) + national.slice(-visible)
}
