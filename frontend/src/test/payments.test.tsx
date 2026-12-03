import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { describe, expect, it, vi } from 'vitest'
import { applyLanguage } from '../i18n'
import { allowedCheckout, BookingPayment, WalletPayments } from '../features/payments/Payments'

const identifier = '12345678-0000-4000-8000-000000000001'

describe('Payments', () => {
  it('only accepts its own local result or the approved provider checkout origin', () => {
    const authority = 'A' + '1'.repeat(35)
    expect(allowedCheckout('https://payment.zarinpal.com/pg/StartPay/' + authority, identifier)).toContain(authority)
    expect(allowedCheckout('/app/payments/' + identifier, identifier)).toBe('/app/payments/' + identifier)
    expect(allowedCheckout('https://payment.zarinpal.com.invalid/pg/StartPay/' + authority, identifier)).toBeUndefined()
    expect(allowedCheckout('https://payment.zarinpal.com/pg/StartPay/' + authority + '?next=https://example.invalid', identifier)).toBeUndefined()
  })

  it.each(['en', 'fa'] as const)('shows exact deposit and unavailable gateway in %s', async locale => {
    applyLanguage(locale)
    const expires = new Date(Date.now() + 55_000).toISOString()
    vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify({
      booking_id: identifier, total_tomans: '1000000', deposit_tomans: '100000',
      remaining_tomans: '900000', hold_expires_at: expires, server_time: new Date().toISOString(),
      methods: ['WALLET'], terms_version: 1, revision: '1', payment: null,
    }))))
    render(<MemoryRouter><BookingPayment bookingId={identifier} refresh={() => undefined} /></MemoryRouter>)
    expect(await screen.findByText(locale === 'fa' ? 'پرداخت آنلاین در دسترس نیست.' : 'Online payment is unavailable.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: locale === 'fa' ? 'پرداخت بیعانه' : 'Pay deposit' })).toBeDisabled()
    expect(screen.getByText(locale === 'fa' ? /بیعانه:/ : /Deposit:/)).toHaveTextContent(
      locale === 'fa' ? '۱۰۰٬۰۰۰' : '100,000',
    )
  })

  it('separates a disabled top-up from the durable credit outcome', async () => {
    applyLanguage('en')
    vi.stubGlobal('fetch', vi.fn(async (path: string) => new Response(JSON.stringify(path.endsWith('top-ups/')
      ? { enabled: false }
      : { next: null, results: [{ id: identifier, created_at: '2026-12-03T08:00:00Z',
        amount_tomans: '100', state: 'CREDITED', disposition: 'ALTERNATIVE_CREDIT' }] }))))
    render(<MemoryRouter><WalletPayments /></MemoryRouter>)
    expect(await screen.findByText(/funds were credited to your personal ServiceFlow wallet/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Top up wallet' })).not.toBeInTheDocument()
  })
})
