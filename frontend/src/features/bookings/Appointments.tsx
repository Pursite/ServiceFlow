import { BookingPayment } from '../payments/Payments'
import { useCallback, useEffect, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useParams } from 'react-router'
import { language, tr } from '../../i18n'
import { CalendarDays } from 'lucide-react'
import { PageIntro } from '../../components/ui/PageIntro'
import { ConfirmDialog } from '../../components/ui/ConfirmDialog'
import { formatCount } from '../../i18n/format'
import { AuthApiError } from '../auth/api/client'
import { useSession } from '../auth/hooks/session-context'
import { formatTehran, utcFromWall } from '../tenants/scheduling-time'
import {
  appointmentPath, bookingAccessLost, bookingClient, bookingError, bookingPath, useBookingCommand,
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
  revision: string
}

function Window({ item }: {item: Summary}) {
  return <div className="appointment-window"><CalendarDays size={16} aria-hidden="true" />
    <bdi>{formatTehran(item.starts_at)} – {formatTehran(item.ends_at)}</bdi>
    <span className="sf-status" data-status={item.state}>{t(item.phase.toLowerCase())}</span>
  </div>
}

function Pages({ page, move, disabled }: {page: Page<unknown>; move: (path: string) => void; disabled: boolean}) {
  return <div className="tenant-actions">
    {page.previous && <button type="button" disabled={disabled} onClick={() => move(page.previous!)}>{t('previous')}</button>}
    {page.next && <button type="button" disabled={disabled} onClick={() => move(page.next!)}>{t('next')}</button>}
  </div>
}

