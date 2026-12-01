import { useCallback, useEffect, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useParams } from 'react-router'
import { language, tr } from '../../i18n'
import { formatCount } from '../../i18n/format'
import { AuthApiError } from '../auth/api/client'
import { formatTehran, utcFromWall } from '../tenants/scheduling-time'
import {
  appointmentPath, bookingClient, bookingError, bookingPath, useBookingCommand,
} from './client'
import type { Appointment, Page, Summary } from './client'

const t = (id: string, options?: Record<string, string>) => tr('bookings:' + id, options)

type Change = {
  id: string
  type: 'CANCEL' | 'RESCHEDULE'
  state: 'PENDING' | 'ACCEPTED' | 'REJECTED' | 'WITHDRAWN' | 'EXPIRED' | 'SUPERSEDED'
  original_starts_at: string
  proposed_starts_at: string | null
  reason: string
  deadline: string
  is_proposer: boolean
}

function Window({ item }: {item: Summary}) {
  return <p><bdi>{formatTehran(item.starts_at)} – {formatTehran(item.ends_at)}</bdi> · {t(item.phase.toLowerCase())}</p>
}

function Pages({ page, move }: {page: Page<unknown>; move: (path: string) => void}) {
  return <div className="tenant-actions">
    {page.previous && <button type="button" onClick={() => move(page.previous!)}>{t('previous')}</button>}
    {page.next && <button type="button" onClick={() => move(page.next!)}>{t('next')}</button>}
  </div>
}

export function AppointmentList({ tenantId }: {tenantId?: string}) {
  useTranslation()
  const [role, setRole] = useState('customer')
  const [view, setView] = useState('upcoming')
  const [page, setPage] = useState<Page<Appointment | Summary>>()
  const [error, setError] = useState('')
  const [working, setWorking] = useState(false)
  const [range, setRange] = useState({ from: '', to: '', provider: '' })
  const post = useBookingCommand()
  const sequence = useRef({ latest: 0 })
  const locale = language()
  const base = tenantId ? `/api/v1/tenants/${tenantId}/bookings/` : bookingPath + 'me/' + role + '/'
  const query = new URLSearchParams({ view, ...Object.fromEntries(Object.entries(range).filter(([, value]) => value)) })
  const endpoint = base + '?' + query

  const load = useCallback(async (path: string) => {
    const attempt = ++sequence.current.latest
    try {
      const result = await bookingClient.tenantRequest<Page<Appointment | Summary>>(path)
      if (attempt === sequence.current.latest) { setPage(result); setError('') }
    } catch (failure) {
      if (attempt === sequence.current.latest) setError(bookingError(failure))
    }
  }, [])

  useEffect(() => {
    const counter = sequence.current
    void load(endpoint)
    return () => { counter.latest++ }
  }, [endpoint, load, locale])

  async function recover(item: Summary) {
    if (!window.confirm(t('confirm_cancel'))) return
    setWorking(true)
    try {
      await post(base + item.id + '/recovery-cancellation/', {}, item.revision)
      await load(endpoint)
    } catch (failure) { setError(bookingError(failure)) }
    finally { setWorking(false) }
  }

  return <section className="tenant-panel">
    <h2>{t(tenantId ? 'business' : 'appointments')}</h2>
    {!tenantId && <div className="tenant-actions">
      <button type="button" aria-pressed={role === 'customer'} onClick={() => {setRole('customer'); setView('upcoming')}}>{t('customer_view')}</button>
      <button type="button" aria-pressed={role === 'provider'} onClick={() => {setRole('provider'); setView('upcoming')}}>{t('provider_view')}</button>
    </div>}
    <label>{t('view')}<select value={view} onChange={(event) => setView(event.target.value)}>
      {(tenantId || role === 'provider' ? ['upcoming', 'past', 'cancelled'] : ['upcoming', 'past', 'cancelled', 'held', 'expired'])
        .map((option) => <option value={option} key={option}>{t(option)}</option>)}
    </select></label>
    <form className="tenant-actions" onSubmit={(event) => {
      event.preventDefault()
      const fields = new FormData(event.currentTarget)
      setRange({ from: String(fields.get('from') ?? ''), to: String(fields.get('to') ?? ''),
        provider: String(fields.get('provider') ?? '') })
    }}>
      <label>{t('from')}<input type="date" name="from" /></label>
      <label>{t('to')}<input type="date" name="to" /></label>
      {tenantId && <label>{t('provider_reference')}<input name="provider" maxLength={36} dir="ltr" /></label>}
      <button type="submit">{t('apply_filters')}</button>
    </form>
    {error && <p role="alert">{error} <button type="button" onClick={() => void load(endpoint)}>{t('refresh')}</button></p>}
    {!page && !error && <p role="status">{t('loading')}</p>}
    {page && <>
      {page.results.length === 0 && <p>{t('empty')}</p>}
      <ul className="tenant-list">{page.results.map((item) => <li key={item.id}>
        {'tenant_label' in item ? <strong><bdi>{item.tenant_label}</bdi></strong> : <strong><bdi>{item.id.slice(0, 8)}</bdi></strong>}
        {item.provider_label && <span><bdi>{item.provider_label}</bdi></span>}
        <Window item={item} />
        {tenantId ? item.can_recover && <button type="button" disabled={working} onClick={() => void recover(item)}>{t('recover')}</button>
          : <Link to={appointmentPath + '/' + item.id}>{t('details')}</Link>}
      </li>)}</ul>
      <Pages page={page} move={(path) => void load(path)} />
    </>}
  </section>
}

