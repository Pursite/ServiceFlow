import { act, fireEvent, render, renderHook, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { describe, expect, it, vi } from 'vitest'
import { AppRouter } from '../app/AppRouter'
import { applyLanguage } from '../i18n'
import { useRefresh } from '../features/backoffice/useRefresh'
import { Records } from '../features/backoffice/widgets'
import { AuthApiError } from '../features/auth/api/client'
import { anonymous, apiError, authenticated, json } from './mockAuth'

const id = '12345678-0000-4000-8000-000000000001'
const support = '/api/v1/support/'
const owner = '/api/v1/backoffice/owner/'
const expires_at = new Date(Date.now() + 15 * 60_000).toISOString()

function renderAt(path: string) {
  return render(<MemoryRouter initialEntries={[path]}><AppRouter /></MemoryRouter>)
}

describe('Backoffice', () => {
  it('confirms the original assignment change and rejects its stale revision after a refresh', async () => {
    const member = owner + 'support-members/2/'
    let updated = false
    const fetchWorkspace = vi.fn(async (path: string, init?: RequestInit) => {
      if (path === '/api/v1/account/auth/session/') return json(200, anonymous)
      if (path === '/api/v1/account/auth/csrf/') return json(200, { csrf_token: 'masked' })
      if (path === owner + 'session/') return json(200, { role: 'SITE_OWNER', expires_at, capabilities: ['management'] })
      if (path === member) return json(200, {
        status: 'ACTIVE', revision: 1, accepting_tickets: !updated, preference_revision: updated ? 4 : 3,
      })
      if (path === member + 'availability/') {
        const revision = new Headers(init?.headers).get('If-Match')
        return revision === '"4"' ? json(200, {}) : apiError(412, 'stale_revision')
      }
      throw new Error('Unexpected request: ' + path)
    })
    vi.stubGlobal('fetch', fetchWorkspace)
    renderAt('/backoffice/owner/support-members/2')

    fireEvent.click(await screen.findByRole('button', { name: 'Pause new assignments' }))
    const dialog = screen.getByRole('dialog', { name: 'Pause new assignments' })
    updated = true
    fireEvent(document, new Event('visibilitychange'))
    expect(await screen.findByRole('button', { name: 'Resume new assignments' })).toBeInTheDocument()
    expect(dialog).toHaveAccessibleName('Pause new assignments')
    fireEvent.click(within(dialog).getByRole('button', { name: 'Confirm action' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('This workspace has changed. Refresh and try again.')
    expect(fetchWorkspace).toHaveBeenCalledWith(member + 'availability/', expect.objectContaining({
      method: 'POST', body: JSON.stringify({ accepting_tickets: false }),
      headers: expect.objectContaining({ 'If-Match': '"3"' }),
    }))
  })

  it('moves focus out of the closed mobile menu on navigation and current-page selection', async () => {
    vi.stubGlobal('fetch', vi.fn(async (path: string) => {
      if (path === '/api/v1/account/auth/session/') return json(200, anonymous)
      if (path === owner + 'session/') return json(200, { role: 'SITE_OWNER', expires_at, capabilities: ['management'] })
      if (path === owner + 'dashboard/') return json(200, {
        accounts: {}, tenants: {}, bookings: {}, tickets: {}, support: {}, payments: {}, compensation: {},
      })
      if (path === owner + 'customers/') return json(200, { results: [], next: null })
      throw new Error('Unexpected request: ' + path)
    }))
    const user = userEvent.setup()
    renderAt('/backoffice/owner/')
    const menu = await screen.findByRole('button', { name: 'Open navigation' })
    const navigation = screen.getByRole('navigation')

    await user.click(menu)
    within(navigation).getByRole('link', { name: 'Dashboard' }).focus()
    await user.keyboard('{Enter}')
    expect(menu).toHaveAttribute('aria-expanded', 'false')
    expect(menu).toHaveFocus()

    await user.click(menu)
    within(navigation).getByRole('link', { name: 'Customers' }).focus()
    await user.keyboard('{Enter}')
    expect(await screen.findByRole('heading', { name: 'Customers' })).toBeVisible()
    expect(menu).toHaveAttribute('aria-expanded', 'false')
    expect(screen.getByRole('main')).toHaveFocus()
  })

  it('labels scheduling projections in Persian and distinguishes new record fields', async () => {
    await applyLanguage('fa')
    render(<Records data={{
      weekly: { results: [{ weekday: 1, minutes: { start: 540, end: 600 } }], has_more: true },
      blocks: { results: [{ timespan: { start: '2026-12-05T05:30:00Z', end: '2026-12-05T06:30:00Z' } }] },
      example__opening_window: 'Morning', example__closing_window: 'Afternoon',
    }} />)
    for (const label of ['بازه بر حسب دقیقه', 'بازه زمانی', 'رکوردهای بیشتری موجود است', 'نتایج']) {
      expect(screen.getAllByText(label, { selector: 'dt bdi' })[0]).toBeVisible()
    }
    expect(screen.getByText('example / opening window', { selector: 'dt bdi' })).toBeVisible()
    expect(screen.getByText('example / closing window', { selector: 'dt bdi' })).toBeVisible()
    expect(document.documentElement).toHaveAttribute('dir', 'rtl')
  })

  it.each(['en', 'fa'] as const)('shows closed assigned conversations in %s without investigation or attachment controls', async locale => {
    applyLanguage(locale)
    const fa = locale === 'fa'
    const fetchWorkspace = vi.fn(async (path: string) => {
      if (path === '/api/v1/account/auth/session/') return json(200, authenticated)
      if (path === support + 'session/') return json(200, { role: 'PLATFORM_SUPPORT', account_id: 2, expires_at, capabilities: ['tickets'] })
      if (path.endsWith('/messages/')) return json(200, { results: [
        { id: 'm1', author_role: 'SUPPORT', author_id: 2, body: '<b>Plain reply</b>', created_at: '2026-12-05T05:30:00Z' },
      ], next: null })
      return json(200, {
        id, category: 'PAYMENT', status: 'CLOSED', description: 'Synthetic report',
        created_at: '2026-12-05T05:00:00Z', last_support_reply_at: '2026-12-05T05:30:00Z',
        auto_close_at: '2026-12-05T08:30:00Z', closed_at: '2026-12-05T08:30:00Z',
        closure_reason: 'INACTIVITY', assignment: { account_id: 2 }, assignment_revision: 1,
        attachment: null, revision: 3,
      })
    })
    vi.stubGlobal('fetch', fetchWorkspace)
    renderAt('/backoffice/support/tickets/' + id)
    expect(await screen.findByText('<b>Plain reply</b>')).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: fa ? 'مشکلات مربوط به پرداخت' : 'Payment issues' })).toBeInTheDocument()
    expect(document.documentElement.dir).toBe(fa ? 'rtl' : 'ltr')
    expect(screen.queryByRole('button', { name: fa ? 'بررسی پرونده' : 'Investigation' })).not.toBeInTheDocument()
    expect(screen.queryByRole('textbox')).not.toBeInTheDocument()
    expect(screen.queryByRole('link', { name: fa ? 'مشتریان' : 'Customers' })).not.toBeInTheDocument()
  })

  it('uses the dedicated owner login and guards the owner directory', async () => {
    let elevated = false
    const fetchWorkspace = vi.fn(async (path: string, init?: RequestInit) => {
      if (path === '/api/v1/account/auth/session/') return json(200, anonymous)
      if (path === '/api/v1/account/auth/csrf/') return json(200, { csrf_token: 'masked' })
      if (path === owner + 'session/login/') {
        expect(JSON.parse(String(init?.body))).toEqual({ username: 'operator-test', password: 'synthetic-password' })
        expect((init?.headers as Record<string, string>)['X-CSRFToken']).toBe('masked')
        elevated = true
        return json(200, { role: 'SITE_OWNER', account_id: 1, expires_at, capabilities: ['management'] })
      }
      if (path === owner + 'session/')
        return elevated ? json(200, { role: 'SITE_OWNER', account_id: 1, expires_at, capabilities: ['management'] }) : apiError(403, 'forbidden')
      return json(200, { accounts: { total: 3 }, tenants: {}, bookings: {}, tickets: {}, support: {}, payments: {}, compensation: {} })
    })
    vi.stubGlobal('fetch', fetchWorkspace)
    renderAt('/backoffice/owner/customers/')
    fireEvent.change(await screen.findByLabelText('Username'), { target: { value: 'operator-test' } })
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'synthetic-password' } })
    expect(screen.queryByLabelText('Authenticator code')).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Sign in' }))
    expect(await screen.findByRole('link', { name: 'Customers' })).toBeInTheDocument()
    expect(await screen.findByText('Total')).toBeInTheDocument()
    expect(fetchWorkspace.mock.calls.some(([path]) => path.startsWith('/admin/'))).toBe(false)
  })

  it('reuses the password and email-code support elevation endpoints', async () => {
    const fetchWorkspace = vi.fn(async (path: string) => {
      if (path === '/api/v1/account/auth/session/') return json(200, authenticated)
      if (path === '/api/v1/account/auth/csrf/') return json(200, { csrf_token: 'masked' })
      if (path === support + 'session/start/') return json(200, { challenge_id: id, expires_in: 300 })
      if (path === support + 'session/verify/' || path === support + 'session/') return json(200, { role: 'PLATFORM_SUPPORT', account_id: 2, expires_at, capabilities: ['tickets'] })
      return json(200, { assigned_active: 7 })
    })
    vi.stubGlobal('fetch', fetchWorkspace)
    renderAt('/backoffice/support/sign-in/')
    fireEvent.change(await screen.findByLabelText('Password'), { target: { value: 'synthetic-password' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send security code' }))
    fireEvent.change(await screen.findByLabelText('Email security code'), { target: { value: '123456' } })
    fireEvent.click(screen.getByRole('button', { name: 'Sign in' }))
    expect(await screen.findByText('Active assigned tickets')).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Support personnel' })).not.toBeInTheDocument()
  })

  it('suspends polling when hidden, obeys Retry-After, and aborts on unmount', async () => {
    vi.useFakeTimers()
    let hidden = false
    const getVisibility = vi.spyOn(document, 'visibilityState', 'get').mockImplementation(() => hidden ? 'hidden' : 'visible')
    let last: AbortSignal | undefined
    const load = vi.fn(async (signal: AbortSignal) => {
      last = signal
      if (load.mock.calls.length === 2) throw new AuthApiError('rate_limited', 429, 45)
      return load.mock.calls.length === 3 ? new Promise<string>(() => undefined) : 'state'
    })
    const denied = vi.fn()
    const view = renderHook(() => useRefresh(load, denied, 15_000))
    try {
      await act(async () => { await vi.advanceTimersByTimeAsync(0) })
      expect(load).toHaveBeenCalledTimes(1)
      hidden = true
      act(() => document.dispatchEvent(new Event('visibilitychange')))
      await act(async () => { await vi.advanceTimersByTimeAsync(15_000) })
      expect(load).toHaveBeenCalledTimes(1)
      hidden = false
      await act(async () => { document.dispatchEvent(new Event('visibilitychange')); await vi.advanceTimersByTimeAsync(0) })
      expect(load).toHaveBeenCalledTimes(2)
      await act(async () => { await vi.advanceTimersByTimeAsync(44_999) })
      expect(load).toHaveBeenCalledTimes(2)
      await act(async () => { await vi.advanceTimersByTimeAsync(1) })
      expect(load).toHaveBeenCalledTimes(3)
      view.unmount()
      expect(last?.aborted).toBe(true)
    } finally {
      view.unmount()
      getVisibility.mockRestore()
      vi.useRealTimers()
    }
  })

  it('removes private support data when refreshed authorization is revoked', async () => {
    let revoked = false
    const fetchWorkspace = vi.fn(async (path: string) => {
      if (path === '/api/v1/account/auth/session/') return json(200, authenticated)
      if (path === support + 'session/') return json(200, { role: 'PLATFORM_SUPPORT', account_id: 8, expires_at, capabilities: ['tickets'] })
      return revoked ? apiError(403, 'forbidden') : json(200, { needs_follow_up: 329 })
    })
    vi.stubGlobal('fetch', fetchWorkspace)
    renderAt('/backoffice/support/')
    expect(await screen.findByText('329')).toBeInTheDocument()
    revoked = true
    fireEvent.focus(window)
    expect(await screen.findByLabelText(/Password|گذرواژه/)).toBeInTheDocument()
    await waitFor(() => expect(screen.queryByText('329')).not.toBeInTheDocument())
  })
})
