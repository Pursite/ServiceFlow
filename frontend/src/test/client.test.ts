import { afterEach, describe, expect, it } from 'vitest'
import { AuthClient } from '../features/auth/api/client'
import { authAvailability } from '../features/auth/availability'
import { apiError, authenticated, json, mockAuth, receipt } from './mockAuth'

const configuredPhoneAvailability = authAvailability.phoneOtpPublicEnabled
afterEach(() => { authAvailability.phoneOtpPublicEnabled = configuredPhoneAvailability })

describe('Django AuthClient', () => {
  it('keeps CSRF in memory and retries exactly once after Django rejects it', async () => {
    const api = mockAuth()
    api.reply('login/email', apiError(403, 'csrf_failed'))
    api.reply('login/email', json(200, authenticated))
    const client = new AuthClient()
    await client.login('person@example.invalid', 'Example passphrase')
    expect(api.calls.map(({ path }) => path)).toEqual(['csrf', 'login/email', 'csrf', 'login/email'])
    expect(api.operations('login/email').map(({ init }) => init?.headers)).toEqual([
      { Accept: 'application/json', 'Accept-Language': 'en', 'Content-Type': 'application/json', 'X-CSRFToken': 'masked-1' },
      { Accept: 'application/json', 'Accept-Language': 'en', 'Content-Type': 'application/json', 'X-CSRFToken': 'masked-2' },
    ])
    expect(api.calls.every(({ init }) => init?.credentials === 'include')).toBe(true)
  })

  it('does not replay a mutating request with an uncertain outcome', async () => {
    const api = mockAuth()
    api.reply('me/email/ownership/resend', apiError(503, 'security_unavailable'))
    const client = new AuthClient()
    await expect(client.resendEmailOwnership(receipt.challenge_id))
      .rejects.toMatchObject({ status: 503, code: 'security_unavailable' })
    expect(api.operations('me/email/ownership/resend')).toHaveLength(1)
  })

  it('rejects a resend response with the wrong flow ID or success status', async () => {
    authAvailability.phoneOtpPublicEnabled = true
    const api = mockAuth()
    api.reply('phone/resend', json(202, { ...receipt, flow_id: receipt.challenge_id }))
    api.reply('phone/resend', json(200, receipt))
    const client = new AuthClient()
    const contact = { kind: 'phone', phone_number: '+12015550123' } as const
    await expect(client.resend(contact, receipt)).rejects.toMatchObject({ code: 'invalid_response' })
    await expect(client.resend(contact, receipt)).rejects.toMatchObject({ code: 'invalid_response' })
  })

  it('blocks public phone login and signup without blocking recovery requests', async () => {
    authAvailability.phoneOtpPublicEnabled = false
    const api = mockAuth()
    const client = new AuthClient()
    const phone = { kind: 'phone', phone_number: '+12015550123' } as const
    const sms = { channel: 'sms', phone_number: phone.phone_number } as const
    const results = await Promise.allSettled([
      client.startPhone(phone.phone_number),
      client.verify(phone, receipt, '012345'),
      client.resend(phone, receipt),
    ])
    expect(results).toEqual(Array.from({ length: 3 }, () => ({
      status: 'rejected', reason: expect.objectContaining({ code: 'phone_otp_unavailable' }),
    })))
    expect(api.calls).toEqual([])
    api.reply('password/recovery/start', json(202, receipt))
    await expect(client.startRecovery(sms)).resolves.toEqual(receipt)
  })
})
