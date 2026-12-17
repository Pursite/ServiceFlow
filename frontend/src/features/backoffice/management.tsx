import { ConfirmDialog } from '../../components/ui/ConfirmDialog'
import { useCallback, useEffect, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { Link, Navigate, useOutletContext, useParams } from 'react-router'
import { formatCount, formatDate, formatDateTime } from '../../i18n/format'
import { tr } from '../../i18n'
import { api, isDenied, message, ownerRoot, pageURL, supportRoot, t, workspace } from './api'
import type { Page, Row } from './api'
import type { Access } from './ticket-workspace'
import { useRefresh } from './useRefresh'
import { Records, RowFields, SecretFields, fieldLabel, scalar } from './widgets'

const resources = ['customers', 'tenants', 'bookings', 'payments', 'wallets', 'support-members']
const relations: Record<string, string[]> = {
  customers: ['bookings', 'payments', 'wallet', 'compensation', 'tickets'],
  tenants: ['members', 'services', 'scheduling', 'bookings', 'payments', 'wallet', 'compensation'],
  bookings: ['events', 'change-requests'],
  payments: ['attempts', 'reconciliation'],
  wallets: ['transactions', 'reservations', 'compensation'],
  'support-members': ['grant-history'],
}
const listFields: Record<string, string[]> = {
  customers: ['id', 'first_name', 'last_name', 'email', 'is_active'],
  tenants: ['id', 'name', 'status', 'published'],
  bookings: ['id', 'tenant_id', 'starts_at', 'state', 'total_tomans'],
  payments: ['id', 'purpose', 'amount_tomans', 'attempt_state', 'created_at'],
  wallets: ['id', 'user_id', 'tenant_id'],
  'support-members': ['id', 'first_name', 'last_name', 'status', 'active_workload'],
}

function ReadState({ loading, error }: { loading: boolean; error: string }) {
  return <>{error && <p role="alert">{error}</p>}{loading && !error && <p role="status">{t('loading')}</p>}</>
}

function PeriodFilters({ onApply }: { onApply: (value: string) => void }) {
  const [kind, setKind] = useState('monthly')
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const fields = new FormData(event.currentTarget)
    const query = new URLSearchParams({ period: kind })
    for (const field of kind === 'custom' ? ['start', 'end'] : ['anchor']) {
      const value = fields.get(field)
      if (value) query.set(field, String(value))
    }
    onApply('?' + query)
  }
  return <form className="backoffice-filters" onSubmit={submit}>
    <label>{t('period')}<select value={kind} onChange={event => setKind(event.target.value)}>
      {['weekly', 'monthly', 'yearly', 'custom'].map(value => <option key={value} value={value}>{t(value)}</option>)}
    </select></label>
    {kind === 'custom' ? <>
      <label>{t('from')}<input name="start" type="date" required /></label>
      <label>{t('to')}<input name="end" type="date" required /></label>
    </> : <label>{t('anchor')}<input name="anchor" type="date" /></label>}
    <button>{t('apply')}</button>
  </form>
}

export function Dashboard() {
  const { role, denied } = useOutletContext<Access>()
  const [period, setPeriod] = useState('')
  const owner = role === 'SITE_OWNER'
  const load = useCallback((signal: AbortSignal) => api.tenantRequest<Row>(
    owner ? ownerRoot + 'dashboard/' + period : supportRoot + 'workspace/', { signal },
  ), [owner, period])
  const result = useRefresh(load, denied, owner ? 0 : 15_000)
  const data = result.data
  return <section>
    <h1>{t('dashboard')}</h1>
    {owner && <PeriodFilters onApply={setPeriod} />}
    <ReadState loading={!data} error={result.error} />
    {data && (owner ? <><div className="backoffice-metrics">
      {['accounts', 'tenants', 'bookings', 'tickets', 'support', 'payments', 'compensation'].map(key =>
        <article className="backoffice-card" key={key}><h2>{t(key)}</h2><RowFields row={data[key] as Row} /></article>)}
    </div>
      {Array.isArray(data.booking_series) && <BookingSeries rows={data.booking_series as Row[]} />}
    </> : <>
      <div className="backoffice-metrics">
        {Object.entries(data).filter(([key]) => key !== 'evaluated_at').map(([key, value]) =>
          <article className="backoffice-card" key={key}><h2>{t(key)}</h2><p>{typeof value === 'number' ? formatCount(value) : ''}</p></article>)}
      </div>
      <Link to={workspace(role) + '/tickets'}>{t('tickets')}</Link>
      <Link to={workspace(role) + '/performance'}>{t('performance')}</Link>
    </>)}
  </section>
}

