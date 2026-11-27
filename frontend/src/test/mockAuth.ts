import { vi } from 'vitest'
import type { AuthSession } from '../features/auth/api/types'

export const receipt = {
  flow_id: 'ae490563-9e9e-4951-b9f2-2149965368a4',
  challenge_id: '68e5aeb1-e888-47f0-8fbe-b134b2407705',
  expires_in: 300,
}
export const replacement = { ...receipt, challenge_id: 'aa297f6e-ff9f-4951-b4f2-2149965368a4' }
export const proof = { proof: 'a'.repeat(43), expires_in: 300 }
export const anonymous = { state: 'anonymous', profile_complete: null } as const
export const authenticated = { state: 'authenticated', profile_complete: false } as const

export function json(status: number, body: unknown, headers?: HeadersInit) {
  return new Response(status === 204 ? null : JSON.stringify(body), { status, headers })
}

export function apiError(status: number, code: string, headers?: HeadersInit) {
  return json(status, { error: { code, message: 'Internal response copy' } }, headers)
}

type Exchange = { path: string; init?: RequestInit; body?: unknown }
type Reply = (call: Exchange) => Response | Promise<Response>

export function mockAuth() {
  const replies = new Map<string, Reply[]>()
  const calls: Exchange[] = []
  let session: AuthSession = anonymous
  let csrf = 0

  vi.stubGlobal('fetch', vi.fn(async (path: string, init?: RequestInit) => {
    if (!path.startsWith('/api/v1/account/') || !path.endsWith('/')) throw new Error('Unexpected route ' + path)
    const call = {
      path: path.slice('/api/v1/account/'.length, -1).replace(/^auth\//, ''),
      init,
      body: typeof init?.body === 'string' ? JSON.parse(init.body) as unknown : undefined,
    }
    calls.push(call)
    const reply = replies.get(call.path)?.shift()
    if (reply) return reply(call)
    if (call.path === 'password/recovery/options') return json(200, { email_available: true, phone_available: false })
    if (call.path === 'session') return json(200, session)
    if (call.path === 'csrf') return json(200, { csrf_token: 'masked-' + ++csrf })
    throw new Error('Unexpected operation ' + call.path)
  }))

  return {
    calls,
    setSession(value: AuthSession) { session = value },
    reply(path: string, response: Reply | Response) {
      const queue = replies.get(path) ?? []
      queue.push(typeof response === 'function' ? response : () => response)
      replies.set(path, queue)
    },
    operations(path: string) { return calls.filter((call) => call.path === path) },
  }
}
