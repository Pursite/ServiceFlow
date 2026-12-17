import { PageIntro } from '../../components/ui/PageIntro'
import { useEffect, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useParams, useSearchParams } from 'react-router'
import { AuthApiError, AuthClient } from '../auth/api/client'
import { errorMessage } from '../auth/api/errors'
import { useSession } from '../auth/hooks/session-context'
import { language, tr } from '../../i18n'
import { formatCount, formatDateTime, formatLocale } from '../../i18n/format'
import './reports.css'

const client = new AuthClient()
const t = (key: string) => tr('reports:' + key)
const uuid = /^[\da-f]{8}(?:-[\da-f]{4}){3}-[\da-f]{12}$/i

type Mode = 'customer' | 'provider' | 'tenant'
type Series = { date: string; count: number }
type Breakdown = { id?: string; label?: string; count: number; weekday?: number; hour?: number }
type Metric = number | string | { denominator: number; numerator: number; basis_points: number | null }
type MoneyRow = { group: string[]; count: number; amount_tomans: string }
type Summary = {
  period: { start: string; end: string }
  evaluated_at: string
  metrics: Record<string, Metric>
  series: { bookings: Series[] }
  breakdowns: Record<string, Breakdown[]>
  financial?: {
    payments: {
      verified: MoneyRow[]; applied: MoneyRow[]; failed: number; cancelled: number
      pending: number; unknown: number; verified_unapplied: number
    }
    wallet: null | {
      current: Record<string, string | boolean | null>; movements: MoneyRow[]
      compensation_assessed_tomans: string
    }
  }
}

type History = {
  next: string | null
  results: Record<string, string | null | boolean>[]
}
type Workspace = { id: string; name: string }

function dateLabel(date: string) {
  return new Intl.DateTimeFormat(formatLocale(), {
    dateStyle: 'medium', calendar: 'gregory', timeZone: 'UTC',
  }).format(new Date(date + 'T12:00:00Z'))
}

function tomans(amount: string) {
  return formatCount(BigInt(amount)) + ' ' + t('toman')
}

function metricValue(metric: Metric) {
  if (typeof metric === 'number') return formatCount(metric)
  if (typeof metric === 'string') return tomans(metric)
  if (metric.basis_points === null) return '—'
  return new Intl.NumberFormat(formatLocale(), { style: 'percent', maximumFractionDigits: 2 })
    .format(metric.basis_points / 10_000)
}

function Trend({ series }: { series: Series[] }) {
  const max = Math.max(1, ...series.map((row) => row.count))
  return <section className="tenant-panel report-trend">
    <h2>{t('booking_trend')}</h2>
    <div className="report-bars" aria-hidden="true">
      {series.map((point) => <span key={point.date} style={{ blockSize: (point.count * 100 / max) + '%' }} />)}
    </div>
    {series.length > 0 && <div className="report-axis" aria-hidden="true"><bdi>{dateLabel(series[0].date)}</bdi><bdi>{dateLabel(series[series.length - 1].date)}</bdi></div>}
    <details className="report-data">
      <summary>{t('trend_table')}</summary>
      <table><thead><tr><th scope="col">{t('date')}</th><th scope="col">{t('appointment_count')}</th></tr></thead>
        <tbody>{series.map((point) => <tr key={point.date}><th scope="row">{dateLabel(point.date)}</th>
          <td>{formatCount(point.count)}</td></tr>)}</tbody>
      </table>
    </details>
  </section>
}

function Operations({ breakdowns }: { breakdowns: Summary['breakdowns'] }) {
  const weekday = (day: number) => new Intl.DateTimeFormat(formatLocale(), { weekday: 'long', timeZone: 'UTC' })
    .format(new Date(Date.UTC(2026, 0, 3 + day)))
  return Object.entries(breakdowns).map(([name, rows]) => <section key={name} className="tenant-panel">
    <h2>{t(name)}</h2>
    {rows.length === 0 ? <p>{t('empty')}</p> : <ul>
      {rows.map((row) => <li key={row.id ?? row.weekday ?? row.hour}>
        <bdi>{row.label ?? (row.weekday !== undefined ? weekday(row.weekday) : formatCount(row.hour ?? 0))}</bdi>
        {' — '}{formatCount(row.count)}
      </li>)}
    </ul>}
  </section>)
}

function Amounts({ heading, rows }: { heading: string; rows: MoneyRow[] }) {
  return <div><h3>{heading}</h3>
    {rows.length === 0 ? <p>{t('empty')}</p> : <ul>{rows.map((row) => <li key={row.group.join('-')}>
      {row.group.map(t).join(' · ')} · {formatCount(row.count)} · <bdi>{tomans(row.amount_tomans)}</bdi>
    </li>)}</ul>}
  </div>
}