function BookingSeries({ rows }: { rows: Row[] }) {
  const high = Math.max(1, ...rows.map(row => Number(row.count)))
  return <article className="backoffice-card">
    <h2>{t('appointment_trend')}</h2>
    {!rows.length ? <p>{t('empty')}</p> : <ul className="backoffice-chart" tabIndex={0} aria-label={t('appointment_trend')}>
      {rows.map(row => <li key={String(row.date)}>
        <bdi>{formatDate(String(row.date) + 'T12:00:00Z')}</bdi>
        <meter min={0} max={high} value={Number(row.count)} aria-label={t('appointment_count')} />
        <bdi>{formatCount(Number(row.count))}</bdi>
      </li>)}
    </ul>}
  </article>
}

export function Directory() {
  const { resource = '' } = useParams()
  const { role } = useOutletContext<Access>()
  if (role !== 'SITE_OWNER' || !resources.includes(resource)) return <Navigate to={workspace(role)} replace />
  return <DirectoryPage key={resource} resource={resource} />
}

const statuses: Record<string, string[]> = {
  customers: ['ACTIVE', 'INACTIVE', 'RETIRED'],
  tenants: ['DRAFT', 'PENDING_REVIEW', 'APPROVED', 'REJECTED', 'SUSPENDED', 'ARCHIVED'],
  'support-members': ['ACTIVE', 'DISABLED', 'REVOKED'],
}

function DirectoryPage({ resource }: { resource: string }) {
  const { denied } = useOutletContext<Access>()
  const [search, setSearch] = useState('')
  const [cursor, setCursor] = useState('')
  const path = ownerRoot + resource + '/' + search
  const load = useCallback((signal: AbortSignal) => api.tenantRequest<Page>(
    cursor ? pageURL(path, cursor) : path, { signal },
  ), [path, cursor])
  const result = useRefresh(load, denied)
  function apply(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const params = new URLSearchParams()
    for (const [key, value] of new FormData(event.currentTarget).entries()) {
      if (typeof value === 'string' && value.trim()) params.set(key, value.trim())
    }
    setCursor('')
    setSearch('?' + params)
  }
  return <section>
    <h1>{t(resource)}</h1>
    <form className="backoffice-filters" onSubmit={apply}>
      {statuses[resource] ? <>
        <label>{t('search')}<input name="q" maxLength={120} /></label>
        <label>{t('status')}<select name="status"><option value="">{t('all')}</option>{statuses[resource].map(value => <option key={value} value={value}>{value === 'ACTIVE' ? t('ACTIVE') : scalar('', value)}</option>)}</select></label>
      </> : <label>{t('identifier')}<input name="id" maxLength={36} dir="ltr" /></label>}
      {resource === 'support-members' && <label>{t('eligible')}<select name="eligible"><option value="">{t('all')}</option><option value="true">{t('yes')}</option><option value="false">{t('no')}</option></select></label>}
      {['bookings', 'payments', 'wallets'].includes(resource) && <label>{t('tenant')}<input name="tenant_id" maxLength={36} dir="ltr" /></label>}
      {['bookings', 'payments'].includes(resource) && <>
        <label>{t('from')}<input name="from" type="date" /></label><label>{t('to')}<input name="to" type="date" /></label>
      </>}
      <button>{t('apply')}</button>
    </form>
    <ReadState loading={!result.data} error={result.error} />
    {result.data?.results.length === 0 && <p>{t('empty')}</p>}
    {!!result.data?.results.length && <div className="backoffice-table" role="region" aria-label={t(resource)} tabIndex={0}><table>
      <thead><tr>{listFields[resource].map(key => <th scope="col" key={key}><bdi>{fieldLabel(key)}</bdi></th>)}</tr></thead>
      <tbody>{result.data.results.map(row => <tr key={String(row.id)}>{listFields[resource].map(key => <td key={key}>
        {key === 'id' ? <Link to={String(row.id)}><bdi>{String(row.id)}</bdi></Link> : <bdi>{scalar(key, row[key])}</bdi>}
      </td>)}</tr>)}</tbody>
    </table></div>}
    {cursor && <button onClick={() => setCursor('')}>{t('first_page')}</button>}
    {result.data?.next && <button onClick={() => setCursor(result.data!.next!)}>{t('next')}</button>}
  </section>
}

