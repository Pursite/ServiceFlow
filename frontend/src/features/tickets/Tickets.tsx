import { PageIntro } from '../../components/ui/PageIntro'
import { useEffect, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useParams } from 'react-router'
import { tr, language } from '../../i18n'
import { formatCount, formatDate, formatDateTime } from '../../i18n/format'
import { LocalizedFileInput } from '../../i18n/LocalizedFileInput'
import { AuthApiError, AuthClient } from '../auth/api/client'
import { errorMessage } from '../auth/api/errors'
import { useSession } from '../auth/hooks/session-context'
import './tickets.css'

const authApi = new AuthClient()
const categories = ['TECHNICAL', 'PAYMENT', 'TENANT', 'OTHER'] as const
const base = '/api/v1/tickets/'
const historyPath = base + 'me/'
const maxImageBytes = 5 * 1024 ** 2
const mimeTypes = ['image/jpeg', 'image/png', 'image/webp']
const ticketIdPattern = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i
const t = (id: string, values?: Record<string, string | number>) => tr('tickets:' + id, values)

type Ticket = {
  id: string
  category: typeof categories[number]
  description: string
  status: 'OPEN' | 'IN_REVIEW' | 'CLOSED'
  created_at: string
  updated_at: string
  unread?: boolean
  acknowledgment?: string
  attachment: { url: string; content_type: 'image/webp'; byte_size: number } | null
}

type Page = { next: string | null; previous: string | null; results: Ticket[]; unread_count?: number }

function accessLost(error: unknown) {
  return error instanceof AuthApiError && (
    ['authentication_required', 'session_changed', 'forbidden'].includes(error.code) || error.status === 401
  )
}

function TicketSummary({ ticket }: { ticket: Ticket }) {
  return <>
    <div className="ticket-meta"><strong>{t(ticket.category)}</strong><span className="sf-status" data-status={ticket.status}>{t(ticket.status)}</span>
      <time dateTime={ticket.created_at}><bdi>{formatDate(ticket.created_at)}</bdi></time>
    </div>
    <p className="ticket-description" dir="auto">{ticket.description}</p>
  </>
}

function TicketForm({ recorded }: { recorded: (ticket: Ticket) => void }) {
  const { refreshSession } = useSession()
  const [category, setCategory] = useState('')
  const [description, setDescription] = useState('')
  const [image, setImage] = useState<File>()
  const [preview, setPreview] = useState<string>()
  const [imageField, setImageField] = useState(0)
  const [working, setWorking] = useState(false)
  const [error, setError] = useState('')
  const identity = useRef<string>(undefined)
  const submission = useRef<AbortController>(undefined)

  useEffect(() => {
    if (!image) return
    const url = URL.createObjectURL(image)
    setPreview(url)
    return () => URL.revokeObjectURL(url)
  }, [image])

  useEffect(() => () => submission.current?.abort(), [])

  function changed() {
    identity.current = undefined
    setError('')
  }

  function removeImage() {
    setImage(undefined)
    setPreview(undefined)
    setImageField((value) => value + 1)
    changed()
  }

  async function submit(event: FormEvent) {
    event.preventDefault()
    if (submission.current) return
    if (!category || !categories.some((value) => value === category)) {
      setError(t('select_category'))
      return
    }
    const normalized = description.trim()
    if ([...normalized].length > 3000 || (normalized.match(/[\p{L}\p{N}\p{P}\p{S}]/gu)?.length ?? 0) < 10) {
      setError(t('description_limits'))
      return
    }
    const body = new FormData()
    body.set('category', category)
    body.set('description', description)
    if (image) body.set('image', image)
    const controller = new AbortController()
    submission.current = controller
    setWorking(true)
    setError('')
    try {
      identity.current ??= crypto.randomUUID()
      const ticket = await authApi.tenantRequest<Ticket>(base, {
        method: 'POST', body, idempotencyKey: identity.current, signal: controller.signal,
      })
      if (controller.signal.aborted) return
      setCategory('')
      setDescription('')
      removeImage()
      recorded(ticket)
    } catch (failure) {
      if (controller.signal.aborted) return
      if (accessLost(failure)) void refreshSession()
      setError(errorMessage(failure))
    } finally {
      submission.current = undefined
      if (!controller.signal.aborted) setWorking(false)
    }
  }

  return <section className="tenant-panel ticket-create">
    <h2>{t('submit_ticket')}</h2>
    <form className="ticket-form" onSubmit={(event) => void submit(event)} noValidate>
      <label>{t('category')}
        <select value={category} disabled={working} onChange={(event) => { setCategory(event.target.value); changed() }}>
          <option value="">{t('select_category')}</option>
          {categories.map((value) => <option value={value} key={value}>{t(value)}</option>)}
        </select>
      </label>
      <label>{t('description')}
        <textarea value={description} disabled={working} rows={6} dir="auto" aria-describedby="ticket-description-limits"
          onChange={(event) => { setDescription(event.target.value); changed() }} />
      </label>
      <p id="ticket-description-limits">{t('description_limits')}</p>
      <p id="ticket-privacy-warning">{t('privacy_warning')}</p>
      <label>{t('optional_image')}
        <LocalizedFileInput key={imageField} accept={mimeTypes.join(',')} disabled={working}
          aria-describedby="ticket-privacy-warning ticket-image-limits" onChange={(event) => {
            const file = event.currentTarget.files?.[0]
            if (!file) { removeImage(); return }
            if (file.size > maxImageBytes || (file.type && !mimeTypes.includes(file.type))) {
              removeImage()
              setError(t('image_limits', { size: formatCount(5) }))
              return
            }
            changed()
            setPreview(undefined)
            setImage(file)
          }} />
      </label>
      <p id="ticket-image-limits">{t('image_limits', { size: formatCount(5) })}</p>
      {image && preview && <>
        <img className="ticket-preview" src={preview} alt={t('image_preview')} />
        <button type="button" disabled={working} onClick={removeImage}>{t('remove_image')}</button>
      </>}
      {error && <p role="alert">{error}</p>}
      <button type="submit" disabled={working}>{t(working ? 'submitting' : 'submit')}</button>
    </form>
  </section>
}