function HoldCountdown({ expires, refresh }: {expires: string; refresh: () => void}) {
  const [now, setNow] = useState(Date.now)
  useEffect(() => {
    const deadline = Date.parse(expires)
    const clock = window.setInterval(() => {
      const current = Date.now()
      setNow(current)
      if (current >= deadline) {
        window.clearInterval(clock)
        refresh()
      }
    }, 1000)
    return () => window.clearInterval(clock)
  }, [expires, refresh])
  const seconds = Math.max(0, Math.ceil((Date.parse(expires) - now) / 1000))
  return seconds ? <p>{t('hold_countdown', { seconds: formatCount(seconds) })}</p> : <p role="status">{t('expired')}</p>
}

function AppointmentDetail({ id }: {id: string}) {
  useTranslation()
  const [appointment, setAppointment] = useState<Appointment>()
  const [changes, setChanges] = useState<Page<Change>>()
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [busy, setBusy] = useState(false)
  const [kind, setKind] = useState<'CANCEL' | 'RESCHEDULE'>('RESCHEDULE')
  const post = useBookingCommand()
  const path = bookingPath + id + '/'
  const locale = language()
  const load = useCallback(async () => {
    const current = await bookingClient.tenantRequest<Appointment>(path)
    setAppointment(current)
    if (current.has_request_history) {
      setChanges(await bookingClient.tenantRequest<Page<Change>>(path + 'change-requests/'))
    }
  }, [path])
  const refresh = useCallback(() => {
    void load().catch((failure) => setError(bookingError(failure)))
  }, [load])
  useEffect(() => {
    refresh()
  }, [refresh, locale])

  async function mutate(target: string, body: object = {}) {
    if (!appointment) return
    setBusy(true); setError(''); setNotice('')
    try {
      await post(path + target, body, appointment.revision)
      await load()
      setNotice(t('saved'))
    } catch (failure) {
      setError(bookingError(failure))
      if (failure instanceof AuthApiError && failure.status === 412) {
        await load().catch(() => undefined)
      }
    } finally { setBusy(false) }
  }

  function propose(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const fields = new FormData(event.currentTarget)
    const reason = String(fields.get('reason') ?? '')
    if (kind === 'CANCEL') {
      void mutate('change-requests/', {type: kind, reason})
      return
    }
    const start = utcFromWall(String(fields.get('new_time') ?? ''), false)
    if (!start) { setError(t('invalid_time')); return }
    void mutate('change-requests/', {type: kind, reason, proposed_starts_at: start})
  }

  if (!appointment) return error ? <p role="alert">{error}</p> : <p role="status">{t('loading')}</p>
  const pending = changes?.results.some((change) => change.state === 'PENDING')
  return <section className="tenant-panel">
    <h2><bdi>{appointment.tenant_label}</bdi></h2>
    {error && <p role="alert">{error} <button type="button" onClick={() => void load().catch((failure) => setError(bookingError(failure)))}>{t('refresh')}</button></p>}
    {notice && <p role="status">{notice}</p>}
    {appointment.provider_label && <p><bdi>{appointment.provider_label}</bdi></p>}
    <Window item={appointment} />
    <p>{t('original_time')} <bdi>{formatTehran(appointment.original_starts_at)}</bdi></p>
    <h3>{t('accepted_services')}</h3>
    <ol>{appointment.items.map((item, index) => <li key={index}>
      <strong><bdi>{item.name}</bdi></strong>
      {item.description && <p dir="auto">{item.description}</p>}
      <span><bdi>{formatCount(item.duration_minutes)}</bdi> {t('minutes')} · <bdi>{formatCount(BigInt(item.price_tomans))}</bdi> {tr('catalog:toman')}</span>
    </li>)}</ol>
    <p>{t('total')} <bdi>{formatCount(BigInt(appointment.total_tomans))}</bdi> {tr('catalog:toman')}</p>
    {appointment.hold_expires_at && <><HoldCountdown expires={appointment.hold_expires_at} refresh={refresh} /><p>{t('preview_hold')}</p></>}
    <div className="tenant-actions">
      {appointment.allowed_actions.includes('release') && <button type="button" disabled={busy} onClick={() => void mutate('release/')}>{t('release')}</button>}
      {appointment.allowed_actions.includes('cancel') && <button type="button" disabled={busy} onClick={() => {
        if (window.confirm(t('confirm_cancel'))) void mutate('cancel/')
      }}>{t('cancel_unilateral')}</button>}
    </div>
    {appointment.has_request_history && <>
      <h3>{t('requests')}</h3>
      {changes?.results.map((change) => <article className="tenant-panel" key={change.id}>
        <strong>{t(change.type === 'CANCEL' ? 'cancel_request' : 'move_request')}</strong> · {t('request_' + change.state.toLowerCase())}
        <p>{t('original_time')} <bdi>{formatTehran(change.original_starts_at)}</bdi></p>
        {change.proposed_starts_at && <p>{t('proposed_time')} <bdi>{formatTehran(change.proposed_starts_at)}</bdi></p>}
        {change.reason && <p dir="auto">{change.reason}</p>}
        {change.state === 'PENDING' && <>
          <p>{t('deadline')} <bdi>{formatTehran(change.deadline)}</bdi></p>
          <div className="tenant-actions">
            {change.is_proposer ? <button type="button" disabled={busy} onClick={() => void mutate(`change-requests/${change.id}/withdraw/`)}>{t('withdraw')}</button> : <>
              <button type="button" disabled={busy} onClick={() => void mutate(`change-requests/${change.id}/decision/`, {decision: 'ACCEPT'})}>{t('accept')}</button>
              <button type="button" disabled={busy} onClick={() => void mutate(`change-requests/${change.id}/decision/`, {decision: 'REJECT'})}>{t('reject')}</button>
            </>}
          </div>
        </>}
      </article>)}
      {changes && <Pages page={changes} move={(page) => {
        void bookingClient.tenantRequest<Page<Change>>(page).then(setChanges).catch((failure) => setError(bookingError(failure)))
      }} />}
      {appointment.allowed_actions.includes('request') && !pending && <form className="tenant-panel" onSubmit={propose}>
        <label>{t('request_type')}<select value={kind} onChange={(event) => setKind(event.target.value === 'CANCEL' ? 'CANCEL' : 'RESCHEDULE')}>
          <option value="RESCHEDULE">{t('move_request')}</option><option value="CANCEL">{t('cancel_request')}</option>
        </select></label>
        {kind === 'RESCHEDULE' && <label>{t('proposed_time_tehran')}<input type="datetime-local" name="new_time" required /></label>}
        <label>{t('reason')}<textarea name="reason" maxLength={240} /></label>
        <button type="submit" disabled={busy}>{t('send_request')}</button>
      </form>}
    </>}
  </section>
}

export function Appointments() {
  useTranslation()
  const { bookingId } = useParams()
  return <main className="tenant-shell">
    <nav><Link to="/app">{tr('tenants:account')}</Link><Link to={appointmentPath}>{t('appointments')}</Link></nav>
    {bookingId ? <AppointmentDetail key={bookingId} id={bookingId} /> : <AppointmentList />}
  </main>
}