export function DirectoryDetail() {
  const { resource = '', id = '' } = useParams()
  const { role } = useOutletContext<Access>()
  if (role !== 'SITE_OWNER' || !resources.includes(resource)) return <Navigate to={workspace(role)} replace />
  return <Details key={resource + ':' + id} resource={resource} id={id} />
}

function Details({ resource, id }: { resource: string; id: string }) {
  const { denied } = useOutletContext<Access>()
  const root = ownerRoot + resource + '/' + id + '/'
  const [related, setRelated] = useState('')
  const [cursor, setCursor] = useState('')
  const [staffId, setStaffId] = useState('')
  const load = useCallback((signal: AbortSignal) => api.tenantRequest<Row>(root, { signal }), [root])
  const result = useRefresh(load, denied)
  const readRecords = useCallback((signal: AbortSignal) => {
    if (!related || (related === 'scheduling' && !staffId)) return Promise.resolve(undefined)
    const path = root + 'records/' + related + '/' + (staffId ? '?' + new URLSearchParams({ staff_id: staffId }) : '')
    return api.tenantRequest<Row>(cursor ? pageURL(path, cursor) : path, { signal })
  }, [related, root, staffId, cursor])
  const records = useRefresh(readRecords, denied)
  const profile = result.data
  return <section>
    <Link to={'/backoffice/owner/' + resource}>{t(resource)}</Link>
    <h1>{t('details')}</h1><p><bdi>{id}</bdi></p>
    <ReadState loading={!profile} error={result.error} />
    {profile && <>
      <div className="backoffice-card"><RowFields row={profile} /></div>
      {resource === 'tenants' && <>
        <ReviewImages images={Array.isArray(profile.images) ? profile.images : []} root={root} />
        <TenantActions root={root} row={profile} refresh={result.refresh} denied={denied} />
      </>}
      {resource === 'support-members' && <SupportActions root={root} row={profile} refresh={result.refresh} denied={denied} />}
      <label>{t('records')}<select value={related} onChange={event => {
        setRelated(event.target.value); setCursor(''); setStaffId('')
      }}><option value="">{t('select')}</option>{relations[resource].map(value => <option key={value} value={value}>{t(value)}</option>)}</select></label>
      {related === 'scheduling' && <form className="backoffice-filters" onSubmit={event => {
        event.preventDefault(); setStaffId(String(new FormData(event.currentTarget).get('staff')))
      }}><label>{t('staff_id')}<input required maxLength={36} name="staff" dir="ltr" /></label><button>{t('apply')}</button></form>}
      {records.error && <p role="alert">{records.error}</p>}
      {records.data && <Records data={records.data} />}
      {typeof records.data?.next === 'string' && <button onClick={() => setCursor(String(records.data?.next))}>{t('next')}</button>}
    </>}
  </section>
}

