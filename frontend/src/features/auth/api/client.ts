import { language } from '../../../i18n'
import type { AccountProfile, AuthSession, FlowReceipt, ProofReceipt, QueuedReceipt, RecoveryContact, RecoveryOptions, VerificationContact } from './types'
import { authAvailability } from '../availability'

const accountPrefix = '/api/v1/account/'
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
    readonly wireMessage?: string,
    readonly fieldMessages: Record<string, string[]> = {},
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
  const messages: Record<string, string[]> = Object.create(null)
  for (const [field, issues] of Object.entries(object(error?.fields) ?? {})) {
    if (Array.isArray(issues)) {
      const valid = issues.map(object).filter((issue) => typeof issue?.code === 'string')
      fields[field] = valid.map((issue) => issue!.code as string)
      messages[field] = valid.map((issue) => typeof issue!.message === 'string' ? issue!.message : '')
    }
  }
  return new AuthApiError(
    typeof error?.code === 'string' ? error.code : 'request_failed',
    response.status,
    retryAfter(response.headers.get('Retry-After')),
    fields,
    typeof error?.message === 'string' ? error.message : undefined,
    messages,
  )
}

function queuedReceipt(value: unknown): QueuedReceipt {
  const { challenge_id, expires_in } = object(value) ?? {}
  if (
    typeof challenge_id !== 'string' || !uuid.test(challenge_id) ||
    typeof expires_in !== 'number' || !Number.isInteger(expires_in) || expires_in < 0
  ) throw new AuthApiError('invalid_response')
  return { challenge_id, expires_in }
}

function flowReceipt(value: unknown, flowId?: string): FlowReceipt {
  const { flow_id } = object(value) ?? {}
  if (typeof flow_id !== 'string' || !uuid.test(flow_id) || (flowId !== undefined && flowId !== flow_id)) {
    throw new AuthApiError('invalid_response')
  }
  return { ...queuedReceipt(value), flow_id }
}

function proofReceipt(value: unknown): ProofReceipt {
  const { proof, expires_in } = object(value) ?? {}
  if (typeof proof !== 'string' || !/^[A-Za-z0-9_-]{43}$/.test(proof) ||
    typeof expires_in !== 'number' || !Number.isInteger(expires_in) || expires_in <= 0) {
    throw new AuthApiError('invalid_response')
  }
  return { proof, expires_in }
}

function accountProfile(value: unknown): AccountProfile {
  const { email, phone_number, has_verified_email, has_verified_phone, has_usable_password } = object(value) ?? {}
  if ((email !== null && typeof email !== 'string') ||
    (phone_number !== null && typeof phone_number !== 'string') ||
    typeof has_verified_email !== 'boolean' || typeof has_verified_phone !== 'boolean' ||
    typeof has_usable_password !== 'boolean') throw new AuthApiError('invalid_response')
  return { email, phone_number, has_verified_email, has_verified_phone, has_usable_password }
}

function verificationRequest(flow: VerificationContact) {
  switch (flow.kind) {
    case 'phone':
      return { path: 'auth/phone', body: { phone_number: flow.phone_number } }
    case 'recovery':
      return { path: 'auth/password/recovery', body: flow.contact }
  }
}

export class AuthClient {
  private csrfToken?: string

