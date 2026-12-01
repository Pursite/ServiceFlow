import { fireEvent, render, screen } from '@testing-library/react'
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

function reply(data: unknown, status = 200) {
  return new Response(JSON.stringify(data), {status, headers: {'Content-Type': 'application/json'}})
}

function start(path: string, locale: 'en' | 'fa') {
  document.cookie = 'serviceflow_language=' + locale + '; Path=/'
  applyLanguage(locale)
  const fetch = vi.fn(async (url: string, options?: RequestInit) => {
    if (url === '/api/v1/account/auth/session/') return reply({state: 'authenticated', profile_complete: true})
    if (url === '/api/v1/account/auth/csrf/') return reply({csrf_token: 'fixture-csrf'})
    if (url.startsWith(bookings + 'me/')) return reply({results: [detail], next: null, previous: null})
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
    if (url.startsWith(tenant + 'bookings/')) return reply({results: [summary], next: null, previous: null})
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
    expect(document.documentElement.dir).toBe(locale === 'fa' ? 'rtl' : 'ltr')
  })
})