export function TicketHome() {
  useTranslation()
  const locale = language()
  const { refreshSession } = useSession()
  const [path, setPath] = useState(historyPath)
  const [reload, setReload] = useState(0)
  const [page, setPage] = useState<Page>()
  const [error, setError] = useState('')
  const [recorded, setRecorded] = useState<string>()

  useEffect(() => {
    const controller = new AbortController()
    void authApi.tenantRequest<Page>(path, { signal: controller.signal }).then((result) => {
      if (!controller.signal.aborted) { setPage(result); setError('') }
    }).catch((failure: unknown) => {
      if (controller.signal.aborted) return
      setPage(undefined)
      if (accessLost(failure)) void refreshSession()
      setError(errorMessage(failure))
    })
    return () => controller.abort()
  }, [locale, path, reload, refreshSession])

  function navigatePage(destination: string) {
    setPage(undefined)
    setError('')
    setPath(destination)
    setReload((value) => value + 1)
  }

  return <main className="tenant-shell tickets-page">
    <PageIntro title={t('title')} />
    <div className="tickets-grid"><TicketForm recorded={(ticket) => {
      setRecorded(ticket.id)
      navigatePage(historyPath)
    }} />
    {recorded && <p className="ticket-receipt" role="status">{t('recorded')} <Link to={'/app/tickets/' + recorded}>{t('details')}</Link></p>}
    <section className="tenant-panel ticket-history">
      <h2>{t('history')}</h2>
      {!!page?.unread_count && <p>{tr('backoffice:unread_count')} <bdi>{formatCount(page.unread_count)}</bdi></p>}
      {error && <p role="alert">{error} <button type="button" onClick={() => navigatePage(path)}>{tr('common:try_again')}</button></p>}
      {!page && !error && <p role="status">{t('loading')}</p>}
      {page?.results.length === 0 && <p>{t('empty')}</p>}
      {page?.results.map((ticket) => <article className="ticket-history-item" key={ticket.id}>
        <TicketSummary ticket={ticket} />
        {ticket.unread && <p className="ticket-unread">{tr('backoffice:unread')}</p>}
        <Link to={'/app/tickets/' + ticket.id}>{t('details')}</Link>
      </article>)}
      <div className="tenant-actions">
        {page?.previous && <button type="button" onClick={() => navigatePage(page.previous!)}>{t('previous')}</button>}
        {page?.next && <button type="button" onClick={() => navigatePage(page.next!)}>{t('next')}</button>}
      </div>
    </section></div>
  </main>
}

type TicketState = {
  status: Ticket['status']
  last_support_reply_at: string | null
  evaluated_at: string
  auto_close_at: string | null
  closed_at: string | null
  closure_reason: 'MANUAL' | 'INACTIVITY' | null
  timeout_hours: number | null
  can_reply: boolean
}

type ConversationTicket = Ticket & TicketState
type Message = { id: string; author_role: 'CUSTOMER' | 'SUPPORT'; body: string; created_at: string }
type MessagePage = { results: Message[]; next: string | null; acknowledgment?: string }
type Reply = { message: Message; ticket_state: TicketState }

function ordered(messages: Message[]) {
  return [...new Map(messages.map((message) => [message.id, message])).values()]
    .sort((a, b) => a.created_at.localeCompare(b.created_at) || a.id.localeCompare(b.id))
}