export function AppointmentList({ tenantId }: {tenantId?: string}) {
  useTranslation()
  const { refreshSession } = useSession()
  const [role, setRole] = useState('customer')
  const [view, setView] = useState('upcoming')
  const [result, setResult] = useState<{ scope: string; page: Page<Appointment | Summary> }>()
  const [failure, setFailure] = useState<{ scope: string; cause: unknown; retryPath: string }>()
  const [working, setWorking] = useState(false)
  const [recovery, setRecovery] = useState<Summary>()
  const [loading, setLoading] = useState(false)
  const [range, setRange] = useState({ from: '', to: '', provider: '' })
  const post = useBookingCommand()
  const sequence = useRef({ latest: 0, pagePath: '', writing: false })
  const locale = language()
  const base = tenantId ? `/api/v1/tenants/${tenantId}/bookings/` : bookingPath + 'me/' + role + '/'
  const query = new URLSearchParams({ view, ...Object.fromEntries(Object.entries(range).filter(([, value]) => value)) })
  const endpoint = base + '?' + query
  const scope = endpoint + ':' + locale
  const page = result?.scope === scope ? result.page : undefined
  const error = failure?.scope === scope ? failure : undefined

  const load = useCallback(async (path: string) => {
    const requests = sequence.current
    if (requests.pagePath === path) return
    const attempt = ++requests.latest
    requests.pagePath = path
    setLoading(true)
    try {
      const result = await bookingClient.tenantRequest<Page<Appointment | Summary>>(path)
      if (attempt === requests.latest) { setResult({ scope, page: result }); setFailure(undefined) }
    } catch (failure) {
      if (attempt !== requests.latest) return
      const accessLost = bookingAccessLost(failure)
      if (accessLost) {
        setResult(undefined)
        void refreshSession()
      }
      setFailure({ scope, cause: failure, retryPath: accessLost ? endpoint : path })
    } finally {
      if (attempt === requests.latest) { requests.pagePath = ''; setLoading(false) }
    }
  }, [endpoint, scope, refreshSession])

  useEffect(() => {
    const counter = sequence.current
    void load(endpoint)
    return () => { counter.latest++; counter.pagePath = '' }
  }, [endpoint, load])

  async function recover(item: Summary) {
    const requests = sequence.current
    if (requests.writing) return
    requests.writing = true
    const attempt = requests.latest
    setWorking(true)
    try {
      await post(base + item.id + '/recovery-cancellation/', {}, item.revision)
      if (attempt === requests.latest) await load(endpoint)
    } catch (failure) {
      if (attempt !== requests.latest) return
      if (bookingAccessLost(failure)) {
        setResult(undefined)
        void refreshSession()
      }
      setFailure({ scope, cause: failure, retryPath: endpoint })
    } finally { requests.writing = false; setWorking(false) }
  }

  return <section className="tenant-panel appointment-list">
    {recovery && <ConfirmDialog title={t('recover')} message={t('confirm_cancel')} dismiss={() => setRecovery(undefined)}
      confirm={() => { setRecovery(undefined); void recover(recovery) }} />}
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
    {error && <p role="alert">{bookingError(error.cause)} <button type="button" onClick={() => void load(error.retryPath)}>{t('refresh')}</button></p>}
    {!page && !error && <p role="status">{t('loading')}</p>}
    {page && <>
      {page.results.length === 0 && <p>{t('empty')}</p>}
      <ul className="tenant-list">{page.results.map((item) => <li key={item.id}>
        {'tenant_label' in item ? <strong><bdi>{item.tenant_label}</bdi></strong> : <strong><bdi>{item.id.slice(0, 8)}</bdi></strong>}
        {item.provider_label && <span><bdi>{item.provider_label}</bdi></span>}
        {!tenantId && role === 'provider' && 'participant_role' in item && item.participant_role === 'PROVIDER'
          && item.customer_name && <span>{t('customer_name')} <bdi>{item.customer_name}</bdi></span>}
        <Window item={item} />
        {tenantId ? item.can_recover && <button type="button" disabled={working} onClick={() => setRecovery(item)}>{t('recover')}</button>
          : <Link to={appointmentPath + '/' + item.id}>{t('details')}</Link>}
      </li>)}</ul>
      <Pages page={page} move={(path) => void load(path)} disabled={loading || working} />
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
  const locale = language()
  const { refreshSession } = useSession()
  const [appointment, setAppointment] = useState<Appointment>()
  const [changes, setChanges] = useState<Page<Change>>()
  const [failure, setFailure] = useState<{ kind: 'time' } | { kind: 'request'; cause: unknown }>()
  const [saved, setSaved] = useState(false)
  const [busy, setBusy] = useState(false)
  const [reading, setReading] = useState(false)
  const [cancelIntent, setCancelIntent] = useState<Pick<Appointment, 'id' | 'revision'>>()
  const [kind, setKind] = useState<'CANCEL' | 'RESCHEDULE'>('RESCHEDULE')
  const post = useBookingCommand()
  const path = bookingPath + id + '/'
  const sequence = useRef({ latest: 0, pagePath: '', writing: false, active: true, detailLocale: '' })
  const reportFailure = useCallback((failure: unknown) => {
    if (bookingAccessLost(failure)) {
      setAppointment(undefined)
      setChanges(undefined)
      setSaved(false)
      setCancelIntent(undefined)
      void refreshSession()
    }
    setFailure({ kind: 'request', cause: failure })
  }, [refreshSession])
  const load = useCallback(async () => {
    const requests = sequence.current
    const attempt = ++requests.latest
    requests.pagePath = ''
    setReading(true)
    try {
      let mismatches = 0
      while (attempt === requests.latest) {
        const requestLocale = requests.detailLocale = language()
        const current = await bookingClient.tenantRequest<Appointment>(path)
        if (attempt !== requests.latest) return false
        const history = current.has_request_history
          ? await bookingClient.tenantRequest<Page<Change>>(path + 'change-requests/')
          : undefined
        if (attempt !== requests.latest) return false
        if (requestLocale !== language()) {
          mismatches = 0
          continue
        }
        if (history?.results.some((change) => change.revision !== current.revision)) {
          if (++mismatches < 2) continue
          throw new AuthApiError('stale_revision', 412)
        }
        setAppointment(current)
        setChanges(history)
        setFailure(undefined)
        return true
      }
    } catch (failure) {
      if (attempt === requests.latest) reportFailure(failure)
    } finally {
      if (attempt === requests.latest) setReading(false)
    }
    return false
  }, [path, reportFailure])
  const refresh = useCallback(() => {
    if (!sequence.current.writing) void load()
  }, [load])
  useEffect(() => {
    const requests = sequence.current
    requests.active = true
    return () => { requests.active = false; requests.latest++; requests.detailLocale = '' }
  }, [])
  useEffect(() => {
    // A write reloads the detail itself. If it fails before reloading, retry the
    // translated read as soon as the write finishes.
    if (!busy && !sequence.current.writing && sequence.current.detailLocale !== locale) void load()
  }, [busy, locale, load])

  async function moveHistory(url: string) {
    const requests = sequence.current
    if (!appointment || requests.writing || requests.pagePath === url) return
    const attempt = ++requests.latest
    requests.pagePath = url
    setReading(true)
    try {
      const history = await bookingClient.tenantRequest<Page<Change>>(url)
      if (attempt !== requests.latest) return
      if (history.results.some((change) => change.revision !== appointment.revision)) {
        await load()
      } else {
        setChanges(history)
        setFailure(undefined)
      }
    } catch (failure) {
      if (attempt === requests.latest) reportFailure(failure)
    } finally {
      if (attempt === requests.latest) { requests.pagePath = ''; setReading(false) }
    }
  }

  async function mutate(target: string, body: object = {}, reviewed: Pick<Appointment, 'id' | 'revision'> | undefined = appointment) {
    const requests = sequence.current
    if (!reviewed || reviewed.id !== id || requests.writing) return
    requests.writing = true
    requests.latest++
    requests.pagePath = ''
    setReading(false)
    setBusy(true); setFailure(undefined); setSaved(false)
    try {
      await post(path + target, body, reviewed.revision)
      if (requests.active && await load() && requests.active) setSaved(true)
    } catch (failure) {
      if (!requests.active) return
      if (failure instanceof AuthApiError && [409, 412].includes(failure.status)
        && !bookingAccessLost(failure)) {
        if (await load()) reportFailure(failure)
      } else {
        reportFailure(failure)
      }
    } finally { requests.writing = false; if (requests.active) setBusy(false) }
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
    if (!start) { setFailure({ kind: 'time' }); return }
    void mutate('change-requests/', {type: kind, reason, proposed_starts_at: start})
  }

  const error = failure?.kind === 'time' ? t('invalid_time') : failure ? bookingError(failure.cause) : ''
  if (!appointment) return error
    ? <p role="alert">{error} <button type="button" onClick={refresh}>{t('refresh')}</button></p>
    : <p role="status">{t('loading')}</p>
  return <section className="tenant-panel appointment-detail">
    {cancelIntent && <ConfirmDialog title={t('cancel_unilateral')} message={t('confirm_cancel')}
      dismiss={() => setCancelIntent(undefined)} confirm={() => { setCancelIntent(undefined); void mutate('cancel/', {}, cancelIntent) }} />}
    <h2><bdi>{appointment.tenant_label}</bdi></h2>
    {error && <p role="alert">{error} <button type="button" disabled={busy} onClick={refresh}>{t('refresh')}</button></p>}
    {saved && <p role="status">{t('saved')}</p>}
    {appointment.provider_label && <p><bdi>{appointment.provider_label}</bdi></p>}
    {appointment.participant_role === 'PROVIDER' && appointment.customer_name
      && <p>{t('customer_name')} <bdi>{appointment.customer_name}</bdi></p>}
    <Window item={appointment} />
    <p>{t('original_time')} <bdi>{formatTehran(appointment.original_starts_at)}</bdi></p>
    <h3>{t('accepted_services')}</h3>
    <ol className="appointment-items">{appointment.items.map((item, index) => <li key={index}>
      <strong><bdi>{item.name}</bdi></strong>
      {item.description && <p dir="auto">{item.description}</p>}
      <span><bdi>{formatCount(item.duration_minutes)}</bdi> {t('minutes')} · <bdi>{formatCount(BigInt(item.price_tomans))}</bdi> {tr('catalog:toman')}</span>
    </li>)}</ol>
    <p className="booking-total">{t('total')} <strong><bdi>{formatCount(BigInt(appointment.total_tomans))} {tr('catalog:toman')}</bdi></strong></p>
    {appointment.hold_expires_at && (appointment.checkout_supported
      ? <BookingPayment key={appointment.id} bookingId={appointment.id} refresh={refresh} />
      : <><HoldCountdown expires={appointment.hold_expires_at} refresh={refresh} /><p>{t('preview_hold')}</p></>)}
    <div className="tenant-actions">
      {appointment.allowed_actions.includes('release') && <button type="button" disabled={busy} onClick={() => void mutate('release/')}>{t('release')}</button>}
      {appointment.allowed_actions.includes('cancel') && <button type="button" disabled={busy}
        onClick={() => setCancelIntent({ id: appointment.id, revision: appointment.revision })}>{t('cancel_unilateral')}</button>}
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
      {changes && <Pages page={changes} move={(page) => void moveHistory(page)} disabled={busy || reading} />}
      {appointment.allowed_actions.includes('request') && <form className="tenant-panel" onSubmit={propose}>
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
  return <main className="tenant-shell appointments-page">
    <PageIntro title={t(bookingId ? 'details' : 'appointments')}
      actions={bookingId && <Link to={appointmentPath}>{t('appointments')}</Link>} />
    {bookingId ? <AppointmentDetail key={bookingId} id={bookingId} /> : <AppointmentList />}
  </main>
}
