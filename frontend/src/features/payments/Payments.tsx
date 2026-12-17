import { PageIntro } from '../../components/ui/PageIntro'
import { useEffect, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { Link, useNavigate, useParams } from 'react-router'
import { useTranslation } from 'react-i18next'
import { tr } from '../../i18n'
import { formatCount } from '../../i18n/format'
import { AuthApiError, AuthClient } from '../auth/api/client'
import { errorMessage, firstFieldMessage } from '../auth/api/errors'
import { formatTehran } from '../tenants/scheduling-time'

const client = new AuthClient()
const t = (id: string, values?: Record<string, string>) => tr('payments:' + id, values)
const money = (value: string) => formatCount(BigInt(value)) + ' ' + tr('catalog:toman')
type Method = 'WALLET' | 'GATEWAY'
type Payment = {
  id: string; amount_tomans: string; state: string; method: Method; disposition: string | null;
  booking_id: string | null; checkout_url: string | null; revision: string; created_at: string;
}
type Checkout = {
  booking_id: string; total_tomans: string; deposit_tomans: string; remaining_tomans: string;
  hold_expires_at: string; server_time: string; methods: Method[]; terms_version: number;
  revision: string; payment: Payment | null;
}
type Capability = { enabled: boolean; terms_version: number; minimum_tomans: string; maximum_tomans: string }
type Page = { next: string | null; results: Payment[] }
const pending = (state: string) => !['FAILED', 'CANCELLED', 'CREDITED', 'CONFIRMED'].includes(state)

export function allowedCheckout(url: string | null, identifier: string) {
  if (!url) return undefined
  if (url === '/app/payments/' + identifier) return url
  try {
    const target = new URL(url)
    if (target.origin === 'https://payment.zarinpal.com' && !target.username && !target.password
      && !target.search && !target.hash && /^\/pg\/StartPay\/A[0-9A-Za-z]{35}$/.test(target.pathname)) {
      return target.href
    }
  } catch {
    return undefined
  }
  return undefined
}

function paymentError(error: unknown) {
  return error instanceof AuthApiError ? firstFieldMessage(error) ?? errorMessage(error) : t('unavailable')
}

function usePaymentCommand() {
  const running = useRef(false)
  const replay = useRef<{ fingerprint: string; key: string } | undefined>(undefined)
  const lifecycle = useRef({ active: true })
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  useEffect(() => {
    const life = lifecycle.current
    life.active = true
    return () => { life.active = false }
  }, [])

  async function submit(path: string, body: object, revision?: string) {
    if (running.current) return undefined
    const fingerprint = JSON.stringify([path, body, revision])
    if (replay.current?.fingerprint !== fingerprint) replay.current = { fingerprint, key: crypto.randomUUID() }
    running.current = true
    setBusy(true); setError('')
    try {
      const payment = await client.tenantRequest<Payment>(path, {
        method: 'POST', body, revision, idempotencyKey: replay.current.key,
      })
      replay.current = undefined
      return lifecycle.current.active ? payment : undefined
    } catch (failure) {
      if (failure instanceof AuthApiError && failure.status && failure.status < 500) replay.current = undefined
      if (lifecycle.current.active) setError(paymentError(failure))
      return undefined
    } finally {
      running.current = false
      if (lifecycle.current.active) setBusy(false)
    }
  }
  return { submit, busy, error }
}

function State({ value }: { value: Payment }) {
  const text = value.disposition === 'ALTERNATIVE_CREDIT' ? 'returned_to_wallet' : value.state.toLowerCase()
  return <p role="status" className="payment-status"><span className="sf-status" data-status={value.state}>{t(text)}</span></p>
}

function ContinueToGateway({ payment }: { payment: Payment }) {
  const destination = allowedCheckout(payment.checkout_url, payment.id)
  return destination && destination.startsWith('https://')
    ? <a href={destination} rel="noreferrer" referrerPolicy="no-referrer">{t('continue_to_gateway')}</a>
    : null
}

export function BookingPayment({ bookingId, refresh }: { bookingId: string; refresh: () => void }) {
  useTranslation()
  const navigate = useNavigate()
  const command = usePaymentCommand()
  const [checkout, setCheckout] = useState<Checkout>()
  const [error, setError] = useState('')
  const [method, setMethod] = useState<Method>('WALLET')
  const [acknowledged, setAcknowledged] = useState(false)
  const [remaining, setRemaining] = useState<number>()
  const path = '/api/v1/bookings/' + bookingId + '/checkout/'
  useEffect(() => {
    const controller = new AbortController()
    void client.tenantRequest<Checkout>(path, { signal: controller.signal }).then(
      result => { if (!controller.signal.aborted) setCheckout(result) },
      failure => { if (!controller.signal.aborted) setError(paymentError(failure)) },
    )
    return () => controller.abort()
  }, [path])
  useEffect(() => {
    if (!checkout) return
    const until = performance.now() + Date.parse(checkout.hold_expires_at) - Date.parse(checkout.server_time)
    function tick() {
      const seconds = Math.max(0, Math.ceil((until - performance.now()) / 1000))
      setRemaining(seconds)
      if (!seconds) refresh()
    }
    const timer = window.setInterval(() => {
      tick()
      if (performance.now() >= until) window.clearInterval(timer)
    }, 1000)
    return () => window.clearInterval(timer)
  }, [checkout, refresh])

  async function pay(event: FormEvent) {
    event.preventDefault()
    if (!checkout || !acknowledged || remaining === 0 || !checkout.methods.includes(method)) return
    const payment = await command.submit(path, {
      method, terms_version: checkout.terms_version, accepted_terms: true,
    }, checkout.revision)
    if (payment) void navigate('/app/payments/' + payment.id)
  }

  return <section className="payment-checkout" aria-label={t('checkout')}>
    <h3>{t('checkout')}</h3>
    {(error || command.error) && <p role="alert">{command.error || error}</p>}
    {checkout && <>
      <div className="payment-breakdown">
        <p>{t('deposit', { amount: money(checkout.deposit_tomans) })}</p>
        <p>{t('remaining', { amount: money(checkout.remaining_tomans) })}</p>
      </div>
      <p>{t('deadline')} <bdi>{formatTehran(checkout.hold_expires_at)}</bdi>
        {remaining !== undefined && remaining > 0 && <> · {t('seconds_left', { seconds: formatCount(remaining) })}</>}
      </p>
      {checkout.methods.includes('WALLET') && <p><Link to="/app/wallet">{t('separate_top_up')}</Link></p>}
      {checkout.payment && <><State value={checkout.payment} />
        <Link to={'/app/payments/' + checkout.payment.id}>{t('payment_details')}</Link></>}
      {remaining === 0 ? <p role="status">{t('expired')}</p> : checkout.methods.length ? (
        !checkout.payment || !pending(checkout.payment.state)
      ) && <form onSubmit={pay}>
        <fieldset disabled={command.busy}>
          <legend>{t('method')}</legend>
          {checkout.methods.map(option => <label key={option}>
            <input type="radio" name="payment-method" checked={method === option}
              onChange={() => setMethod(option)} /> {t(option.toLowerCase())}
          </label>)}
          {!checkout.methods.includes('GATEWAY') && <p>{t('gateway_unavailable')}</p>}
          <p>{t('cancellation')}</p>
          <p>{t('alternative_terms')}</p>
          <label><input type="checkbox" checked={acknowledged} required
            onChange={event => setAcknowledged(event.target.checked)} /> {t('accept_terms')}</label>
          <button type="submit" disabled={!acknowledged || command.busy || !checkout.methods.includes(method)}>{t('pay_deposit')}</button>
        </fieldset>
      </form> : <p>{t('unavailable')}</p>}
    </>}
  </section>
}

export function PaymentResult() {
  useTranslation()
  const { paymentId } = useParams()
  return paymentId ? <PaymentResultFor key={paymentId} paymentId={paymentId} /> : null
}

function PaymentResultFor({ paymentId }: { paymentId: string }) {
  const [payment, setPayment] = useState<Payment>()
  const [recheck, setRecheck] = useState(0)
  const [error, setError] = useState('')
  const command = usePaymentCommand()
  const path = '/api/v1/payments/' + paymentId + '/'
  useEffect(() => {
    const controller = new AbortController()
    let reading = false
    let done = false
    let retryAt = 0
    async function read() {
      if (done || reading || document.hidden || Date.now() < retryAt) return
      reading = true
      try {
        const result = await client.tenantRequest<Payment>(path, { signal: controller.signal })
        if (!controller.signal.aborted) {
          setPayment(result); setError('')
          done = !pending(result.state)
        }
      } catch (failure) {
        if (!controller.signal.aborted) {
          setError(paymentError(failure))
          if (failure instanceof AuthApiError) {
            retryAt = Date.now() + (failure.retryAfter ?? 0) * 1000
            done = [401, 403, 404].includes(failure.status)
            if (done) setPayment(undefined)
          }
        }
      } finally {
        reading = false
      }
    }
    void read()
    const timer = window.setInterval(() => void read(), 5000)
    const focus = () => void read()
    window.addEventListener('focus', focus)
    document.addEventListener('visibilitychange', focus)
    return () => {
      controller.abort(); window.clearInterval(timer)
      window.removeEventListener('focus', focus)
      document.removeEventListener('visibilitychange', focus)
    }
  }, [path, recheck])
  return <main className="tenant-workspace payment-result">
    <PageIntro title={t('payment_details')} />
    {(error || command.error) && <p role="alert">{command.error || error}</p>}
    {!payment && !error && <p role="status">{t('checking')}</p>}
    {payment && <section className="tenant-panel">
      <State value={payment} />
      <p className="sf-amount"><bdi>{money(payment.amount_tomans)}</bdi></p>
      <p>{t(payment.method.toLowerCase())}</p>
      <ContinueToGateway payment={payment} />
      {payment.method === 'GATEWAY' && (pending(payment.state) || (payment.state === 'FAILED' && !payment.booking_id)) && <button type="button" disabled={command.busy}
        onClick={() => void command.submit(path + 'retry/', {}, payment.revision).then(result => {
          if (result) { setPayment(result); setRecheck(value => value + 1) }
        })}>{t('check_again')}</button>}
      {payment.booking_id && <p><Link to={'/app/appointments/' + payment.booking_id}>{t('appointment')}</Link></p>}
    </section>}
    <Link to="/app/wallet">{t('wallet')}</Link>
  </main>
}

export function WalletPayments({ tenantId }: { tenantId?: string }) {
  useTranslation()
  const navigate = useNavigate()
  const command = usePaymentCommand()
  const [capability, setCapability] = useState<Capability>()
  const [history, setHistory] = useState<Page>()
  const [amount, setAmount] = useState('')
  const [acknowledged, setAcknowledged] = useState(false)
  const [historyError, setHistoryError] = useState('')
  const [page, setPage] = useState('')
  const base = tenantId ? '/api/v1/tenants/' + tenantId + '/payments/' : '/api/v1/payments/me/'

  useEffect(() => {
    const controller = new AbortController()
    void client.tenantRequest<Capability>(base + 'top-ups/', { signal: controller.signal }).then(
      result => { if (!controller.signal.aborted) setCapability(result) }, () => undefined,
    )
    return () => controller.abort()
  }, [base])
  useEffect(() => {
    const controller = new AbortController()
    void client.tenantRequest<Page>(page || base, { signal: controller.signal }).then(
      result => { if (!controller.signal.aborted) { setHistory(result); setHistoryError('') } },
      failure => { if (!controller.signal.aborted) setHistoryError(paymentError(failure)) },
    )
    return () => controller.abort()
  }, [base, page])

  async function fund(event: FormEvent) {
    event.preventDefault()
    if (!capability?.enabled || !acknowledged) return
    const result = await command.submit(base + 'top-ups/', {
      amount_tomans: amount, accepted_terms: true, terms_version: capability.terms_version,
    })
    if (result) void navigate('/app/payments/' + result.id)
  }

  return <section className="tenant-panel" aria-label={t('top_up')}>
    <h2>{t('top_up')}</h2>
    {command.error && <p role="alert">{command.error}</p>}
    {capability?.enabled ? <form onSubmit={fund}>
      <label>{t('amount')} <input type="text" inputMode="numeric" pattern="[0-9]{6,8}" maxLength={8}
        value={amount} required onChange={event => setAmount(event.target.value)} /></label>
      <p>{t('limits', { minimum: money(capability.minimum_tomans), maximum: money(capability.maximum_tomans) })}</p>
      <p>{t(tenantId ? 'owner_top_up_terms' : 'personal_top_up_terms')}</p>
      <label><input type="checkbox" checked={acknowledged} required
        onChange={event => setAcknowledged(event.target.checked)} /> {t('accept_terms')}</label>
      <button type="submit" disabled={command.busy || !acknowledged}>{t('top_up')}</button>
    </form> : <p>{t('gateway_unavailable')}</p>}
    <h3>{t('history')}</h3>
    {historyError && <p role="alert">{historyError}</p>}
    {history?.results?.length === 0 && <p>{t('no_payments')}</p>}
    <ul className="tenant-list">{history?.results?.map(item => <li key={item.id}>
      <Link to={'/app/payments/' + item.id}><bdi>{money(item.amount_tomans)}</bdi> · <bdi>{formatTehran(item.created_at)}</bdi></Link>
      <State value={item} />
    </li>)}</ul>
    {history?.next && <button type="button" onClick={() => setPage(history.next!)}>{tr('wallets:more')}</button>}
  </section>
}
