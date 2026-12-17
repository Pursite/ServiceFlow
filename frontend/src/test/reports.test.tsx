import { fireEvent, render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { describe, expect, it, vi } from 'vitest'
import { AppRouter } from '../app/AppRouter'
import { applyLanguage } from '../i18n'
import { authenticated, json } from './mockAuth'

const workspace = '12345678-0000-4000-8000-000000000001'
const summary = {
  period: { start: '2026-12-01', end: '2027-01-01' },
  evaluated_at: '2026-12-03T08:00:00Z',
  metrics: { confirmed: 2, past: 1, booked_service_value_tomans: '10000000' },
  series: { bookings: [{ date: '2026-12-03', count: 2 }] },
  breakdowns: {},
}

describe('Reports', () => {
  it.each(['SUSPENDED', 'ARCHIVED'])('opens provider history from the overview for a %s workspace', async status => {
    const fetchReports = vi.fn(async (path: string) => {
      if (path === '/api/v1/account/auth/session/') return json(200, authenticated)
      if (path === '/api/v1/tenants/me/workspaces/') {
        return json(200, { results: [{ id: workspace, name: 'Historical business', status }], next: null })
      }
      if (path.startsWith('/api/v1/reports/me/provider/history/')) {
        return json(200, { results: [{ id: 'booking', tenant_label: 'Historical business', provider_label: 'Past provider' }], next: null })
      }
      if (path.startsWith('/api/v1/reports/me/provider/')) return json(200, summary)
      if (path === '/api/v1/bookings/me/customer/?view=upcoming') return json(200, { results: [], next: null })
      if (path === '/api/v1/wallets/me/') return json(200, { available_tomans: '0' })
      throw new Error('Unexpected request: ' + path)
    })
    vi.stubGlobal('fetch', fetchReports)
    render(<MemoryRouter initialEntries={['/app']}><AppRouter /></MemoryRouter>)

    fireEvent.click(await screen.findByRole('link', { name: 'My provider reports' }))
    fireEvent.change((await screen.findByRole('option', { name: 'Historical business' })).closest('select')!, {
      target: { value: workspace },
    })
    expect(await screen.findByText('Past provider')).toBeVisible()
    expect(fetchReports).toHaveBeenCalledWith(
      '/api/v1/reports/me/provider/history/?period=monthly&tenant_id=' + workspace + '&kind=bookings',
      expect.anything(),
    )
  })

  it.each(['en', 'fa'] as const)('shows server scoped operational data in %s', async (locale) => {
    applyLanguage(locale)
    const fa = locale === 'fa'
    const fetchReports = vi.fn(async (path: string) => {
      if (path === '/api/v1/account/auth/session/') return json(200, authenticated)
      if (path.includes('/reports/history/')) return json(200, { results: [], next: null })
      return json(200, summary)
    })
    vi.stubGlobal('fetch', fetchReports)
    render(<MemoryRouter initialEntries={['/app/businesses/' + workspace + '/reports']}><AppRouter /></MemoryRouter>)
    expect(await screen.findByText(fa ? 'ارزش خدمات رزروشده' : 'Booked service value')).toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: fa ? 'اطلاعات مالی' : 'Financial information' })).not.toBeInTheDocument()
    expect(within(screen.getByRole('table')).getByText(fa ? '۲' : '2')).toBeInTheDocument()
    expect(document.documentElement.dir).toBe(fa ? 'rtl' : 'ltr')
    fireEvent.change(screen.getByRole('combobox', { name: fa ? 'دوره' : 'Period' }), { target: { value: 'yearly' } })
    fireEvent.click(screen.getByRole('button', { name: fa ? 'اعمال فیلترها' : 'Apply filters' }))
    await screen.findByText(fa ? 'ارزش خدمات رزروشده' : 'Booked service value')
    expect(fetchReports).toHaveBeenCalledWith(
      '/api/v1/tenants/' + workspace + '/reports/?period=yearly', expect.anything(),
    )
  })
})