  private async request(path: string, expected: number, post?: object): Promise<unknown> {
    let response: Response
    const locale = language()
    try {
      response = await fetch(accountPrefix + path + '/', {
        method: post === undefined ? 'GET' : 'POST',
        credentials: 'include',
        cache: 'no-store',
        redirect: 'error',
        headers: post === undefined
          ? { Accept: 'application/json', 'Accept-Language': locale }
          : {
              Accept: 'application/json',
              'Accept-Language': locale,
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
    const token = object(await this.request('auth/csrf', 200))?.csrf_token
    if (typeof token !== 'string' || !token) throw new AuthApiError('invalid_response')
    this.csrfToken = token
  }

  async tenantRequest<T>(path: string, options: {
    method?: 'POST' | 'PATCH' | 'PUT' | 'DELETE'
    body?: object
    revision?: number | string
    idempotencyKey?: string
    assignmentRevision?: number
    investigationContext?: string
    signal?: AbortSignal
  } = {}): Promise<T> {
    const url = new URL(path, window.location.origin)
    const tenant = url.pathname.startsWith('/api/v1/tenants/')
    const bookingId = '[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}'
    const appointmentRoute = new RegExp(
      `^/api/v1/bookings/(?:me/(?:customer|provider)/|${bookingId}/(?:(?:release|cancel|checkout)/|change-requests/(?:${bookingId}/(?:decision|withdraw)/)?)?)$`,
      'i',
    )
    const booking = appointmentRoute.test(url.pathname)
    const payments = new RegExp(
      `^/api/v1/payments/(?:me/(?:top-ups/)?|${bookingId}/(?:retry/)?)$`, 'i',
    ).test(url.pathname)
    const wallet = !options.method && /^\/api\/v1\/wallets\/me\/(?:transactions\/|compensations\/|notices\/)?$/.test(url.pathname)
    const ticketMessages = new RegExp(`^/api/v1/tickets/${bookingId}/messages/$`, 'i').test(url.pathname)
    const ticketNotice = /^\/api\/v1\/tickets\/me\/unread\/$/.test(url.pathname)
      || new RegExp(`^/api/v1/tickets/${bookingId}/acknowledge/$`, 'i').test(url.pathname)
    const privileged = /^\/api\/v1\/(backoffice\/owner|support)\/[a-z0-9/-]+\/$/.test(url.pathname)
    const investigation = new RegExp(`^/api/v1/support/tickets/${bookingId}/investigation/tenant(?:/records/[a-z-]+)?/$`, 'i').test(url.pathname)
    if (options.investigationContext && !investigation) throw new AuthApiError('invalid_request')
    const tickets = options.method === 'POST'
      ? url.pathname === '/api/v1/tickets/' || ticketMessages
      : !options.method && (ticketMessages || new RegExp(`^/api/v1/tickets/(?:me|${bookingId})/$`, 'i').test(url.pathname))
    const reports = !options.method && /^\/api\/v1\/reports\/me\/(customer|provider)\/(history\/)?$/.test(url.pathname)
    const accountSettings = ['/api/v1/account/me/owner-identity/', '/api/v1/locations/me/'].includes(url.pathname)
    if (url.origin !== window.location.origin || (!tenant && !booking && !payments && !wallet && !tickets && !ticketNotice && !privileged && !reports && !accountSettings && (
      options.method || !/^\/api\/v1\/(catalog|locations)\//.test(url.pathname)
    ))) throw new AuthApiError('invalid_request')

    const locale = language()
    const send = async () => {
      const headers: Record<string, string> = { Accept: 'application/json', 'Accept-Language': locale }
      if (options.method) headers['X-CSRFToken'] = this.csrfToken ?? ''
      if (options.revision !== undefined) headers['If-Match'] = '"' + options.revision + '"'
      if (options.idempotencyKey) headers['Idempotency-Key'] = options.idempotencyKey
      if (options.assignmentRevision !== undefined) headers['If-Assignment-Match'] = '"' + options.assignmentRevision + '"'
      if (options.investigationContext) headers['X-Investigation-Context'] = options.investigationContext
      const multipart = options.body instanceof FormData
      if (options.body && !multipart) headers['Content-Type'] = 'application/json'
      let response: Response
      try {
        response = await fetch(url.pathname + url.search, {
          credentials: 'include', cache: 'no-store', redirect: 'error', headers, signal: options.signal,
          method: options.method ?? 'GET',
          body: multipart ? options.body as FormData : options.body === undefined ? undefined : JSON.stringify(options.body),
        })
      } catch {
        throw new AuthApiError('network_error')
      }
      const body: unknown = response.status === 204 ? undefined : await response.json().catch(() => undefined)
      if (!response.ok) throw readError(response, body)
      return body as T
    }
    if (options.method && !this.csrfToken) await this.refreshCsrf()
    try {
      return await send()
    } catch (error) {
      if (!options.method || !(error instanceof AuthApiError) || error.code !== 'csrf_failed') throw error
      await this.refreshCsrf()
      return send()
    }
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
    const { state, profile_complete } = object(await this.request('auth/session', 200)) ?? {}
    if (state === 'anonymous' && profile_complete === null) return { state, profile_complete }
    if (state === 'authenticated' && typeof profile_complete === 'boolean') return { state, profile_complete }
    throw new AuthApiError('invalid_response')
  }

  async login(email: string, password: string) {
    await this.post('auth/login/email', 200, { email, password })
  }

  async register(email: string, password: string, confirm_password: string) {
    await this.post('auth/register/email', 201, { email, password, confirm_password }, false)
  }

  async startPhone(phone_number: string) {
    requirePhoneOtp(true)
    return flowReceipt(await this.post('auth/phone/start', 202, { phone_number, locale: language() }))
  }

  async startRecovery(contact: RecoveryContact) {
    return flowReceipt(await this.post('auth/password/recovery/start', 202, { ...contact, locale: language() }))
  }

  async verify(flow: Exclude<VerificationContact, { kind: 'recovery' }>, receipt: FlowReceipt, code: string) {
    requirePhoneOtp(true)
    const { flow_id, challenge_id } = receipt
    await this.post('auth/phone/verify', 200, { phone_number: flow.phone_number, flow_id, challenge_id, code })
  }

  async recoveryOptions(): Promise<RecoveryOptions> {
    const { email_available, phone_available } = object(await this.request('auth/password/recovery/options', 200)) ?? {}
    if (typeof email_available !== 'boolean' || typeof phone_available !== 'boolean') {
      throw new AuthApiError('invalid_response')
    }
    return { email_available, phone_available }
  }

  async verifyRecovery(contact: RecoveryContact, receipt: FlowReceipt, code: string) {
    const { flow_id, challenge_id } = receipt
    return proofReceipt(await this.post('auth/password/recovery/verify', 200, {
      ...contact, flow_id, challenge_id, code,
    }))
  }

  async resetPassword(channel: RecoveryContact['channel'], flow_id: string, proof: string, new_password: string, confirm_password: string) {
    await this.post('auth/password/recovery/complete', 204, {
      channel, flow_id, proof, new_password, confirm_password,
    })
  }

  async profile() {
    return accountProfile(await this.request('me', 200))
  }

  async changeEmail(email: string, current_password: string) {
    return accountProfile(await this.post('me/email/change', 200, { email, current_password }))
  }

  async changePassword(current_password: string, new_password: string, confirm_password: string) {
    await this.post('me/password/change', 204, { current_password, new_password, confirm_password })
  }

  async startEmailOwnership(current_password: string) {
    return queuedReceipt(await this.post('me/email/ownership/start', 202, { current_password, locale: language() }))
  }

  async resendEmailOwnership(challenge_id: string) {
    return queuedReceipt(await this.post('me/email/ownership/resend', 202, { challenge_id }))
  }

  async verifyEmailOwnership(challenge_id: string, code: string) {
    return accountProfile(await this.post('me/email/ownership/verify', 200, { challenge_id, code }))
  }

  async startFirstPassword() {
    return queuedReceipt(await this.post('me/reauth/phone/start', 202, { purpose: 'set_password', locale: language() }))
  }

  async resendFirstPassword(challenge_id: string) {
    return queuedReceipt(await this.post('me/reauth/phone/resend', 202, { purpose: 'set_password', challenge_id }))
  }

  async verifyFirstPassword(challenge_id: string, code: string) {
    return proofReceipt(await this.post('me/reauth/phone/verify', 200, { purpose: 'set_password', challenge_id, code }))
  }

  async setPassword(proof: string, new_password: string, confirm_password: string) {
    await this.post('me/password/set', 204, { proof, new_password, confirm_password })
  }

  async resend(flow: VerificationContact, receipt: FlowReceipt) {
    requirePhoneOtp(flow.kind === 'phone')
    const { path, body } = verificationRequest(flow)
    const { flow_id, challenge_id } = receipt
    return flowReceipt(await this.post(path + '/resend', 202, { ...body, flow_id, challenge_id }), flow_id)
  }

  async logout() {
    await this.post('auth/logout', 204, {})
  }
}