function TicketDetails({ ticketId }: { ticketId: string }) {
  const locale = language()
  const { refreshSession } = useSession()
  const [ticket, setTicket] = useState<ConversationTicket>()
  const [error, setError] = useState('')
  const [replyError, setReplyError] = useState('')
  const [imageError, setImageError] = useState(false)
  const [messages, setMessages] = useState<Message[]>([])
  const [older, setOlder] = useState<string | null>(null)
  const [draft, setDraft] = useState('')
  const [working, setWorking] = useState(false)
  const [atDeadline, setAtDeadline] = useState(false)
  const read = useRef<AbortController>(undefined)
  const submission = useRef<AbortController>(undefined)
  const olderRequest = useRef<AbortController>(undefined)
  const identity = useRef<string>(undefined)
  const pauseUntil = useRef(0)
  const refresh = useRef<() => void>(() => undefined)
  const latestSnapshot = useRef<string>(undefined)
  const olderSnapshots = useRef<string[]>([])
  const acknowledgment = useRef<AbortController>(undefined)
  const endpoint = base + ticketId + '/'

  useEffect(() => {
    function load() {
      if (document.visibilityState === 'hidden' || read.current || submission.current || pauseUntil.current > Date.now()) return
      const controller = new AbortController()
      read.current = controller
      void authApi.tenantRequest<ConversationTicket>(endpoint, { signal: controller.signal }).then(async (result) => {
        if (controller.signal.aborted) return
        setTicket(result)
        setAtDeadline(false)
        setError('')
        const page = await authApi.tenantRequest<MessagePage>(endpoint + 'messages/', { signal: controller.signal })
        if (controller.signal.aborted) return
        latestSnapshot.current = page?.acknowledgment
        setMessages((items) => ordered([...items, ...(page?.results ?? [])]))
        if (olderRequest.current === undefined) setOlder((current) => current ?? page?.next ?? null)
      }).catch((failure: unknown) => {
        if (controller.signal.aborted) return
        if (failure instanceof AuthApiError && failure.retryAfter) pauseUntil.current = Date.now() + failure.retryAfter * 1000
        if (accessLost(failure)) {
          setTicket(undefined); setMessages([]); setDraft(''); identity.current = undefined
          void refreshSession()
        }
        setError(errorMessage(failure))
      }).finally(() => { if (read.current === controller) read.current = undefined })
    }
    refresh.current = load
    load()
    const poll = window.setInterval(load, 30_000)
    window.addEventListener('focus', load)
    document.addEventListener('visibilitychange', load)
    return () => {
      refresh.current = () => undefined
      read.current?.abort(); read.current = undefined
      submission.current?.abort(); submission.current = undefined
      olderRequest.current?.abort(); olderRequest.current = undefined
      acknowledgment.current?.abort(); acknowledgment.current = undefined
      window.clearInterval(poll)
      window.removeEventListener('focus', load)
      document.removeEventListener('visibilitychange', load)
    }
  }, [endpoint, locale, refreshSession])

  useEffect(() => {
    if (!ticket?.auto_close_at || ticket.status === 'CLOSED' || !ticket.evaluated_at) return
    const delay = Math.max(0, Date.parse(ticket.auto_close_at) - Date.parse(ticket.evaluated_at))
    const timer = window.setTimeout(() => { setAtDeadline(true); refresh.current() }, delay)
    return () => window.clearTimeout(timer)
  }, [ticket?.auto_close_at, ticket?.evaluated_at, ticket?.status])

  async function loadOlder() {
    if (!older || olderRequest.current) return
    const controller = new AbortController()
    olderRequest.current = controller
    try {
      const page = await authApi.tenantRequest<MessagePage>(older, { signal: controller.signal })
      if (controller.signal.aborted) return
      if (page.acknowledgment) olderSnapshots.current.unshift(page.acknowledgment)
      setMessages((items) => ordered([...page.results, ...items]))
      setOlder(page.next)
    } catch (failure) {
      if (!controller.signal.aborted) setReplyError(errorMessage(failure))
    } finally {
      if (olderRequest.current === controller) olderRequest.current = undefined
    }
  }

  async function acknowledgeUpdates() {
    if (acknowledgment.current || !ticket) return
    const controller = new AbortController()
    acknowledgment.current = controller
    setReplyError('')
    try {
      for (const snapshot of [ticket.acknowledgment, ...olderSnapshots.current, latestSnapshot.current]) {
        if (snapshot) await authApi.tenantRequest(endpoint + 'acknowledge/', {
          method: 'POST', body: { snapshot }, signal: controller.signal,
        })
      }
    } catch (failure) {
      if (!controller.signal.aborted) {
        if (accessLost(failure)) void refreshSession()
        setReplyError(errorMessage(failure))
      }
    } finally {
      if (acknowledgment.current === controller) acknowledgment.current = undefined
    }
  }

  async function send(event: FormEvent) {
    event.preventDefault()
    if (submission.current || !ticket || ticket.status === 'CLOSED' || (atDeadline && ticket.auto_close_at)) return
    const body = draft.replace(/\r\n?/g, '\n').trim()
    if (!/[\p{L}\p{N}\p{P}\p{S}]/u.test(body) || [...body].length > 3000) {
      setReplyError(t('reply_limits'))
      return
    }
    read.current?.abort(); read.current = undefined
    const controller = new AbortController()
    submission.current = controller
    setWorking(true); setReplyError('')
    let needsRefresh = false
    try {
      identity.current ??= crypto.randomUUID()
      const result = await authApi.tenantRequest<Reply>(endpoint + 'messages/', {
        method: 'POST', body: { body }, idempotencyKey: identity.current, signal: controller.signal,
      })
      if (controller.signal.aborted) return
      setMessages((items) => ordered([...items, result.message]))
      setTicket((current) => current && { ...current, ...result.ticket_state })
      identity.current = undefined
      setDraft('')
    } catch (failure) {
      if (controller.signal.aborted) return
      if (accessLost(failure)) {
        setTicket(undefined); setMessages([]); setDraft(''); identity.current = undefined
        void refreshSession()
      }
      needsRefresh = failure instanceof AuthApiError && failure.code === 'ticket_closed'
      setReplyError(errorMessage(failure))
    } finally {
      if (submission.current === controller) submission.current = undefined
      if (!controller.signal.aborted) {
        setWorking(false)
        if (needsRefresh) refresh.current()
      }
    }
  }

  const expired = Boolean(ticket?.auto_close_at && atDeadline && ticket.status !== 'CLOSED')
  return <>
    {error && <p role="alert">{error}</p>}
    {!ticket && !error && <p role="status">{t('loading')}</p>}
    {ticket && <>
      <h2>{t(ticket.category)}</h2>
      <p><bdi>{ticket.id}</bdi></p>
      <TicketSummary ticket={ticket} />
      {ticket.attachment && !imageError && <img className="ticket-preview" src={endpoint + 'attachment/'}
        alt={t('submitted_image')} onError={() => setImageError(true)} />}
      {imageError && <p role="alert">{t('image_unavailable')}</p>}
      <h2>{t('conversation')}</h2>
      {ticket.acknowledgment && <button type="button" onClick={() => void acknowledgeUpdates()}>{tr('backoffice:acknowledge')}</button>}
      {older && <button type="button" onClick={() => void loadOlder()}>{t('older_replies')}</button>}
      <ol className="ticket-messages">
        {messages.map((message) => <li key={message.id} className={message.author_role === 'SUPPORT' ? 'ticket-support-message' : undefined}>
          <div><strong>{t(message.author_role)}</strong> · <bdi>{formatDateTime(message.created_at)}</bdi></div>
          <p className="ticket-description" dir="auto">{message.body}</p>
        </li>)}
      </ol>
      {ticket.status === 'CLOSED'
        ? <p>{t(ticket.closure_reason === 'INACTIVITY' ? 'closed_inactivity' : 'closed_manual', {
          date: ticket.closed_at ? formatDateTime(ticket.closed_at) : '',
        })} <Link to="/app/tickets">{t('new_ticket')}</Link></p>
        : <>
          {ticket.auto_close_at
            ? <p>{t('deadline', { date: formatDateTime(ticket.auto_close_at) })}</p>
            : <p>{t('waiting_support')}</p>}
          {expired && <p role="status">{t('checking_deadline')}</p>}
          <form onSubmit={(event) => void send(event)}>
            <label>{t('reply')}<textarea value={draft} dir="auto" rows={4} disabled={working || expired}
              onChange={(event) => { setDraft(event.currentTarget.value); identity.current = undefined; setReplyError('') }} /></label>
            <button type="submit" disabled={working || expired}>{t('send_reply')}</button>
          </form>
        </>}
      {replyError && <p role="alert">{replyError}</p>}
    </>}
  </>
}

export function TicketDetail() {
  useTranslation()
  const { ticketId } = useParams()
  return <main className="tenant-shell tickets-page">
    <PageIntro title={t('details')} actions={<Link to="/app/tickets">{t('title')}</Link>} />
    <section className="tenant-panel ticket-conversation">
      {ticketId && ticketIdPattern.test(ticketId)
        ? <TicketDetails key={ticketId} ticketId={ticketId} />
        : <p role="alert">{t('unavailable')}</p>}
    </section>
  </main>
}
