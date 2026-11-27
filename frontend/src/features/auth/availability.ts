import type { VerificationContact } from './api/types'

export const authAvailability = {
  phoneOtpPublicEnabled: false,
}

export const phoneOtpUnavailableMessage = 'Currently unavailable'

export function isPhoneOtpContact(contact: VerificationContact) {
  return contact.kind === 'phone' || (contact.kind === 'recovery' && contact.contact.channel === 'sms')
}
