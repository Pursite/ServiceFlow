import { useCallback, useEffect, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { Link, useOutletContext, useParams } from 'react-router'
import { formatCount, formatDateTime } from '../../i18n/format'
import { language, tr } from '../../i18n'
import { AuthApiError } from '../auth/api/client'
import { api, endpoint, isDenied, message, pageURL, t, workspace } from './api'
import type { Page, Role, Row } from './api'
import { useRefresh } from './useRefresh'
import { Records, SecretFields } from './widgets'
import { PageIntro } from '../../components/ui/PageIntro'

export type Access = { role: Role; denied: () => void }

type Ticket = {
  id: string; category: string; status: string; description: string; created_at: string
  auto_close_at: string | null; last_support_reply_at: string | null
  evaluated_at: string; closed_at: string | null; closure_reason: 'MANUAL' | 'INACTIVITY' | null
  revision: number; assignment_revision: number; assignment: { account_id: number } | null
  timeout_hours: number | null; acknowledgment?: string; unread?: boolean; valid_assignment?: boolean
  attachment: { url: string } | null
}
type Reply = { id: string; author_role: string; author_id: number; body: string; created_at: string }

const tt = (key: string) => tr('tickets:' + key)
const categories = ['TECHNICAL', 'PAYMENT', 'TENANT', 'OTHER']
const statuses = ['OPEN', 'IN_REVIEW', 'CLOSED']

export function TicketQueue() {
  const { role, denied } = useOutletContext<Access>()
  const [query, setQuery] = useState('')
  const [cursor, setCursor] = useState('')
  const path = endpoint(role) + 'tickets/'
  const load = useCallback((signal: AbortSignal) => {
    const url = path + query
    return api.tenantRequest<Page<Ticket> & { unread_count?: number }>(cursor ? pageURL(url, cursor) : url, { signal })
  }, [path, query, cursor])
  const result = useRefresh(load, denied, 15_000)
  function apply(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const params = new URLSearchParams()
    for (const [key, value] of new FormData(event.currentTarget).entries()) {
      if (typeof value === 'string' && value.trim()) params.set(key, value.trim())
    }
    setCursor('')
    setQuery('?' + params.toString())
  }
  return <section>
    <h1>{t('tickets')}</h1>
    {typeof result.data?.unread_count === 'number' && <p>{t('unread_count')} <bdi>{formatCount(result.data.unread_count)}</bdi></p>}
    <form className="backoffice-filters" onSubmit={apply}>
      <label>{tt('category')}<select name="category"><option value="">{t('all')}</option>{categories.map(v => <option key={v} value={v}>{tt(v)}</option>)}</select></label>
      <label>{t('status')}<select name="status"><option value="">{t('all')}</option>{statuses.map(v => <option key={v} value={v}>{tt(v)}</option>)}</select></label>
      <label>{t('ticket_id')}<input name="ticket_id" maxLength={36} dir="ltr" /></label>
      <label>{t('from')}<input name="from" type="date" /></label>
      <label>{t('to')}<input name="to" type="date" /></label>
      <label>{t('activity_from')}<input name="activity_from" type="date" /></label>
      <label>{t('activity_to')}<input name="activity_to" type="date" /></label>
      <label>{t('queue_focus')}<select onChange={(event) => {
        const form = event.target.form
        const selected = event.target.value
        for (const field of ['awaiting_reply', 'due_soon']) {
          const input = form?.elements.namedItem(field) as HTMLInputElement
          input.value = selected === field ? 'true' : ''
        }
      }}><option value="">{t('all')}</option><option value="awaiting_reply">{t('unanswered')}</option><option value="due_soon">{t('approaching_deadline')}</option></select></label>
      <input type="hidden" name="awaiting_reply" /><input type="hidden" name="due_soon" />
      {role === 'SITE_OWNER' && <>
        <label>{t('assignment')}<select name="assignment_state"><option value="">{t('all')}</option><option value="ASSIGNED">{t('assigned')}</option><option value="UNASSIGNED">{t('unassigned')}</option></select></label>
        <label>{t('assignee')}<input name="assignee_id" inputMode="numeric" pattern="[0-9]+" /></label>
      </>}
      <button>{t('apply')}</button>
    </form>
    {result.error && <p role="alert">{result.error}</p>}
    {!result.data && !result.error && <p role="status">{t('loading')}</p>}
    {result.data?.results.length === 0 && <p>{t('empty')}</p>}
    {Boolean(result.data?.results.length) && <div className="backoffice-table" role="region" aria-label={t('tickets')} tabIndex={0}><table>
      <thead><tr>{[tt('category'), t('status'), t('opened_at'), t('assignee'), t('deadline')].map(label => <th key={label} scope="col">{label}</th>)}</tr></thead>
      <tbody>{result.data?.results.map(ticket => <tr key={ticket.id}>
        <td><Link to={workspace(role) + '/tickets/' + ticket.id}>{tt(ticket.category)}</Link>{ticket.unread && <span className="backoffice-pill">{t('unread')}</span>}</td>
        <td>{tt(ticket.status)}</td><td><bdi>{formatDateTime(ticket.created_at)}</bdi></td>
        <td><bdi>{ticket.valid_assignment === false && ticket.status !== 'CLOSED' ? t('unassigned') : ticket.assignment ? formatCount(ticket.assignment.account_id) : t('unassigned')}</bdi></td>
        <td><bdi>{ticket.auto_close_at ? formatDateTime(ticket.auto_close_at) : t('none')}</bdi></td>
      </tr>)}</tbody>
    </table></div>}
    {cursor && <button onClick={() => setCursor('')}>{t('first_page')}</button>}
    {result.data?.next && <button onClick={() => setCursor(result.data!.next!)}>{t('next')}</button>}
  </section>
}

export function TicketWorkspace() {
  const { id = '' } = useParams()
  return <Conversation key={id} id={id} />
}

function Conversation({ id }: { id: string }) {
  const { role, denied } = useOutletContext<Access>()
  const root = endpoint(role) + 'tickets/' + id + '/'
  const [draft, setDraft] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [view, setView] = useState('conversation')
  const [older, setOlder] = useState<Page<Reply>[]>([])
  const [confirmClose, setConfirmClose] = useState(false)
  const [hours, setHours] = useState(3)
  const [image, setImage] = useState('')
  const [expired, setExpired] = useState(false)
  const responseKey = useRef<string>(undefined)
  const assignmentKey = useRef<string>(undefined)
  const action = useRef<AbortController>(undefined)
  const imageRequest = useRef<AbortController>(undefined)
  const lastAssignment = useRef<number>(undefined)
  const clearPrivateCase = useCallback(() => {
    imageRequest.current?.abort()
    imageRequest.current = undefined
    responseKey.current = undefined
    setDraft('')
    setOlder([])
    setImage('')
    setExpired(false)
    setView('conversation')
  }, [])
  const load = useCallback(async (signal: AbortSignal) => {
    try {
      const ticket = await api.tenantRequest<Ticket>(root, { signal })
      if (role === 'PLATFORM_SUPPORT' && lastAssignment.current !== undefined &&
          lastAssignment.current !== ticket.assignment_revision) clearPrivateCase()
      lastAssignment.current = ticket.assignment_revision
      const page = await api.tenantRequest<Page<Reply>>(root + 'messages/', { signal })
      return { ticket, page }
    } catch (failure) {
      if (!signal.aborted && failure instanceof AuthApiError && failure.status === 404) clearPrivateCase()
      throw failure
    }
  }, [root, role, clearPrivateCase])
  const result = useRefresh(load, denied, 15_000)
  const refresh = result.refresh
  const ticket = result.data?.ticket
  const canWork = ticket?.status !== 'CLOSED' && !expired
  const support = role === 'PLATFORM_SUPPORT'
  const asset = ticket?.attachment ? root + "attachment/" : undefined
  useEffect(() => {
    if (!asset || !image) return
    return () => URL.revokeObjectURL(image)
  }, [asset, image])
  useEffect(() => () => { action.current?.abort(); imageRequest.current?.abort() }, [])
  useEffect(() => {
    const date = ticket?.auto_close_at
    if (!date || ticket.status === 'CLOSED') return
    const timeout = window.setTimeout(() => { setExpired(true); refresh() }, Math.max(0, Date.parse(date) - Date.parse(ticket.evaluated_at)))
    return () => window.clearTimeout(timeout)
  }, [ticket?.auto_close_at, ticket?.evaluated_at, ticket?.status, refresh])
  function lost(failure: unknown) {
    if (isDenied(failure)) denied()
    if (failure instanceof AuthApiError && failure.status === 404) {
      clearPrivateCase()
    }
    setError(message(failure))
  }
  async function mutate(path: string, body: object, key?: string, revision?: number) {
    if (!ticket || action.current) return false
    const controller = new AbortController()
    action.current = controller
    result.suspend()
    setBusy(true)
    setError('')
    try {
      await api.tenantRequest(root + path, {
        method: 'POST', body, revision, idempotencyKey: key, signal: controller.signal,
        assignmentRevision: support ? ticket.assignment_revision : undefined,
      })
      return !controller.signal.aborted
    } catch (failure) {
      if (!controller.signal.aborted) lost(failure)
      return false
    } finally {
      if (action.current === controller) action.current = undefined
      if (!controller.signal.aborted) {
        setBusy(false)
        result.refresh()
      }
    }
  }
  async function showAttachment() {
    if (!asset || imageRequest.current) return
    const controller = new AbortController()
    imageRequest.current = controller
    try {
      const response = await fetch(asset, { cache: 'no-store', credentials: 'same-origin', redirect: 'error', signal: controller.signal })
      if (!response.ok || response.headers.get('Content-Type') !== 'image/webp') throw new AuthApiError('not_found', response.status)
      const blob = await response.blob()
      if (!controller.signal.aborted) setImage(URL.createObjectURL(blob))
    } catch (failure) {
      if (!controller.signal.aborted) lost(failure)
    } finally {
      if (imageRequest.current === controller) imageRequest.current = undefined
    }
  }
  function selectView(value: string) {
    imageRequest.current?.abort()
    imageRequest.current = undefined
    setImage('')
    setView(value)
  }
  async function loadOlder() {
    const cursor = older.at(-1)?.next ?? (older.length ? null : result.data?.page.next)
    if (!cursor || action.current) return
    const controller = new AbortController()
    action.current = controller
    setBusy(true)
    try {
      const route = cursor.startsWith('http') || cursor.startsWith('/') ? cursor : pageURL(root + 'messages/', cursor)
      const page = await api.tenantRequest<Page<Reply>>(route, { signal: controller.signal })
      if (!controller.signal.aborted) setOlder(pages => [...pages, page])
    } catch (failure) {
      if (!controller.signal.aborted) lost(failure)
    } finally {
      if (action.current === controller) action.current = undefined
      if (!controller.signal.aborted) setBusy(false)
    }
  }
  async function acknowledge() {
    if (!ticket || action.current) return
    const controller = new AbortController()
    action.current = controller
    result.suspend()
    setBusy(true)
    try {
      const snapshots = [ticket.acknowledgment, ...older.slice().reverse().map(page => page.acknowledgment), result.data?.page.acknowledgment]
      for (const snapshot of snapshots) if (snapshot) await api.tenantRequest(root + 'acknowledge/', { method: 'POST', body: { snapshot }, signal: controller.signal })
    } catch (failure) {
      if (!controller.signal.aborted) lost(failure)
    } finally {
      if (action.current === controller) action.current = undefined
      if (!controller.signal.aborted) { setBusy(false); result.refresh() }
    }
  }
  if (!ticket) return <p role={result.error ? 'alert' : 'status'}>{result.error || t('loading')}</p>
  const allReplies = [...new Map([...(result.data?.page.results ?? []), ...older.flatMap(page => page.results)].map(row => [row.id, row])).values()]
    .sort((a, b) => a.created_at.localeCompare(b.created_at) || a.id.localeCompare(b.id))
  const hasOlder = older.length ? older.at(-1)?.next : result.data?.page.next
  return <section>
    <PageIntro title={tt(ticket.category)} actions={<Link to={workspace(role) + '/tickets'}>{t('tickets')}</Link>} />
    <p className="ticket-meta"><bdi>{ticket.id}</bdi>
      <span className="sf-status" data-status={ticket.status}>{tt(ticket.status)}</span>
      <time dateTime={ticket.created_at}><bdi>{formatDateTime(ticket.created_at)}</bdi></time>
    </p>
    <p>{t('assignee')} <bdi>{ticket.assignment ? formatCount(ticket.assignment.account_id) : t('unassigned')}</bdi></p>
    {ticket.auto_close_at && canWork && <p>{t('deadline')} <bdi>{formatDateTime(ticket.auto_close_at)}</bdi></p>}
    {ticket.closed_at && <p>{t(ticket.closure_reason === 'MANUAL' ? 'manual_closure' : 'automatic_closure')} <bdi>{formatDateTime(ticket.closed_at)}</bdi></p>}
    {!ticket.last_support_reply_at && canWork && <p>{t('awaiting_reply')}</p>}
    <div className="backoffice-actions">
      <button aria-pressed={view === 'conversation'} onClick={() => selectView('conversation')}>{tt('conversation')}</button>
      {support && canWork && <button aria-pressed={view === 'investigation'} onClick={() => selectView('investigation')}>{t('investigation')}</button>}
    </div>
    {(error || result.error) && <p role="alert">{error || result.error}</p>}
    {view === 'investigation' && canWork && support ? <Investigation key={ticket.assignment_revision} root={root} revision={ticket.assignment_revision} denied={denied} /> : <>
      <article className="backoffice-message"><p dir="auto">{ticket.description}</p></article>
      {asset && (canWork || !support) && (image ? <img className="backoffice-attachment" src={image} alt={tt('submitted_image')} /> : <button onClick={() => void showAttachment()}>{tt('submitted_image')}</button>)}
      <h2>{tt('conversation')}</h2>
      {hasOlder && <button disabled={busy} onClick={() => void loadOlder()}>{tt('older_replies')}</button>}
      <ol className="backoffice-conversation">
        {allReplies.map(reply => <li className="backoffice-message" data-author={reply.author_role} key={reply.id}>
          <div><strong>{tt(reply.author_role)}</strong> <bdi>{formatCount(reply.author_id)}</bdi> · <bdi>{formatDateTime(reply.created_at)}</bdi></div>
          <p dir="auto">{reply.body}</p>
        </li>)}
      </ol>
      {support && <button disabled={busy} onClick={() => void acknowledge()}>{t('acknowledge')}</button>}
      {canWork && <>
        <form onSubmit={event => {
          event.preventDefault()
          responseKey.current ??= crypto.randomUUID()
          void mutate('messages/', { body: draft }, responseKey.current).then(success => {
            if (success) { responseKey.current = undefined; setDraft(''); setExpired(false) }
          })
        }}>
          <label>{t('reply')}<textarea required value={draft} maxLength={3000} rows={4} dir="auto" onChange={event => { setDraft(event.target.value); responseKey.current = undefined }} /></label>
          <button disabled={busy || !draft.trim()}>{t('send')}</button>
        </form>
        <div className="backoffice-actions">
          {ticket.status === 'OPEN' && <button disabled={busy} onClick={() => void mutate('review/', {}, undefined, ticket.revision)}>{t('begin_review')}</button>}
          <button disabled={busy} onClick={() => setConfirmClose(value => !value)}>{t('close_ticket')}</button>
        </div>
        {confirmClose && <div role="group" aria-label={t('close_ticket')} className="backoffice-card">
          <p>{t('confirm_closure')}</p><button disabled={busy} onClick={() => void mutate('close/', {}, undefined, ticket.revision).then(success => { if (success) setConfirmClose(false) })}>{t('confirm')}</button>
          <button type="button" onClick={() => setConfirmClose(false)}>{t('cancel')}</button>
        </div>}
        {ticket.last_support_reply_at && <form className="backoffice-filters" onSubmit={event => {
          event.preventDefault()
          void mutate('deadline/', { hours: Math.max(hours, ticket.timeout_hours ?? 3), support_reply_at: ticket.last_support_reply_at })
        }}>
          <label>{t('timeout_hours')}<input type="number" min={ticket.timeout_hours ?? 3} max={24} value={Math.max(hours, ticket.timeout_hours ?? 3)} onChange={event => setHours(event.target.valueAsNumber)} required /></label>
          <button disabled={busy || !Number.isInteger(hours)}>{t('extend')}</button>
        </form>}
        {!support && <form className="backoffice-card" onChange={event => {
          if (event.target instanceof HTMLInputElement && event.target.name === 'member') assignmentKey.current = undefined
        }} onSubmit={event => {
          event.preventDefault()
          const form = event.currentTarget
          const data = new FormData(form)
          assignmentKey.current ??= crypto.randomUUID()
          void mutate('assignment/', { support_member_id: Number(data.get('member')), reauth: { password: data.get('password') } },
            assignmentKey.current, ticket.assignment_revision).then(success => { if (success) { assignmentKey.current = undefined; form.reset() } })
        }}>
          <h2>{t('reassign')}</h2>
          <Link to="/backoffice/owner/support-members">{t('support-members')}</Link>
          <label>{t('support_account')}<input name="member" required inputMode="numeric" pattern="[0-9]+" /></label>
          <SecretFields />
          <label className="backoffice-check"><input type="checkbox" required />{t('confirm_reassignment')}</label>
          <button disabled={busy}>{t('reassign')}</button>
        </form>}
      </>}
    </>}
  </section>
}

const purposes = ['PAYMENT_REVIEW', 'BOOKING_REVIEW', 'ACCOUNT_REVIEW', 'BUSINESS_COMPLAINT', 'TECHNICAL_REVIEW']
const customerTabs = ['bookings', 'booking-events', 'payments', 'reconciliation', 'wallet', 'compensation', 'tickets']
const tenantTabs = ['members', 'services', 'scheduling', 'bookings', 'booking-events', 'payments', 'reconciliation', 'wallet', 'compensation']

function Investigation({ root, revision, denied }: { root: string; revision: number; denied: () => void }) {
  const [scope, setScope] = useState<'customer' | 'tenant'>('customer')
  const [purpose, setPurpose] = useState('PAYMENT_REVIEW')
  const [context, setContext] = useState<string>()
  const [resource, setResource] = useState('')
  const [search, setSearch] = useState('')
  const [staffId, setStaffId] = useState('')
  const [candidates, setCandidates] = useState<Row[]>([])
  const [cursor, setCursor] = useState('')
  const [error, setError] = useState('')
  const mutation = useRef<AbortController>(undefined)
  useEffect(() => () => mutation.current?.abort(), [])
  const prefix = root + 'investigation/'
  const load = useCallback((signal: AbortSignal) => {
    if (scope === 'tenant' && !context) return Promise.resolve(undefined)
    const query = new URLSearchParams({ purpose })
    if (cursor) query.set('cursor', cursor)
    if (resource === 'scheduling' && staffId) query.set('staff_id', staffId)
    if (resource === 'scheduling' && !staffId) return Promise.resolve(undefined)
    return api.tenantRequest<Row>(prefix + scope + '/' + (resource ? 'records/' + resource + '/' : '') + '?' + query, {
      investigationContext: scope === 'tenant' ? context : undefined, signal,
    })
  }, [prefix, scope, resource, purpose, context, cursor, staffId])
  const result = useRefresh(load, denied)
  function change(nextScope: 'customer' | 'tenant', nextPurpose = purpose) {
    mutation.current?.abort()
    mutation.current = undefined
    setScope(nextScope); setPurpose(nextPurpose); setContext(undefined); setResource(''); setCursor(''); setCandidates([]); setError('')
  }
  async function choose(target?: string) {
    mutation.current?.abort()
    const controller = new AbortController()
    mutation.current = controller
    setError('')
    try {
      if (target) {
        const response = await api.tenantRequest<{ context: string }>(prefix + 'tenant-context/', {
          method: 'POST', body: { tenant_id: target, purpose }, signal: controller.signal,
        })
        if (!controller.signal.aborted) { setContext(response.context); setResource(''); setCursor(''); setStaffId('') }
      } else {
        const query = new URLSearchParams({ purpose })
        if (search.trim()) query.set(/^[0-9a-f-]{36}$/i.test(search.trim()) ? 'tenant_id' : 'name', search.trim())
        const rows = await api.tenantRequest<Row[]>(prefix + 'tenant-candidates/?' + query, { signal: controller.signal })
        if (!controller.signal.aborted) setCandidates(rows)
      }
    } catch (failure) {
      if (!controller.signal.aborted) {
        if (isDenied(failure)) denied()
        setContext(undefined)
        setError(message(failure))
      }
    }
  }
  return <section key={revision}>
    <h2>{t('investigation')}</h2>
    <div className="backoffice-actions">
      <button aria-pressed={scope === 'customer'} onClick={() => change('customer')}>{t('customer')}</button>
      <button aria-pressed={scope === 'tenant'} onClick={() => change('tenant')}>{t('tenant')}</button>
    </div>
    <label>{t('purpose')}<select value={purpose} onChange={event => change(scope, event.target.value)}>{purposes.map(value => <option key={value} value={value}>{t(value)}</option>)}</select></label>
    {scope === 'tenant' && <form onSubmit={event => { event.preventDefault(); void choose() }}>
      <label>{t('search_tenant')}<input value={search} maxLength={120} onChange={event => setSearch(event.target.value)} /></label>
      <button>{t('search')}</button>
      {candidates.map(row => <button key={String(row.id)} type="button" onClick={() => void choose(String(row.id))}>{String(row.name)}</button>)}
    </form>}
    {(scope === 'customer' || context) && <label>{t('records')}<select value={resource} onChange={event => { setResource(event.target.value); setCursor(''); setStaffId('') }}>
      <option value="">{t('overview')}</option>
      {(scope === 'customer' ? customerTabs : tenantTabs).map(key => <option key={key} value={key}>{t(key)}</option>)}
    </select></label>}
    {resource === 'scheduling' && <form onSubmit={event => {
      event.preventDefault()
      setStaffId(String(new FormData(event.currentTarget).get('staff')))
    }}><label>{t('staff_id')}<input name="staff" required maxLength={36} dir="ltr" /></label><button>{t('apply')}</button></form>}
    {(error || result.error) && <p role="alert">{error || result.error}</p>}
    {!result.error && result.data && <Records data={result.data} />}
    {typeof result.data?.next === 'string' && <button onClick={() => setCursor(String(result.data?.next))}>{t('next')}</button>}
    <span className="sr-only" lang={language()}>{t('case_scope')}</span>
  </section>
}
