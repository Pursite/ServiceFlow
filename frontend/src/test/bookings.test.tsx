import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { describe, expect, it, vi } from 'vitest'
import { AppRouter } from '../app/AppRouter'
import { applyLanguage } from '../i18n'

const bookingId = 'c801c16d-872a-4953-8249-ed76b28abb85'
const tenantId = 'b801c16d-872a-4953-8249-ed76b28abb85'
const profileId = 'a801c16d-872a-4953-8249-ed76b28abb85'
const bookings = '/api/v1/bookings/'
const tenant = '/api/v1/tenants/' + tenantId + '/'
const summary = {
  id: bookingId, staff_profile_id: profileId, provider_label: 'Provider Fixture',
  state: 'CONFIRMED', phase: 'UPCOMING', starts_at: '2031-12-01T05:30:00Z',
  ends_at: '2031-12-01T06:00:00Z', revision: '2', can_recover: false,
}
const detail = {
  ...summary, tenant_label: 'Booking Studio Fixture', participant_role: 'CUSTOMER',
  original_starts_at: summary.starts_at, total_tomans: '200', hold_expires_at: null,
  has_request_history: true, allowed_actions: ['cancel', 'request'],
  items: [{name: 'Accepted Service Fixture', description: 'Private participant text', duration_minutes: 30, price_tomans: '200'}],
}
const providerDetail = {...detail, participant_role: 'PROVIDER', customer_name: 'Current Customer'}
const changeId = 'c801c16d-872a-4953-8249-ed76b28abb86'
const detailPath = bookings + bookingId + '/'
const historyPath = detailPath + 'change-requests/'

function reply(data: unknown, status = 200) {
  return new Response(JSON.stringify(data), {status, headers: {'Content-Type': 'application/json'}})
}

function start(path: string, locale: 'en' | 'fa', respond?: (url: string, options?: RequestInit) => Response | Promise<Response> | undefined) {
  document.cookie = 'serviceflow_language=' + locale + '; Path=/'
  applyLanguage(locale)
  const fetch = vi.fn(async (url: string, options?: RequestInit) => {
    const overridden = respond?.(url, options)
    if (overridden) return overridden
    if (url === '/api/v1/account/auth/session/') return reply({state: 'authenticated', profile_complete: true})
    if (url === '/api/v1/account/auth/csrf/') return reply({csrf_token: 'fixture-csrf'})
    if (url.startsWith(bookings + 'me/')) return reply({
      results: [url.includes('me/provider/') ? providerDetail : detail], next: null, previous: null,
    })
    if (url === bookings + bookingId + '/') return reply(detail)
    if (url === bookings + bookingId + '/change-requests/') {
      if (options?.method === 'POST') return reply({id: 'request-fixture', state: 'PENDING'}, 201)
      return reply({results: [], next: null, previous: null})
    }
    if (url === tenant) return reply({
      id: tenantId, name: 'Team Studio Fixture', status: 'APPROVED', role: 'MANAGER',
      mode: 'TEAM', revision: 1, capabilities: ['view_booking_summaries'], membership_id: profileId,
    })
    if (url === tenant + 'members/' + profileId + '/') return reply({id: profileId})
    if (url.startsWith(tenant + 'bookings/')) return reply({
      results: [{...summary, customer_name: 'Suppressed Customer'}], next: null, previous: null,
    })
    return reply({error: {code: 'not_found'}}, 404)
  })
  vi.stubGlobal('fetch', fetch)
  render(<MemoryRouter initialEntries={[path]}><AppRouter /></MemoryRouter>)
  return fetch
}

