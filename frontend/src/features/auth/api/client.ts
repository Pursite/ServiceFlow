import type { AuthSession, FlowReceipt, RecoveryContact, VerificationContact } from './types'
import { authAvailability, isPhoneOtpContact } from '../availability'

const authPrefix = '/api/v1/account/auth/'
const uuid = /^[\da-f]{8}(?:-[\da-f]{4}){3}-[\da-f]{12}$/i

function object(value: unknown): Record<string, unknown> | undefined {
  return value && typeof value === 'object' && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : undefined
}

function retryAfter(value: string | null) {
  if (value === null) return undefined
  if (/^\d+$/.test(value)) return Number(value)
  const date = Date.parse(value)
  return Number.isFinite(date) ? Math.max(0, Math.ceil((date - Date.now()) / 1000)) : undefined
}

export class AuthApiError extends Error {
  constructor(
    readonly code: string,
    readonly status = 0,
    readonly retryAfter?: number,
    readonly fields: Record<string, string[]> = {},
  ) {
    super(code)
  }
}

function requirePhoneOtp(forPhone: boolean) {
  if (forPhone && !authAvailability.phoneOtpPublicEnabled) {
    throw new AuthApiError('phone_otp_unavailable')
  }
}

function readError(response: Response, body: unknown) {
  const error = object(object(body)?.error)
  const fields: Record<string, string[]> = Object.create(null)
  for (const [field, issues] of Object.entries(object(error?.fields) ?? {})) {
    if (Array.isArray(issues)) {
      fields[field] = issues.flatMap((issue: unknown) => {
        const code = object(issue)?.code
        return typeof code === 'string' ? [code] : []
      })
    }
  }
  return new AuthApiError(
    typeof error?.code === 'string' ? error.code : 'request_failed',
    response.status,
    retryAfter(response.headers.get('Retry-After')),
    fields,
  )
}

function flowReceipt(value: unknown, flowId?: string): FlowReceipt {
  const { flow_id, challenge_id, expires_in } = object(value) ?? {}
  if (
    typeof flow_id !== 'string' || !uuid.test(flow_id) ||
    typeof challenge_id !== 'string' || !uuid.test(challenge_id) ||
    (flowId !== undefined && flowId !== flow_id) ||
    typeof expires_in !== 'number' || !Number.isInteger(expires_in) || expires_in < 0
  ) {
    throw new AuthApiError('invalid_response')
  }
  return { flow_id, challenge_id, expires_in }
}

function verificationRequest(flow: VerificationContact) {
  switch (flow.kind) {
    case 'registration':
      return { path: 'email', body: { email: flow.email } }
    case 'phone':
      return { path: 'phone', body: { phone_number: flow.phone_number } }
    case 'recovery':
      return { path: 'password/recovery', body: flow.contact }
  }
}

export class AuthClient {
  private csrfToken?: string

  private async request(path: string, expected: number, post?: object): Promise<unknown> {
    let response: Response
    try {
      response = await fetch(authPrefix + path + '/', {
        method: post === undefined ? 'GET' : 'POST',
        credentials: 'include',
        cache: 'no-store',
        redirect: 'error',
        headers: post === undefined
          ? { Accept: 'application/json' }
          : {
              Accept: 'application/json',
              'Content-Type': 'application/json',
              'X-CSRFToken': this.csrfToken ?? '',
            },
        body: post === undefined ? undefined : JSON.stringify(post),
      })
    } catch {
      throw new AuthApiError('network_error')
    }
    const body: unknown = response.status === 204 ? undefined : await response.json().catch(() => undefined)
    if (!response.ok) throw readError(response, body)
    if (response.status !== expected) throw new AuthApiError('invalid_response')
    return body
  }

  clearCsrf() {
    this.csrfToken = undefined
  }

  async refreshCsrf() {
    this.clearCsrf()
    const token = object(await this.request('csrf', 200))?.csrf_token
    if (typeof token !== 'string' || !token) throw new AuthApiError('invalid_response')
    this.csrfToken = token
  }

  private async post(path: string, expected: number, body: object, retryAfterCsrfRejection = true) {
    if (!this.csrfToken) await this.refreshCsrf()
    try {
      return await this.request(path, expected, body)
    } catch (error) {
      // A CSRF rejection occurs before Django invokes the operation.
      if (!(error instanceof AuthApiError) || error.status !== 403 || error.code !== 'csrf_failed') {
        throw error
      }
      if (!retryAfterCsrfRejection) {
        this.clearCsrf()
        throw error
      }
      await this.refreshCsrf()
      return this.request(path, expected, body)
    }
  }

  async session(): Promise<AuthSession> {
    const { state, profile_complete } = object(await this.request('session', 200)) ?? {}
    if (state === 'anonymous' && profile_complete === null) return { state, profile_complete }
    if (state === 'authenticated' && typeof profile_complete === 'boolean') return { state, profile_complete }
    throw new AuthApiError('invalid_response')
  }

  async login(email: string, password: string) {
    await this.post('login/email', 200, { email, password })
  }

  async register(email: string, password: string, confirm_password: string) {
    const body = { email, password, confirm_password, locale: 'en' }
    return flowReceipt(await this.post('register/email', 202, body, false))
  }

  async startPhone(phone_number: string) {
    requirePhoneOtp(true)
    return flowReceipt(await this.post('phone/start', 202, { phone_number, locale: 'en' }))
  }

  async startRecovery(contact: RecoveryContact) {
    requirePhoneOtp(contact.channel === 'sms')
    return flowReceipt(await this.post('password/recovery/start', 202, { ...contact, locale: 'en' }))
  }

  async verify(flow: Exclude<VerificationContact, { kind: 'recovery' }>, receipt: FlowReceipt, code: string) {
    requirePhoneOtp(isPhoneOtpContact(flow))
    const { path, body } = verificationRequest(flow)
    const { flow_id, challenge_id } = receipt
    await this.post(path + '/verify', 200, { ...body, flow_id, challenge_id, code })
  }

  async resetPassword(contact: RecoveryContact, receipt: FlowReceipt, code: string, new_password: string, confirm_password: string) {
    requirePhoneOtp(contact.channel === 'sms')
    const { flow_id, challenge_id } = receipt
    await this.post('password/recovery/verify', 204, {
      ...contact, flow_id, challenge_id, code, new_password, confirm_password,
    })
  }

  async resend(flow: VerificationContact, receipt: FlowReceipt) {
    requirePhoneOtp(isPhoneOtpContact(flow))
    const { path, body } = verificationRequest(flow)
    const { flow_id, challenge_id } = receipt
    return flowReceipt(await this.post(path + '/resend', 202, { ...body, flow_id, challenge_id }), flow_id)
  }

  async logout() {
    await this.post('logout', 204, {})
  }
}