function ReviewImages({ images, root }: { images: Row[]; root: string }) {
  const [selected, setSelected] = useState('')
  const [url, setUrl] = useState('')
  const [error, setError] = useState('')
  useEffect(() => {
    if (!selected) return
    const request = new AbortController()
    let objectURL = ''
    void fetch(root + 'images/' + selected + '/', { cache: 'no-store', credentials: 'same-origin', signal: request.signal })
      .then(async response => {
        if (!response.ok) throw new Error()
        return response.blob()
      }).then(blob => {
        if (request.signal.aborted) return
        objectURL = URL.createObjectURL(blob)
        setUrl(objectURL)
      }).catch(() => { if (!request.signal.aborted) setError(t('image_unavailable')) })
    return () => { request.abort(); if (objectURL) URL.revokeObjectURL(objectURL) }
  }, [root, selected])
  if (!images.length) return null
  return <div className="backoffice-card">
    <label>{t('review_image')}<select value={selected} onChange={event => { setSelected(event.target.value); setUrl(''); setError('') }}>
      <option value="">{t('select')}</option>{images.map((image, index) => <option key={String(image.id)} value={String(image.id)}>{formatCount(index + 1)}</option>)}
    </select></label>
    {url && <img className="backoffice-attachment" alt={t('review_image')} src={url} />}{error && <p role="alert">{error}</p>}
  </div>
}

type CommandProps = { root: string; row: Row; refresh: () => void; denied: () => void }
type Option = { code: string; label?: string }
const options = (values: string[]): Option[] => values.map(code => ({ code }))

function CommandForm({ root, operation, label, revision, choices, reasons = [], refresh, denied }: {
  root: string; operation: string; label: string; revision: number; choices: Option[]; reasons?: string[]; refresh: () => void; denied: () => void
}) {
  const [decision, setDecision] = useState(choices[0]?.code ?? '')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [success, setSuccess] = useState(false)
  const controller = useRef<AbortController>(undefined)
  const replay = useRef<string>(undefined)
  useEffect(() => () => controller.current?.abort(), [])
  const rejecting = ['reject', 'suspend', 'REJECTED'].includes(decision)
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (controller.current || !decision) return
    const form = event.currentTarget
    const data = new FormData(form)
    const reauth = { password: data.get('password') }
    const body: Row = operation === 'grant' ? { status: decision, reauth } : { decision, reauth }
    if (rejecting) body.reason = data.get('reason')
    if (operation === 'moderation' && data.get('note')) body.note = data.get('note')
    if (operation === 'payout-review' && decision === 'VERIFIED') body.evidence_sheba = data.get('evidence')
    const request = new AbortController()
    controller.current = request
    replay.current ??= crypto.randomUUID()
    setBusy(true); setError(''); setSuccess(false)
    try {
      await api.tenantRequest(root + operation + '/', { method: 'POST', body, revision, idempotencyKey: replay.current, signal: request.signal })
      if (request.signal.aborted) return
      replay.current = undefined
      setSuccess(true)
      form.reset()
      refresh()
    } catch (failure) {
      if (!request.signal.aborted) {
        if (isDenied(failure)) denied()
        setError(message(failure))
        for (const field of ['password']) {
          const entry = form.elements.namedItem(field) as HTMLInputElement | null
          if (entry) entry.value = ''
        }
      }
    } finally {
      if (controller.current === request) controller.current = undefined
      if (!request.signal.aborted) setBusy(false)
    }
  }
  if (!choices.length) return null
  return <details className="backoffice-card"><summary>{t(label)}</summary>
    <form onSubmit={event => void submit(event)} onChange={event => {
      const target = event.target
      if (!(target instanceof HTMLInputElement || target instanceof HTMLSelectElement || target instanceof HTMLTextAreaElement)) return
      if (!['password', 'confirm'].includes(target.name)) replay.current = undefined
    }}>
      <label>{t('decision')}<select value={decision} onChange={event => setDecision(event.target.value)}>
        {choices.map(option => <option key={option.code} value={option.code}>{t(option.label ?? option.code)}</option>)}
      </select></label>
      {rejecting && reasons.length > 0 && <label>{t('reason')}<select required name="reason">
        <option value="">{t('select')}</option>{reasons.map(reason => <option key={reason} value={reason}>{t(reason)}</option>)}
      </select></label>}
      {operation === 'moderation' && <label>{t('note')}<textarea name="note" maxLength={500} dir="auto" /></label>}
      {operation === 'payout-review' && decision === 'VERIFIED' && <label>{t('payout_evidence')}<input name="evidence" required maxLength={64} autoComplete="off" dir="ltr" /></label>}
      <SecretFields />
      <label className="backoffice-check"><input name="confirm" type="checkbox" required />{t('confirm_action')}</label>
      <button disabled={busy}>{t('confirm')}</button>
      {success && <p role="status">{t('updated')}</p>}{error && <p role="alert">{error}</p>}
    </form>
  </details>
}