describe('appointments in both directions', () => {
  it.each(['en', 'fa'] as const)('shows customer and provider history and sends a scoped request in %s', async (locale) => {
    const fetch = start('/app/appointments', locale)
    await screen.findByText('Booking Studio Fixture')
    fireEvent.click(screen.getByRole('button', {name: locale === 'fa' ? 'نوبت‌های من به‌عنوان ارائه‌دهنده' : 'My provider appointments'}))
    expect(await screen.findByText('Current Customer')).toHaveProperty('tagName', 'BDI')
    expect(await screen.findByRole('link', {name: locale === 'fa' ? 'مشاهدهٔ نوبت' : 'View appointment'})).toHaveAttribute('href', '/app/appointments/' + bookingId)
    fireEvent.click(screen.getByRole('link', {name: locale === 'fa' ? 'مشاهدهٔ نوبت' : 'View appointment'}))
    expect(await screen.findByText('Accepted Service Fixture')).toBeVisible()
    fireEvent.change(screen.getByLabelText(locale === 'fa' ? 'نوع درخواست' : 'Request type'), {target: {value: 'CANCEL'}})
    fireEvent.click(screen.getByRole('button', {name: locale === 'fa' ? 'ارسال درخواست' : 'Send request'}))
    await screen.findByText(locale === 'fa' ? 'نوبت به‌روزرسانی شد.' : 'Appointment updated.')
    const write = fetch.mock.calls.find(([url, opts]) => url.endsWith('/change-requests/') && opts?.method === 'POST')
    expect(write?.[1]?.headers).toMatchObject({
      'If-Match': '"2"', 'Idempotency-Key': expect.any(String), 'X-CSRFToken': 'fixture-csrf',
    })
    expect(document.documentElement.dir).toBe(locale === 'fa' ? 'rtl' : 'ltr')
  })

  it.each(['en', 'fa'] as const)('renders scoped business summaries in %s', async (locale) => {
    start('/app/businesses/' + tenantId, locale)
    fireEvent.click(await screen.findByRole('button', {name: locale === 'fa' ? 'نوبت‌های کسب‌وکار' : 'Business appointments'}))
    expect(await screen.findByText('Provider Fixture')).toBeVisible()
    expect(screen.queryByText('Accepted Service Fixture')).not.toBeInTheDocument()
    expect(screen.queryByText('Private participant text')).not.toBeInTheDocument()
    expect(screen.queryByText('Suppressed Customer')).not.toBeInTheDocument()
    expect(document.documentElement.dir).toBe(locale === 'fa' ? 'rtl' : 'ltr')
  })

  it.each(['en', 'fa'] as const)('shows the name in assigned provider detail in %s', async (locale) => {
    start('/app/appointments/' + bookingId, locale, (url) => {
      if (url === detailPath) return reply(providerDetail)
    })
    expect(await screen.findByText('Current Customer')).toHaveProperty('tagName', 'BDI')
    expect(document.documentElement.dir).toBe(locale === 'fa' ? 'rtl' : 'ltr')
  })

  it.each([
    ['CANCEL', 'ACCEPT'], ['CANCEL', 'REJECT'], ['RESCHEDULE', 'ACCEPT'], ['RESCHEDULE', 'REJECT'],
  ] as const)('sends one scoped %s decision %s', async (type, decision) => {
    let decided = false
    const fetch = start('/app/appointments/' + bookingId, 'en', (url, options) => {
      if (url === detailPath) return reply({...providerDetail, allowed_actions: ['cancel'], revision: decided ? '3' : '2'})
      if (url === historyPath) return reply({results: [{
        id: changeId, type, state: decided ? (decision === 'ACCEPT' ? 'ACCEPTED' : 'REJECTED') : 'PENDING',
        original_starts_at: detail.starts_at, proposed_starts_at: type === 'RESCHEDULE' ? detail.ends_at : null,
        reason: '', deadline: detail.starts_at, is_proposer: false, revision: decided ? '3' : '2',
      }], next: null, previous: null})
      if (url === historyPath + changeId + '/decision/' && options?.method === 'POST') {
        decided = true
        return reply({id: changeId})
      }
    })
    const button = await screen.findByRole('button', {name: decision === 'ACCEPT' ? 'Accept request' : 'Reject request'})
    fireEvent.click(button)
    fireEvent.click(button)
    await screen.findByText('Appointment updated.')
    const writes = fetch.mock.calls.filter(([url, opts]) => url.endsWith('/decision/') && opts?.method === 'POST')
    expect(writes).toHaveLength(1)
    expect(writes[0][1]?.body).toBe(JSON.stringify({decision}))
    expect(writes[0][1]?.headers).toMatchObject({'If-Match': '"2"', 'Idempotency-Key': expect.any(String)})
  })

  it('refreshes stale revisions and clears private details when access is denied', async () => {
    let revision = '2'
    let denied = false
    const fetch = start('/app/appointments/' + bookingId, 'en', (url, options) => {
      if (url === detailPath) return denied
        ? reply({error: {code: 'not_found'}}, 404)
        : reply({...providerDetail, revision})
      if (url === detailPath + 'cancel/' && options?.method === 'POST') {
        if (revision === '2') {
          revision = '3'
          return reply({error: {code: 'stale_revision'}}, 412)
        }
        denied = true
        return reply({error: {code: 'forbidden'}}, 403)
      }
    })
    await screen.findByText('Current Customer')
    fireEvent.click(screen.getByRole('button', {name: /cancel appointment/i}))
    fireEvent.click(await screen.findByRole('button', {name: 'Confirm action'}))
    await screen.findByRole('alert')
    fireEvent.click(screen.getByRole('button', {name: /cancel appointment/i}))
    fireEvent.click(await screen.findByRole('button', {name: 'Confirm action'}))
    await waitFor(() => expect(screen.queryByText('Current Customer')).not.toBeInTheDocument())
    const writes = fetch.mock.calls.filter(([url, opts]) => url.endsWith('/cancel/') && opts?.method === 'POST')
    expect(writes.map(([, opts]) => opts?.headers)).toEqual([
      expect.objectContaining({'If-Match': '"2"'}), expect.objectContaining({'If-Match': '"3"'}),
    ])
  })

  it('submits the reviewed cancellation revision after a history refresh loads a reschedule', async () => {
    const next = historyPath + '?cursor=fixture'
    const pending = Promise.withResolvers<Response>()
    let updated = false
    const fetch = start('/app/appointments/' + bookingId, 'en', (url) => {
      if (url === detailPath) return reply(updated ? {
        ...detail, revision: '3', starts_at: detail.ends_at, tenant_label: 'Refreshed booking',
      } : detail)
      if (url === historyPath) return reply({ results: [], next: updated ? null : next, previous: null })
      if (url === next) return pending.promise
      if (url === detailPath + 'cancel/') return reply({ error: { code: 'stale_revision' } }, 412)
    })
    fireEvent.click(await screen.findByRole('button', { name: 'Next page' }, { timeout: 3000 }))
    fireEvent.click(screen.getByRole('button', { name: /cancel appointment/i }))
    updated = true
    await act(async () => pending.resolve(reply({ results: [{ revision: '3' }], next: null, previous: null })))
    expect(await screen.findByText('Refreshed booking')).toBeVisible()
    fireEvent.click(screen.getByRole('button', { name: 'Confirm action' }))
    expect(await screen.findByRole('alert')).toHaveTextContent(/changed/i)
    expect(fetch).toHaveBeenCalledWith(detailPath + 'cancel/', expect.objectContaining({
      method: 'POST', headers: expect.objectContaining({ 'If-Match': '"2"' }),
    }))
  })

  it('reloads localized service details, preserves unsaved input, and ignores a late locale response', async () => {
    let delayEnglish = false
    const pending = Promise.withResolvers<Response>()
    const fetch = start('/app/appointments/' + bookingId, 'en', (url, options) => {
      if (url !== detailPath) return
      if (new Headers(options?.headers).get('Accept-Language') === 'fa') {
        return reply({ ...detail, items: [{ ...detail.items[0], name: 'خدمت نمونه', description: 'شرح فارسی خدمت' }] })
      }
      return delayEnglish ? pending.promise : reply(detail)
    })
    await screen.findByText('Accepted Service Fixture', {}, { timeout: 3000 })
    const reason = screen.getByRole('textbox', { name: /reason/i })
    const date = document.querySelector('input[type="datetime-local"]')!
    fireEvent.change(reason, { target: { value: 'Unsaved request' } })
    fireEvent.change(date, { target: { value: '2031-12-05T12:30' } })
    await act(() => applyLanguage('fa'))
    expect(await screen.findByText('خدمت نمونه')).toBeVisible()
    expect(screen.getByText('شرح فارسی خدمت')).toBeVisible()
    expect(screen.queryByText('Private participant text')).not.toBeInTheDocument()

    delayEnglish = true
    await act(() => applyLanguage('en'))
    await waitFor(() => expect(fetch.mock.calls.filter(([url]) => url === detailPath)).toHaveLength(3))
    await act(() => applyLanguage('fa'))
    await waitFor(() => expect(fetch.mock.calls.filter(([url]) => url === detailPath)).toHaveLength(4))
    await act(async () => pending.resolve(reply(detail)))
    expect(screen.queryByText('Accepted Service Fixture')).not.toBeInTheDocument()
    expect(screen.getByText('خدمت نمونه')).toBeVisible()
    expect(screen.getByRole('textbox')).toBe(reason)
    expect(reason).toHaveValue('Unsaved request')
    expect(date).toHaveValue('2031-12-05T12:30')
  })

  it('retries the failed appointment cursor instead of restarting the list', async () => {
    const first = bookings + 'me/customer/?view=upcoming'
    const next = first + '&cursor=fixture'
    let reads = 0
    const fetch = start('/app/appointments', 'en', (url) => {
      if (url === first) return reply({ results: [detail], next, previous: null })
      if (url === next) return ++reads === 1 ? reply({ error: { code: 'security_unavailable' } }, 503)
        : reply({ results: [{ ...detail, tenant_label: 'Page two' }], next: null, previous: first })
    })
    fireEvent.click(await screen.findByRole('button', { name: 'Next page' }, { timeout: 3000 }))
    fireEvent.click(await screen.findByRole('button', { name: 'Refresh appointments' }))
    expect(await screen.findByText('Page two')).toBeVisible()
    expect(fetch.mock.calls.filter(([url]) => url === first || url === next).map(([url]) => url)).toEqual([first, next, next])
  })

  it('discards an old private list response after switching views', async () => {
    let finish!: (response: Response) => void
    const delayed = new Promise<Response>((resolve) => { finish = resolve })
    start('/app/appointments', 'en', (url) => {
      if (url.includes('me/provider/')) return delayed
      if (url.includes('me/customer/')) return reply({results: [detail], next: null, previous: null})
    })
    await screen.findByText('Booking Studio Fixture')
    fireEvent.click(screen.getByRole('button', {name: 'My provider appointments'}))
    fireEvent.click(screen.getByRole('button', {name: 'My customer appointments'}))
    await screen.findByText('Booking Studio Fixture')
    await act(async () => finish(reply({results: [providerDetail], next: null, previous: null})))
    expect(screen.queryByText('Current Customer')).not.toBeInTheDocument()
  })

  it('releases a preview hold and replaces the local countdown with cancelled history', async () => {
    let released = false
    const fetch = start('/app/appointments/' + bookingId, 'en', (url) => {
      if (url === detailPath) return reply({
        ...detail, state: released ? 'CANCELLED' : 'HELD', phase: released ? 'CANCELLED' : 'HELD',
        hold_expires_at: released ? null : new Date(Date.now() + 60_000).toISOString(),
        has_request_history: false, allowed_actions: released ? [] : ['release'],
      })
      if (url === detailPath + 'release/') { released = true; return reply({}) }
    })
    fireEvent.click(await screen.findByRole('button', {name: /release hold/i}))
    await screen.findByText('Appointment updated.')
    expect(screen.queryByRole('button', {name: /release hold/i})).not.toBeInTheDocument()
    expect(fetch.mock.calls.filter(([url]) => url.endsWith('/release/'))).toHaveLength(1)
  })

  it('refreshes effective hold status at the displayed deadline', async () => {
    vi.useFakeTimers({toFake: ['Date', 'setInterval', 'clearInterval']})
    try {
      const deadline = Date.now() + 1000
      const fetch = start('/app/appointments/' + bookingId, 'en', (url) => {
        if (url !== detailPath) return
        const expired = Date.now() >= deadline
        return reply({
          ...detail, state: expired ? 'EXPIRED' : 'HELD', phase: expired ? 'EXPIRED' : 'HELD',
          hold_expires_at: expired ? null : new Date(deadline).toISOString(),
          has_request_history: false, allowed_actions: expired ? [] : ['release'],
        })
      })
      await screen.findByRole('button', {name: 'Release hold'})
      await act(async () => vi.advanceTimersByTimeAsync(1000))
      await waitFor(() => expect(screen.queryByRole('button', {name: 'Release hold'})).not.toBeInTheDocument())
      expect(fetch.mock.calls.filter(([url]) => url === detailPath)).toHaveLength(2)
    } finally {
      vi.useRealTimers()
    }
  })
})