function Finance({ financial }: { financial: NonNullable<Summary['financial']> }) {
  const { verified, applied, ...outcomes } = financial.payments
  const wallet = financial.wallet
  return <section className="tenant-panel">
    <h2>{t('financial')}</h2>
    <Amounts heading={t('verified')} rows={verified} />
    <Amounts heading={t('applied')} rows={applied} />
    <dl className="report-metrics">{Object.entries(outcomes).map(([name, count]) => <div key={name}>
      <dt>{t(name)}</dt><dd>{formatCount(count)}</dd>
    </div>)}</dl>
    {wallet && <>
      <h3>{t('current_balances')}</h3>
      <dl className="report-metrics">
        {Object.entries(wallet.current).filter(([name]) => name.endsWith('_tomans') || name === 'financially_restricted').map(([name, value]) => <div key={name}>
          <dt>{t(name)}</dt><dd><bdi>{typeof value === 'string' ? tomans(value) : t(value ? 'yes' : 'no')}</bdi></dd>
        </div>)}
      </dl>
      <Amounts heading={t('wallet_movements')} rows={wallet.movements} />
      <p>{t('compensation_assessed_tomans')}{' · '}<bdi>{tomans(wallet.compensation_assessed_tomans)}</bdi></p>
    </>}
  </section>
}

const historyFields: Record<string, string[]> = {
  bookings: ['tenant_label', 'provider_label', 'state', 'starts_at', 'ends_at', 'total_tomans'],
  payments: ['intent__purpose', 'state', 'method', 'intent__amount_tomans', 'receipt__verified_at', 'receipt__paymentapplication__disposition'],
  wallet: ['kind', 'recorded_at', 'amount_tomans', 'compensation_tomans'],
  compensation: ['amount_tomans', 'assessed_at', 'due_at', 'settled_at'],
}

function DetailRows({ kind, rows }: { kind: string; rows: History['results'] }) {
  return <ul className="report-history">
    {rows.map((row) => <li key={String(row.id)}><dl>
      {historyFields[kind].map((name) => {
        const value = row[name]
        if (typeof value !== 'string') return null
        const text = name.endsWith('_tomans') ? tomans(value) : name.endsWith('_at') ? formatDateTime(value)
          : ['tenant_label', 'provider_label'].includes(name) ? value : t(value)
        return <div key={name}><dt>{t(name)}</dt><dd dir="auto">{text}</dd></div>
      })}
    </dl></li>)}
  </ul>
}