function TenantActions({ root, row, refresh, denied }: CommandProps) {
  const profile = row.profile as Row
  const identity = row.owner_identity as Row
  const payout = row.payout as Row
  const moderation = profile.status === 'PENDING_REVIEW' ? ['approve', 'reject', 'suspend']
    : profile.status === 'APPROVED' ? ['suspend'] : profile.status === 'SUSPENDED' ? ['restore'] : []
  return <>
    <CommandForm key={'moderation-' + row.revision} root={root} operation="moderation" label="moderation" revision={Number(row.revision)} choices={options(moderation)}
      reasons={['incomplete', 'address', 'public_content', 'policy']} refresh={refresh} denied={denied} />
    {identity.status === 'PENDING_REVIEW' && <CommandForm root={root} operation="owner-identity-review" label="identity_review" revision={Number(identity.revision)}
      choices={options(['approve', 'reject'])} reasons={['incomplete', 'inconsistent', 'resubmit']} refresh={refresh} denied={denied} />}
    {payout.status === 'PENDING' && <CommandForm root={root} operation="payout-review" label="payout_review" revision={Number(payout.revision)}
      choices={options(['VERIFIED', 'REJECTED'])} reasons={['insufficient_evidence', 'account_mismatch', 'resubmit']} refresh={refresh} denied={denied} />}
  </>
}

type AvailabilityChange = { acceptingTickets: boolean; revision: number }

function availabilityLabel(acceptingTickets: boolean) {
  return t(acceptingTickets ? 'resume_assignment' : 'pause_assignment')
}

function SupportActions({ root, row, refresh, denied }: CommandProps) {
  const [busy, setBusy] = useState(false)
  const [pendingAvailability, setPendingAvailability] = useState<AvailabilityChange>()
  const [error, setError] = useState('')
  const running = useRef<AbortController>(undefined)
  useEffect(() => () => running.current?.abort(), [])
  async function change({ acceptingTickets, revision }: AvailabilityChange) {
    if (running.current) return
    const controller = new AbortController()
    running.current = controller
    setBusy(true); setError('')
    try {
      await api.tenantRequest(root + 'availability/', { method: 'POST', body: { accepting_tickets: acceptingTickets }, revision, signal: controller.signal })
      if (!controller.signal.aborted) refresh()
    } catch (failure) {
      if (!controller.signal.aborted) {
        if (isDenied(failure)) denied()
        setError(message(failure))
      }
    } finally {
      if (running.current === controller) running.current = undefined
      if (!controller.signal.aborted) setBusy(false)
    }
  }
  const choices = row.status === 'ACTIVE' ? ['DISABLED', 'REVOKED']
    : row.status === 'DISABLED' ? ['ACTIVE', 'REVOKED']
    : row.eligible ? ['ACTIVE'] : []
  const acceptingTickets = row.accepting_tickets === false
  return <>
    <CommandForm key={'grant-' + row.revision} root={root} operation="grant" label="grant_management" revision={Number(row.revision)}
      choices={options(choices)} refresh={refresh} denied={denied} />
    {row.status === 'ACTIVE' && <button disabled={busy} onClick={() => setPendingAvailability({
      acceptingTickets, revision: Number(row.preference_revision),
    })}>
      {availabilityLabel(acceptingTickets)}
    </button>}
    {pendingAvailability && <ConfirmDialog title={availabilityLabel(pendingAvailability.acceptingTickets)}
      message={t('confirm_availability')} dismiss={() => setPendingAvailability(undefined)}
      confirm={() => { setPendingAvailability(undefined); void change(pendingAvailability) }} />}
    {error && <p role="alert">{error}</p>}
  </>
}

