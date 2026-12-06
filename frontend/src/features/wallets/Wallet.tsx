import { WalletPayments } from '../payments/Payments'
import { useEffect, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { Banknote, Clock3, Landmark, Wallet } from 'lucide-react'
import { PageIntro } from '../../components/ui/PageIntro'
import { ConfirmDialog } from '../../components/ui/ConfirmDialog'
import { tr } from '../../i18n'
import { formatCount } from '../../i18n/format'
import { AuthApiError, AuthClient } from '../auth/api/client'
import { errorMessage } from '../auth/api/errors'
import { formatTehran } from '../tenants/scheduling-time'

const client = new AuthClient()
const label = (name: string) => tr('wallets:' + name)
const money = (value: string) => formatCount(BigInt(value)) + ' ' + label('toman')
type Page<T> = { results: T[]; next: string | null }
type Personal = { funded_tomans: string; available_tomans: string; receivable_tomans: string }
type Tenant = Omit<Personal, 'receivable_tomans'> & {
  unreserved_tomans: string; reserved_tomans: string; outstanding_tomans: string; unfunded_tomans: string;
  committed_tomans: string; net_tomans: string; withdrawal_ceiling_tomans: string;
  financially_restricted: boolean; evaluated_at: string; next_due_at: string | null
}
type Obligation = { id: string; amount_tomans: string; due_at: string; status: string; revision: string }
type Line = { id: string; kind: string; amount_tomans: string; compensation_tomans: string; recorded_at: string }
type Notice = { id: string; purpose: string; due_at: string }
type Payout = { status: string; revision: string; masked_sheba: string | null; submission_enabled: boolean; decision_reason: string }

function Due({ value }: { value: string }) {
  return <bdi>{formatTehran(value)}</bdi>
}

function Funds({ summary }: { summary: Personal | Tenant }) {
  const tenant = 'financially_restricted' in summary ? summary : undefined
  const lines: [string, string][] = [
    ['available', summary.available_tomans], ['funded', summary.funded_tomans],
  ]
  if (tenant) lines.push(
    ['unreserved', tenant.unreserved_tomans], ['reserved', tenant.reserved_tomans],
    ['committed', tenant.committed_tomans], ['outstanding', tenant.outstanding_tomans],
    ['unfunded', tenant.unfunded_tomans], ['net', tenant.net_tomans],
    ['withdrawal_ceiling', tenant.withdrawal_ceiling_tomans],
  )
  else if ('receivable_tomans' in summary) lines.push(['receivable', summary.receivable_tomans])
  const minutes = tenant?.next_due_at && Math.max(0, Math.ceil(
    (Date.parse(tenant.next_due_at) - Date.parse(tenant.evaluated_at)) / 60_000,
  ))
  return <>
    {tenant?.financially_restricted && <p role="status">{label('restricted')}</p>}
    {tenant?.next_due_at && <p>{label('next_due')} <Due value={tenant.next_due_at} />
      {typeof minutes === 'number' && minutes > 0 && <> · {tr('wallets:minutes_at_refresh', { minutes: formatCount(minutes) })}</>}
    </p>}
    <dl className="wallet-balances">{lines.map(([key, value]) => <div key={key} data-balance={key}>
      <dt>{key === 'available' && <Wallet size={19} aria-hidden="true" />}{label(key)}</dt>
      <dd><bdi>{money(value)}</bdi></dd>
    </div>)}</dl>
  </>
}

export function WalletPanel({ tenantId }: { tenantId?: string }) {
  useTranslation()
  const tenantBase = tenantId ? `/api/v1/tenants/${tenantId}/` : undefined
  const base = tenantBase ? tenantBase + 'wallet/' : '/api/v1/wallets/me/'
  const [summary, setSummary] = useState<Personal | Tenant>()
  const [obligations, setObligations] = useState<Page<Obligation>>()
  const [history, setHistory] = useState<Page<Line>>()
  const [notices, setNotices] = useState<Page<Notice>>()
  const [payout, setPayout] = useState<Payout>()
  const [sheba, setSheba] = useState('')
  const [error, setError] = useState('')
  const [status, setStatus] = useState('')
  const [reload, setReload] = useState(0)
  const [busy, setBusy] = useState(false)
  const [settlement, setSettlement] = useState<Obligation>()
  const pending = useRef(false)
  const replay = useRef<{ id: string; revision: string; key: string } | undefined>(undefined)
  const generation = useRef({ value: 0 })

  useEffect(() => {
    const lifecycle = generation.current
    const current = ++lifecycle.value
    void Promise.all([
      client.tenantRequest<Personal | Tenant>(base),
      client.tenantRequest<Page<Obligation>>(base + 'compensations/'),
      client.tenantRequest<Page<Line>>(base + 'transactions/'),
      client.tenantRequest<Page<Notice>>(base + 'notices/'),
    ]).then(([balances, debts, lines, activity]) => {
      if (current !== generation.current.value) return
      setSummary(balances); setObligations(debts); setHistory(lines); setNotices(activity)
    }, (failure: unknown) => {
      if (current === generation.current.value) setError(errorMessage(failure))
    })
    if (tenantBase) void client.tenantRequest<Payout>(tenantBase + 'payout-account/').then(
      (value) => { if (current === generation.current.value) setPayout(value) },
      (failure: unknown) => { if (current === generation.current.value) setError(errorMessage(failure)) },
    )
    return () => { lifecycle.value++ }
  }, [base, reload, tenantBase])

  async function perform(task: () => Promise<void>, success?: string) {
    if (pending.current) return
    const current = generation.current.value
    pending.current = true
    setBusy(true); setError(''); setStatus('')
    try {
      await task()
      if (current === generation.current.value && success) {
        setStatus(success)
        setReload((value) => value + 1)
      }
    } catch (failure) {
      if (current === generation.current.value) setError(errorMessage(failure))
    } finally {
      pending.current = false
      if (current === generation.current.value) setBusy(false)
    }
  }

  function settle(row: Obligation) {
    void perform(async () => {
      const current = replay.current
      const key = current?.id === row.id && current.revision === row.revision ? current.key : crypto.randomUUID()
      replay.current = { id: row.id, revision: row.revision, key }
      try {
        await client.tenantRequest(base + `compensations/${row.id}/settle/`, {
          method: 'POST', body: {}, revision: row.revision, idempotencyKey: key,
        })
        replay.current = undefined
      } catch (failure) {
        if (failure instanceof AuthApiError && failure.status >= 400 && failure.status < 500) replay.current = undefined
        throw failure
      }
    }, label('settled_notice'))
  }

  function submitPayout(event: FormEvent) {
    event.preventDefault()
    if (!payout?.submission_enabled || !tenantBase) return
    void perform(async () => {
      await client.tenantRequest(tenantBase + 'payout-account/', {
        method: 'PUT', body: { sheba }, revision: payout.revision,
      })
      setSheba('')
    }, label('payout_saved'))
  }

  function more<T>(page: Page<T>, setPage: (value: Page<T>) => void) {
    if (!page.next) return
    const next = page.next
    const current = generation.current.value
    void perform(async () => {
      const response = await client.tenantRequest<Page<T>>(next)
      if (current === generation.current.value) setPage({ ...response, results: [...page.results, ...response.results] })
    })
  }

  function nextPage<T>(page: Page<T> | undefined, setPage: (value: Page<T>) => void) {
    return page?.next && <button type="button" disabled={busy} onClick={() => more(page, setPage)}>{label('more')}</button>
  }

  return <section className="tenant-panel wallet-panel" aria-label={label('wallet')}>
    {settlement && <ConfirmDialog title={label('settle')} message={tr('wallets:confirm_settlement', { amount: money(settlement.amount_tomans) })}
      dismiss={() => setSettlement(undefined)} confirm={() => { setSettlement(undefined); settle(settlement) }} />}
    {error && <p role="alert">{error} <button type="button" disabled={busy} onClick={() => {
      setError(''); setReload((value) => value + 1)
    }}>{tr('common:try_again')}</button></p>}
    {status && <p role="status">{status}</p>}
    {summary ? <Funds summary={summary} /> : !error && <p role="status">{tr('landing:loading')}</p>}
    <WalletPayments key={tenantId ?? 'personal'} tenantId={tenantId} />
    <h2 className="sf-icon-heading"><Clock3 size={20} aria-hidden="true" />{label('obligations')}</h2>
    {obligations && !obligations.results.length && <p>{label('empty')}</p>}
    <ul className="tenant-list">{obligations?.results.map((row) => <li key={row.id}>
      <div><bdi>{money(row.amount_tomans)}</bdi> · {label(row.status)} · <Due value={row.due_at} /></div>
      {tenantId && row.status !== 'SETTLED' && <button type="button" disabled={busy}
        onClick={() => setSettlement(row)}>{label('settle')}</button>}
    </li>)}</ul>
    {nextPage(obligations, setObligations)}
    <h2 className="sf-icon-heading"><Banknote size={20} aria-hidden="true" />{label('history')}</h2>
    {history && !history.results.length && <p>{label('empty')}</p>}
    <ul className="tenant-list">{history?.results.map((row) => <li key={row.id}>
      {label(row.kind)} · <bdi>{money(row.amount_tomans)}</bdi> · <Due value={row.recorded_at} />
    </li>)}</ul>
    {nextPage(history, setHistory)}
    {notices && notices.results.length > 0 && <><h2>{label('notices')}</h2>
      <ul className="tenant-list">{notices.results.map((notice) => <li key={notice.id}>{label(notice.purpose)} · <Due value={notice.due_at} /></li>)}</ul>
      {nextPage(notices, setNotices)}
    </>}
    {payout && <section>
      <h2 className="sf-icon-heading"><Landmark size={20} aria-hidden="true" />{label('payout')}</h2>
      <p>{label(payout.status)} {payout.masked_sheba && <bdi>{payout.masked_sheba}</bdi>}</p>
      {payout.decision_reason && <p>{label(payout.decision_reason)}</p>}
      {payout.submission_enabled && <form onSubmit={submitPayout} autoComplete="off">
        <label>{label('sheba')}<input type="text" dir="ltr" maxLength={64} required value={sheba} onChange={(event) => setSheba(event.target.value)} /></label>
        <button type="submit" disabled={busy}>{label('submit_payout')}</button>
      </form>}
    </section>}
  </section>
}

export function PersonalWallet() {
  useTranslation()
  return <main className="tenant-shell wallet-page">
    <PageIntro title={label('wallet')} />
    <WalletPanel />
  </main>
}
