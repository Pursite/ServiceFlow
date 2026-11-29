import { tr } from '../../i18n'
import { parsePhoneNumberFromString } from 'libphonenumber-js/min'
import type { CountryCode } from 'libphonenumber-js/min'
import type { FieldErrors } from './api/types'


export function checkEmail(email: string) {
  if (!email) return tr('auth:enter_your_email_address_2')
  // Django canonicalizes international domain names before validating them.
  if (email.length > 254 || !/^[^\s]+@[^\s@]+$/.test(email)) return tr('auth:enter_a_valid_email_address')
}

export function checkPasswords(password: string, confirmation: string, field: 'password' | 'new_password'): FieldErrors {
  const errors: FieldErrors = {}
  const length = Array.from(password).length
  if (!password) errors[field] = tr('auth:enter_a_password')
  else if (length < 15) errors[field] = tr('auth:password_must_be_at_least_15_characters')
  else if (length > 128) errors[field] = tr('auth:password_must_be_at_most_128_characters')
  if (!confirmation) errors.confirm_password = tr('auth:confirm_your_password')
  else if (password !== confirmation) errors.confirm_password = tr('auth:passwords_do_not_match')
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