export function Performance() {
  const { role, denied } = useOutletContext<Access>()
  const owner = role === 'SITE_OWNER'
  const base = owner ? ownerRoot + 'support/' : supportRoot + 'performance/me/'
  const historyBase = base + 'history/'
  const [period, setPeriod] = useState('')
  const [history, setHistory] = useState(false)
  const [cursor, setCursor] = useState('')
  const [ticketId, setTicketId] = useState('')
  const [filters, setFilters] = useState('')
  const load = useCallback((signal: AbortSignal) => {
    const path = ticketId ? historyBase + ticketId + '/conversation/' : history ? historyBase : owner ? base + 'performance/' : base
    const query = new URLSearchParams(period)
    if (history || ticketId) for (const [name, value] of new URLSearchParams(filters)) query.set(name, value)
    const route = path + '?' + query
    return api.tenantRequest<Page & { ticket?: Row }>(cursor ? pageURL(route, cursor) : route, { signal })
  }, [ticketId, history, base, historyBase, period, cursor, filters, owner])
  const result = useRefresh(load, denied)
  return <section>
    <h1>{t('performance')}</h1>
    <PeriodFilters onApply={value => { setPeriod(value); setCursor('') }} />
    <div className="backoffice-actions">
      <button onClick={() => { setHistory(false); setTicketId(''); setCursor('') }}>{t('summary')}</button>
      <button onClick={() => { setHistory(true); setTicketId(''); setCursor('') }}>{t('response_history')}</button>
    </div>
    {history && !ticketId && <form className="backoffice-filters" onSubmit={event => {
      event.preventDefault()
      const fields = new URLSearchParams()
      for (const [key, value] of new FormData(event.currentTarget).entries()) if (typeof value === 'string' && value) fields.set(key, value)
      setFilters(fields.toString()); setCursor('')
    }}>
      {owner && <label>{t('support_account')}<input name="support_member_id" inputMode="numeric" pattern="[0-9]+" /></label>}
      <label>{t('ticket_id')}<input name="ticket_id" maxLength={36} dir="ltr" /></label>
      <label>{t('status')}<select name="status"><option value="">{t('all')}</option>{['OPEN','IN_REVIEW','CLOSED'].map(value => <option key={value} value={value}>{tr('tickets:' + value)}</option>)}</select></label>
      <label>{tr('tickets:category')}<select name="category"><option value="">{t('all')}</option>{['TECHNICAL','PAYMENT','TENANT','OTHER'].map(value => <option key={value} value={value}>{tr('tickets:' + value)}</option>)}</select></label>
      <label>{t('date_basis')}<select name="date_basis">{['reply','opened','first_response','closed'].map(value => <option key={value} value={value}>{t(value)}</option>)}</select></label>
      <button>{t('apply')}</button>
    </form>}
    <ReadState loading={!result.data} error={result.error} />
    {result.data?.ticket && <article className="backoffice-card"><h2>{String(result.data.ticket.display_title)}</h2><RowFields row={result.data.ticket} /></article>}
    {result.data?.results.length === 0 && <p>{t('empty')}</p>}
    {result.data?.results.map((row, index) => <article className="backoffice-card" key={String(row.id ?? row.support_member_id ?? index)}>
      <RowFields row={row} />
      {history && !ticketId && <button onClick={() => { setTicketId(String(row.id)); setCursor('') }}>{t('show_conversation')}</button>}
      {typeof row.created_at === 'string' && <bdi>{formatDateTime(row.created_at)}</bdi>}
    </article>)}
    {result.data?.next && <button onClick={() => setCursor(result.data!.next!)}>{t('next')}</button>}
  </section>
}
