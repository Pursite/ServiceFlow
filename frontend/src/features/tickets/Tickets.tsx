import { useEffect, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useParams } from 'react-router'
import { tr, language } from '../../i18n'
import { formatCount, formatDate } from '../../i18n/format'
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
  attachment: { url: string; content_type: 'image/webp'; byte_size: number } | null
}

type Page = { next: string | null; previous: string | null; results: Ticket[] }

function accessLost(error: unknown) {
  return error instanceof AuthApiError && (
    ['authentication_required', 'session_changed', 'forbidden'].includes(error.code) || error.status === 401
  )
}

function TicketSummary({ ticket }: { ticket: Ticket }) {
  return <>
    <p>{t(ticket.category)} · {t(ticket.status)} · <bdi>{formatDate(ticket.created_at)}</bdi></p>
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

  return <section className="tenant-panel">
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
    <p><Link to="/app">{tr('common:your_account')}</Link></p>
    <h1>{t('title')}</h1>
    <TicketForm recorded={(ticket) => {
      setRecorded(ticket.id)
      navigatePage(historyPath)
    }} />
    {recorded && <p role="status">{t('recorded')} <Link to={'/app/tickets/' + recorded}>{t('details')}</Link></p>}
    <section className="tenant-panel">
      <h2>{t('history')}</h2>
      {error && <p role="alert">{error} <button type="button" onClick={() => navigatePage(path)}>{tr('common:try_again')}</button></p>}
      {!page && !error && <p role="status">{t('loading')}</p>}
      {page?.results.length === 0 && <p>{t('empty')}</p>}
      {page?.results.map((ticket) => <article key={ticket.id}>
        <TicketSummary ticket={ticket} />
        <Link to={'/app/tickets/' + ticket.id}>{t('details')}</Link>
      </article>)}
      <div className="tenant-actions">
        {page?.previous && <button type="button" onClick={() => navigatePage(page.previous!)}>{t('previous')}</button>}
        {page?.next && <button type="button" onClick={() => navigatePage(page.next!)}>{t('next')}</button>}
      </div>
    </section>
  </main>
}

function TicketDetails({ ticketId }: { ticketId: string }) {
  const locale = language()
  const { refreshSession } = useSession()
  const [ticket, setTicket] = useState<Ticket>()
  const [error, setError] = useState('')
  const [imageError, setImageError] = useState(false)

  useEffect(() => {
    const controller = new AbortController()
    void authApi.tenantRequest<Ticket>(base + ticketId + '/', { signal: controller.signal }).then((result) => {
      if (!controller.signal.aborted) { setTicket(result); setError('') }
    }).catch((failure: unknown) => {
      if (controller.signal.aborted) return
      setTicket(undefined)
      if (accessLost(failure)) void refreshSession()
      setError(errorMessage(failure))
    })
    return () => controller.abort()
  }, [locale, refreshSession, ticketId])

  return <>
    {error && <p role="alert">{error}</p>}
    {!ticket && !error && <p role="status">{t('loading')}</p>}
    {ticket && <>
      <TicketSummary ticket={ticket} />
      {ticket.attachment && !imageError && <img className="ticket-preview" src={base + ticketId + '/attachment/'}
        alt={t('submitted_image')} onError={() => setImageError(true)} />}
      {imageError && <p role="alert">{t('image_unavailable')}</p>}
    </>}
  </>
}

export function TicketDetail() {
  useTranslation()
  const { ticketId } = useParams()
  return <main className="tenant-shell tickets-page">
    <p><Link to="/app/tickets">{t('title')}</Link></p>
    <h1>{t('details')}</h1>
    <section className="tenant-panel">
      {ticketId && ticketIdPattern.test(ticketId)
        ? <TicketDetails key={ticketId} ticketId={ticketId} />
        : <p role="alert">{t('unavailable')}</p>}
    </section>
  </main>
}