function Dashboard({ mode, workspace, initialTenant }: { mode: Mode; workspace?: string; initialTenant?: string }) {
  useTranslation()
  const locale = language()
  const { refreshSession } = useSession()
  const [tenants, setTenants] = useState<Workspace[]>([])
  const [selected, setSelected] = useState(initialTenant ?? '')
  const [period, setPeriod] = useState('monthly')
  const [query, setQuery] = useState('period=monthly')
  const [report, setReport] = useState<Summary>()
  const [history, setHistory] = useState<History>()
  const [kind, setKind] = useState('bookings')
  const [cursor, setCursor] = useState<string>()
  const [error, setError] = useState('')
  const [historyError, setHistoryError] = useState('')
  const [retry, setRetry] = useState(0)
  const revision = useRef(0)
  const path = workspace ? '/api/v1/tenants/' + workspace + '/reports/' : '/api/v1/reports/me/' + mode + '/'
  const ready = mode !== 'provider' || uuid.test(selected)
  const applied = query + (selected ? '&tenant_id=' + encodeURIComponent(selected) : '')

  useEffect(() => {
    if (mode === 'tenant') return
    const request = new AbortController()
    void client.tenantRequest<{ results: Workspace[] }>('/api/v1/tenants/me/workspaces/', {
      signal: request.signal,
    }).then((result) => { if (!request.signal.aborted) setTenants(result.results) }).catch(() => undefined)
    return () => request.abort()
  }, [mode])

  useEffect(() => {
    if (!ready) return
    const controller = new AbortController()
    const active = ++revision.current
    void client.tenantRequest<Summary>(path + '?' + applied, { signal: controller.signal }).then((value) => {
      if (!controller.signal.aborted && active === revision.current) { setReport(value); setError('') }
    }).catch((failure) => {
      if (controller.signal.aborted || active !== revision.current) return
      setReport(undefined)
      if (failure instanceof AuthApiError && [401, 403].includes(failure.status)) void refreshSession()
      setError(errorMessage(failure))
    })
    return () => controller.abort()
  }, [ready, path, applied, locale, refreshSession, retry])

  const showHistory = Boolean(report)
  useEffect(() => {
    if (!ready || !showHistory) return
    const controller = new AbortController()
    const filters = new URLSearchParams(applied)
    filters.set('kind', kind)
    if (cursor) filters.set('cursor', cursor)
    void client.tenantRequest<History>(path + 'history/?' + filters, { signal: controller.signal })
      .then((result) => { if (!controller.signal.aborted) { setHistory(result); setHistoryError('') } })
      .catch((failure) => {
        if (controller.signal.aborted) return
        setHistory(undefined); setHistoryError(errorMessage(failure))
        if (failure instanceof AuthApiError && [401, 403].includes(failure.status)) void refreshSession()
      })
    return () => controller.abort()
  }, [ready, showHistory, path, applied, kind, cursor, locale, refreshSession, retry])

  function clear() {
    revision.current++
    setReport(undefined); setHistory(undefined); setCursor(undefined)
    setKind('bookings'); setError(''); setHistoryError('')
    setRetry((value) => value + 1)
  }

  function apply(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const data = new FormData(event.currentTarget)
    const filters = new URLSearchParams({ period })
    for (const name of (period === 'custom' ? ['start', 'end'] : ['anchor'])) {
      const value = data.get(name)
      if (typeof value === 'string' && value) filters.set(name, value)
    }
    clear()
    setQuery(filters.toString())
  }

  return <main className="tenant-shell reports-page">
    <PageIntro title={t(mode + '_title')} description={t('calendar_policy')}
      actions={workspace && <Link to={'/app/businesses/' + workspace}>{tr('tenants:business_workspace')}</Link>} />
    {mode !== 'tenant' && (tenants.length > 0 || selected) && <label>{t('business')}
      <select value={selected} onChange={(event) => { clear(); setSelected(event.target.value) }}>
        <option value="">{t(mode === 'provider' ? 'choose_business' : 'all_businesses')}</option>
        {selected && !tenants.some((tenant) => tenant.id === selected) && <option value={selected}>{t('selected_business')}</option>}
        {tenants.map((tenant) => <option key={tenant.id} value={tenant.id}>{tenant.name}</option>)}
      </select>
    </label>}
    {!ready && <p>{t('choose_business')}</p>}
    <form className="tenant-panel report-filters" onSubmit={apply}>
      <label>{t('period')}<select value={period} onChange={(event) => setPeriod(event.target.value)}>
        {['weekly', 'monthly', 'yearly', 'custom'].map((name) => <option key={name} value={name}>{t(name)}</option>)}
      </select></label>
      {period === 'custom' ? <>
        <label>{t('start_date')}<input type="date" name="start" required /></label>
        <label>{t('end_date')}<input type="date" name="end" required /></label>
      </> : <label>{t('anchor_date')}<input type="date" name="anchor" /></label>}
      <button type="submit">{t('apply')}</button>
    </form>
    {error && <p role="alert">{error} <button type="button" onClick={clear}>{tr('common:try_again')}</button></p>}
    {ready && !error && !report && <p role="status">{t('loading')}</p>}
    {report && <>
      <p className="report-period"><bdi>{dateLabel(report.period.start)}</bdi> – <bdi>{dateLabel(report.period.end)}</bdi> ({t('exclusive_end')})</p>
      <section className="tenant-panel"><h2>{t('summary')}</h2>
        <p>{t('past_definition')}</p>
        <dl className="report-metrics">{Object.entries(report.metrics).map(([name, value]) => <div key={name}>
          <dt>{t(name)}</dt><dd><bdi>{metricValue(value)}</bdi></dd>
        </div>)}</dl>
      </section>
      <Trend series={report.series.bookings} />
      <Operations breakdowns={report.breakdowns} />
      {report.financial && <Finance financial={report.financial} />}
      <section className="tenant-panel"><h2>{t('history')}</h2>
        {report.financial && <label>{t('history_kind')}<select value={kind} onChange={(event) => {
          setHistory(undefined); setCursor(undefined); setKind(event.target.value)
        }}>{Object.keys(historyFields).map((name) => <option key={name} value={name}>{t(name)}</option>)}</select></label>}
        {historyError && <p role="alert">{historyError}</p>}
        {!history && !historyError && <p role="status">{t('loading')}</p>}
        {history?.results.length === 0 && <p>{t('empty')}</p>}
        {history && <DetailRows kind={kind} rows={history.results} />}
        {cursor && <button type="button" onClick={() => { setHistory(undefined); setCursor(undefined) }}>{t('first_page')}</button>}
        {history?.next && <button type="button" onClick={() => { setCursor(history.next ?? undefined); setHistory(undefined) }}>{t('next')}</button>}
      </section>
    </>}
  </main>
}

export function Reports({ mode }: { mode: Mode }) {
  const { workspaceId } = useParams()
  const [params] = useSearchParams()
  const initialTenant = params.get('tenant') ?? undefined
  return <Dashboard key={mode + ':' + (workspaceId ?? '') + ':' + (initialTenant ?? '')} mode={mode}
    workspace={workspaceId} initialTenant={initialTenant && uuid.test(initialTenant) ? initialTenant : undefined} />
}
