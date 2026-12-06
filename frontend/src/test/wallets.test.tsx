import { fireEvent, render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { describe, expect, it, vi } from 'vitest'
import { PersonalWallet, WalletPanel } from '../features/wallets/Wallet'
import { applyLanguage } from '../i18n'

const tenant = 'b801c16d-872a-4953-8249-ed76b28abb85'
const id = 'c801c16d-872a-4953-8249-ed76b28abb85'
const due = '2031-12-01T05:30:00Z'

function response(payload: unknown, status = 200) {
  return new Response(JSON.stringify(payload), { status, headers: { 'Content-Type': 'application/json' } })
}

const obligation = { id, amount_tomans: '20000', due_at: due, status: 'OVERDUE', revision: '1' }

describe('wallet foundation', () => {
  it.each(['en', 'fa'] as const)('shows receivables separately from spendable funds in %s', async (locale) => {
    applyLanguage(locale)
    const fetch = vi.fn(async (url: string) => {
      if (url.endsWith('compensations/')) return response({ results: [obligation], next: null })
      if (url.endsWith('transactions/') || url.endsWith('notices/')) return response({ results: [], next: null })
      return response({ funded_tomans: '100000', available_tomans: '100000', receivable_tomans: '20000' })
    })
    vi.stubGlobal('fetch', fetch)
    render(<MemoryRouter><PersonalWallet /></MemoryRouter>)
    const account = await screen.findByText(locale === 'fa' ? 'موجودی قابل استفاده' : 'Available funds')
    expect(within(account.parentElement!).getByText(locale === 'fa' ? '۱۰۰٬۰۰۰ تومان' : '100,000 TOMAN')).toBeVisible()
    expect(screen.getByText(locale === 'fa' ? 'جبران خسارت پرداخت‌نشده به شما' : 'Unpaid compensation owed to you')).toBeVisible()
    expect(screen.queryByRole('button', { name: /settle compensation|تسویهٔ جبران خسارت/i })).not.toBeInTheDocument()
    expect(document.documentElement.dir).toBe(locale === 'fa' ? 'rtl' : 'ltr')
  })

  it('settles an overdue obligation once with a revision and a replay key', async () => {
    applyLanguage('en')
    let settled = false
    const fetch = vi.fn(async (url: string, options?: RequestInit) => {
      if (url.endsWith('/csrf/')) return response({ csrf_token: 'fixture-csrf' })
      if (url.endsWith('/settle/')) {
        settled = true
        return response({ id, revision: '2' })
      }
      if (url.endsWith('compensations/')) return response({ results: [{ ...obligation, status: settled ? 'SETTLED' : 'OVERDUE' }], next: null })
      if (url.endsWith('payout-account/')) return response({ status: 'PENDING', revision: '1', masked_sheba: 'IR••••0001', submission_enabled: false })
      if (url.endsWith('transactions/') || url.endsWith('notices/')) return response({ results: [], next: null })
      if (options?.method === 'POST') return response({}, 400)
      return response({
        funded_tomans: '100000', available_tomans: '80000', unreserved_tomans: '100000',
        reserved_tomans: '0', committed_tomans: '20000', outstanding_tomans: '20000',
        unfunded_tomans: '0', net_tomans: '80000', withdrawal_ceiling_tomans: '0',
        financially_restricted: !settled, evaluated_at: due, next_due_at: settled ? null : due,
      })
    })
    vi.stubGlobal('fetch', fetch)
    render(<MemoryRouter><WalletPanel tenantId={tenant} /></MemoryRouter>)
    expect(await screen.findByText('New bookings are unavailable until all overdue compensation is settled.')).toBeVisible()
    expect(screen.getByText('IR••••0001')).toBeVisible()
    const command = await screen.findByRole('button', { name: 'Settle compensation' })
    fireEvent.click(command)
    fireEvent.click(command)
    const confirm = await screen.findByRole('button', { name: 'Confirm action' })
    expect(fetch.mock.calls.filter(([url]) => url.endsWith('/settle/'))).toHaveLength(0)
    fireEvent.click(confirm)
    fireEvent.click(confirm)
    expect(await screen.findByText('Compensation was credited to the customer.')).toBeVisible()
    const writes = fetch.mock.calls.filter(([url]) => url.endsWith('/settle/'))
    expect(writes).toHaveLength(1)
    expect(writes[0][1]?.headers).toMatchObject({ 'If-Match': '"1"', 'Idempotency-Key': expect.any(String) })
  })
})
