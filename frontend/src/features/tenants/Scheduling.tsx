import { useEffect, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { Link, useNavigate } from 'react-router'
import { appointmentPath, useBookingCommand } from '../bookings/client'
import type { Appointment } from '../bookings/client'
import { useSession } from '../auth/hooks/session-context'
import { useTranslation } from 'react-i18next'
import { tr } from '../../i18n'
import { formatCount } from '../../i18n/format'
import { AuthApiError, AuthClient } from '../auth/api/client'
import { errorMessage, firstFieldMessage } from '../auth/api/errors'
import { addDays, formatTehran, tehranToday, tehranWall, utcFromWall } from './scheduling-time'

const client = new AuthClient()
const label = (name: string, values?: Record<string, string | number>) => tr(`scheduling:${name}`, values)
const prefix = (tenantId: string) => `/api/v1/tenants/${tenantId}/`
const weekdays = [5, 6, 0, 1, 2, 3, 4]
const blankInterval = { start: '09:00', end: '17:00' }

type Interval = { start: string; end: string }
type WeeklyInterval = Interval & { weekday: number; kind: 'WORK' | 'BREAK' }
type Revision = { revision: string }
type Policy = {
  mode: 'ROLLING' | 'FIXED'; minimum_notice_minutes: number; rolling_days: number | null;
  fixed_start_date: string | null; fixed_end_date: string | null;
  slot_increment_minutes: number; appointment_gap_minutes: number;
}
type Override = { date: string; intervals: Interval[] }
type Block = { key: string; starts_at: string; ends_at: string }

function scheduleError(error: unknown) {
  if (error instanceof AuthApiError) return firstFieldMessage(error) ?? errorMessage(error)
  return errorMessage(error)
}

function IntervalEditor<T extends Interval>({ intervals, onChange, onAdd }: {
  intervals: T[]; onChange: (rows: T[]) => void; onAdd: () => void;
}) {
  function update(index: number, patch: Partial<Interval>) {
    onChange(intervals.map((row, i) => i === index ? { ...row, ...patch } : row))
  }
  return <>
    {intervals.map((row, index) => <div className="schedule-interval" key={index}>
      <label>{label('from')}<input type="time" required value={row.start} onChange={(e) => update(index, { start: e.target.value })} /></label>
      <label>{label('to')}<input type="time" required disabled={row.end === '24:00'} value={row.end === '24:00' ? '00:00' : row.end}
        onChange={(e) => update(index, { end: e.target.value })} /></label>
      <label className="schedule-check"><input type="checkbox" checked={row.end === '24:00'}
        onChange={(e) => update(index, { end: e.target.checked ? '24:00' : '17:00' })} />{label('end_at_midnight')}</label>
      <button type="button" onClick={() => onChange(intervals.filter((_, i) => i !== index))}>{label('remove')}</button>
    </div>)}
    <button type="button" onClick={onAdd} disabled={intervals.length >= 8}>{label('add_interval')}</button>
  </>
}

function PolicyForm({ draft, setDraft, save, today }: {
  draft: Policy; setDraft: (value: Policy) => void; save: (event: FormEvent) => void; today: string;
}) {
  return <form onSubmit={save} className="tenant-panel">
    <h3>{label('booking_window')}</h3>
    <label>{label('window_mode')}<select value={draft.mode} onChange={(event) => {
      const mode = event.target.value as Policy['mode']
      setDraft({ ...draft, mode, rolling_days: mode === 'ROLLING' ? 14 : null,
        fixed_start_date: mode === 'FIXED' ? today : null,
        fixed_end_date: mode === 'FIXED' ? addDays(today, 14) : null })
    }}><option value="ROLLING">{label('rolling')}</option><option value="FIXED">{label('fixed')}</option></select></label>
    {draft.mode === 'ROLLING' ? <label>{label('rolling_days')}<input type="number" min="1" max="90" required value={draft.rolling_days ?? ''}
      onChange={(e) => setDraft({ ...draft, rolling_days: e.target.valueAsNumber })} /></label> : <>
      <label>{label('first_date')}<input type="date" required value={draft.fixed_start_date ?? ''}
        onChange={(e) => setDraft({ ...draft, fixed_start_date: e.target.value })} /></label>
      <label>{label('last_date')}<input type="date" required value={draft.fixed_end_date ?? ''}
        onChange={(e) => setDraft({ ...draft, fixed_end_date: e.target.value })} /></label>
      {draft.fixed_end_date && draft.fixed_end_date < today && <p role="status">{label('expired')}</p>}
    </>}
    <label>{label('notice_minutes')}<input type="number" min="0" max="10080" required value={draft.minimum_notice_minutes}
      onChange={(e) => setDraft({ ...draft, minimum_notice_minutes: e.target.valueAsNumber })} /></label>
    <label>{label('gap_minutes')}<input type="number" min="0" max="180" required value={draft.appointment_gap_minutes}
      onChange={(e) => setDraft({ ...draft, appointment_gap_minutes: e.target.valueAsNumber })} /></label>
    <label>{label('slot_increment')}<select value={draft.slot_increment_minutes}
      onChange={(e) => setDraft({ ...draft, slot_increment_minutes: Number(e.target.value) })}>
      {[5, 10, 15, 30].map((value) => <option key={value} value={value}>{formatCount(value)}</option>)}
    </select></label>
    <button type="submit">{label('save_policy')}</button>
  </form>
}

export function MySchedule({ tenantId, enabled }: { tenantId: string; enabled: boolean }) {
  useTranslation()
  const today = tehranToday()
  const path = prefix(tenantId) + 'scheduling/me/'
  const [policy, setPolicy] = useState<Policy>()
  const [weekly, setWeekly] = useState<WeeklyInterval[]>()
  const [policyRevision, setPolicyRevision] = useState('0')
  const [weeklyRevision, setWeeklyRevision] = useState('0')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [loadKey, reload] = useState(0)
  const [calendarKey, refreshCalendar] = useState(0)

  useEffect(() => {
    let active = true
    void Promise.all([
      client.tenantRequest<Policy & Revision & { timezone: string }>(path + 'policy/'),
      client.tenantRequest<{ intervals: WeeklyInterval[] } & Revision>(path + 'weekly/'),
    ]).then(([currentPolicy, currentWeek]) => {
      if (!active) return
      const { revision, timezone, ...fields } = currentPolicy
      if (timezone !== 'Asia/Tehran') throw new AuthApiError('invalid_response')
      setPolicy(fields); setPolicyRevision(revision)
      setWeekly(currentWeek.intervals); setWeeklyRevision(currentWeek.revision)
      setError('')
    }).catch((failure) => { if (active) setError(scheduleError(failure)) })
    return () => { active = false }
  }, [path, loadKey])

  async function save<T>(section: string, body: object, revision: string, updated: (result: T & Revision) => void,
    refreshRevision: (revision: string) => void) {
    setBusy(true); setError(''); setNotice('')
    try {
      const result = await client.tenantRequest<T & Revision>(path + section, { method: 'PUT', body, revision })
      updated(result); refreshRevision(result.revision)
      refreshCalendar((key) => key + 1)
      setNotice(label('saved'))
    } catch (failure) {
      const stale = failure instanceof AuthApiError && failure.code === 'stale_revision'
      setError(stale ? label('stale') : scheduleError(failure))
      if (stale) {
        try {
          refreshRevision((await client.tenantRequest<Revision>(path + section)).revision)
        } catch (refreshFailure) { setError(scheduleError(refreshFailure)) }
      }
    } finally { setBusy(false) }
  }

  function updateDay(day: number, kind: WeeklyInterval['kind'], rows: WeeklyInterval[]) {
    setWeekly((previous) => [...(previous ?? []).filter((row) => row.weekday !== day || row.kind !== kind), ...rows])
  }

  return <section className="schedule-workspace">
    <h2>{label('my_schedule')}</h2>
    <p>{label('tehran_timezone')}</p>
    {!enabled && <p>{label('setup_optional')}</p>}
    {error && <p role="alert">{error}</p>}
    {notice && <p role="status">{notice}</p>}
    {!policy || !weekly ? (error ? <button onClick={() => reload((key) => key + 1)}>{label('reload')}</button> : <p role="status">{label('loading')}</p>) :
      <fieldset disabled={busy} className="schedule-editor">
        <PolicyForm draft={policy} setDraft={setPolicy} today={today} save={(event) => {
          event.preventDefault()
          void save('policy/', policy, policyRevision, (result) => {
            setWeeklyRevision((value) => value === policyRevision ? result.revision : value)
          }, setPolicyRevision)
        }} />
        <form className="tenant-panel" onSubmit={(event) => {
          event.preventDefault()
          void save<{ intervals: WeeklyInterval[] }>('weekly/', { intervals: weekly }, weeklyRevision,
            (result) => {
              setWeekly(result.intervals)
              setPolicyRevision((value) => value === weeklyRevision ? result.revision : value)
            }, setWeeklyRevision)
        }}>
          <h3>{label('weekly_hours')}</h3>
          <p>{label('overnight')}</p>
          {weekdays.map(day => {
            const intervals = weekly.filter(row => row.weekday === day)
            const working = intervals.filter(row => row.kind === 'WORK')
            return <details className="schedule-day" key={day}>
              <summary>
                <strong>{label(`weekday_${day}`)}</strong>
                <span>{working.length === 0 ? label('closed') : working.map((row, index) =>
                  <bdi key={index}>{row.start}–{row.end}</bdi>)}</span>
              </summary>
              {(['WORK', 'BREAK'] as const).map(kind => {
                const rows = intervals.filter(row => row.kind === kind)
                return <fieldset key={kind}>
                  <legend>{label(kind === 'WORK' ? 'working_hours' : 'recurring_breaks')}</legend>
                  <IntervalEditor intervals={rows} onChange={next => updateDay(day, kind, next)}
                    onAdd={() => updateDay(day, kind, [...rows, { ...blankInterval, weekday: day, kind }])} />
                  {kind === 'WORK' && rows.length === 0 && <p>{label('closed')}</p>}
                </fieldset>
              })}
            </details>
          })}
          <button type="submit">{label('save_week')}</button>
        </form>
      </fieldset>}
    <CalendarExceptions path={path} today={today} refreshKey={calendarKey} />
  </section>
}

function CalendarExceptions({ path, today, refreshKey }: { path: string; today: string; refreshKey: number }) {
  const [date, setDate] = useState(today)
  const [rows, setRows] = useState<Interval[]>([])
  const [saved, setSaved] = useState<Override[]>([])
  const [blocks, setBlocks] = useState<Block[]>([])
  const [draftBlock, setDraftBlock] = useState({ start: `${today}T12:00`, end: `${today}T13:00`, key: '' })
  const [overrideRevision, setOverrideRevision] = useState<string>()
  const [blockRevision, setBlockRevision] = useState<string>()
  const [refresh, reload] = useState(0)
  const [busy, setBusy] = useState(false)
  const [notice, setNotice] = useState('')
  const [error, setError] = useState('')
  const latest = addDays(today, 365)
  const listStart = date || today
  const listEnd = addDays(listStart, Math.min(31, Math.round((Date.parse(latest) - Date.parse(listStart)) / 86_400_000) + 1))
  const query = `?from=${listStart}&to=${listEnd}`

  useEffect(() => {
    let active = true
    void Promise.all([
      client.tenantRequest<{ overrides: Override[] } & Revision>(path + 'overrides/' + query),
      client.tenantRequest<{ blocks: Block[] } & Revision>(path + 'blocks/' + query),
    ]).then(([overrides, currentBlocks]) => {
      if (!active) return
      setSaved(overrides.overrides); setBlocks(currentBlocks.blocks)
      setOverrideRevision(overrides.revision); setBlockRevision(currentBlocks.revision)
    }).catch((failure) => { if (active) setError(scheduleError(failure)) })
    return () => { active = false }
  }, [path, query, refresh, refreshKey])

  async function write(target: string, options: NonNullable<Parameters<AuthClient['tenantRequest']>[1]>, after?: () => void) {
    setBusy(true); setError(''); setNotice('')
    try {
      await client.tenantRequest(path + target, options)
      after?.()
      setNotice(label('saved'))
      setOverrideRevision(undefined); setBlockRevision(undefined)
      reload((version) => version + 1)
    } catch (failure) {
      const stale = failure instanceof AuthApiError && failure.code === 'stale_revision'
      setError(stale ? label('stale') : scheduleError(failure))
      if (stale) {
        setOverrideRevision(undefined); setBlockRevision(undefined)
        reload((version) => version + 1)
      }
    } finally { setBusy(false) }
  }

  function saveBlock(event: FormEvent) {
    event.preventDefault()
    const starts_at = utcFromWall(draftBlock.start, false)
    const ends_at = utcFromWall(draftBlock.end, true)
    if (!starts_at || !ends_at || starts_at >= ends_at) { setError(label('invalid_block')); return }
    const key = draftBlock.key || crypto.randomUUID()
    setDraftBlock({ ...draftBlock, key })
    void write(`blocks/${key}/`, { method: 'PUT', revision: blockRevision, body: { starts_at, ends_at } }, () => {
      setDraftBlock((value) => ({ ...value, key: '' }))
    })
  }

  return <fieldset disabled={busy} className="schedule-editor">
    {error && <p role="alert">{error} <button type="button" onClick={() => reload((version) => version + 1)}>{label('reload')}</button></p>}
    {notice && <p role="status">{notice}</p>}
    <form className="tenant-panel" onSubmit={(event) => {
      event.preventDefault()
      void write(`overrides/${date}/`, { method: 'PUT', revision: overrideRevision, body: { intervals: rows } })
    }}>
      <h3>{label('date_overrides')}</h3>
      <p>{label('override_help')}</p>
      <label>{label('date')}<input type="date" value={date} min={today} max={latest} required onChange={(event) => {
        const next = event.target.value
        setDate(next); setRows([]); setOverrideRevision(undefined); setBlockRevision(undefined)
      }} /></label>
      {saved.find((item) => item.date === date) && <button type="button"
        onClick={() => setRows(saved.find((item) => item.date === date)?.intervals ?? [])}>{label('load_override')}</button>}
      <IntervalEditor intervals={rows} onChange={setRows} onAdd={() => setRows([...rows, blankInterval])} />
      <div className="tenant-actions"><button type="submit" disabled={!overrideRevision || !rows.length}>{label('save_override')}</button>
        <button type="button" disabled={!overrideRevision || !date || !saved.some((item) => item.date === date)}
          onClick={() => void write(`overrides/${date}/`, { method: 'PUT', revision: overrideRevision, body: { intervals: [] } }, () => setRows([]))}>{label('restore_week')}</button></div>
    </form>
    <form className="tenant-panel" onSubmit={saveBlock}>
      <h3>{label('time_blocks')}</h3>
      <p>{label('block_help')}</p>
      <label>{label('starts_at')}<input type="datetime-local" required value={draftBlock.start}
        onChange={(e) => setDraftBlock({ ...draftBlock, start: e.target.value })} /></label>
      <label>{label('ends_at')}<input type="datetime-local" required value={draftBlock.end}
        onChange={(e) => setDraftBlock({ ...draftBlock, end: e.target.value })} /></label>
      <div className="tenant-actions"><button type="submit" disabled={!blockRevision}>{label('save_block')}</button>
        {draftBlock.key && <button type="button" onClick={() => setDraftBlock((value) => ({ ...value, key: '' }))}>{label('new_block')}</button>}</div>
      <ul className="tenant-list">{blocks.map((block) => <li key={block.key}>
        <bdi>{formatTehran(block.starts_at)} – {formatTehran(block.ends_at)}</bdi>
        <button type="button" onClick={() => setDraftBlock({ key: block.key,
          start: tehranWall(new Date(block.starts_at)), end: tehranWall(new Date(block.ends_at)) })}>{label('edit')}</button>
        <button type="button" disabled={!blockRevision} onClick={() => void write(`blocks/${block.key}/`,
          { method: 'DELETE', revision: blockRevision }, () => {
            if (draftBlock.key === block.key) setDraftBlock((value) => ({ ...value, key: '' }))
          })}>{label('remove')}</button>
      </li>)}</ul>
    </form>
  </fieldset>
}

export type SelectedOffering = { id: string; configuration_revision: string }
type Slot = { starts_at: string; state: 'AVAILABLE' | 'BOOKED' | 'HELD' | 'UNAVAILABLE' }
type AvailabilityResult = {
  customer_duration_minutes: number; starts_at: string[]; slots?: Slot[];
  hold_creation_enabled?: boolean; checkout_enabled?: boolean;
}

export function AdvisoryTimes({ tenantId, providerId, offerings, refresh }: {
  tenantId: string; providerId: string; offerings: SelectedOffering[]; refresh: () => void;
}) {
  useTranslation()
  const { session } = useSession()
  const navigate = useNavigate()
  const hold = useBookingCommand()
  const today = tehranToday()
  const [date, setDate] = useState(today)
  const [query, setQuery] = useState<{ date: string; selection: string; version: number }>()
  const [result, setResult] = useState<AvailabilityResult>()
  const [selected, setSelected] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [reserving, setReserving] = useState(false)
  const generation = useRef({ current: 0, writing: false })
  const selection = JSON.stringify(offerings)
  const authenticated = session?.state === 'authenticated'
  const active = query?.selection === selection && query.date === date
  const offered = active ? result : undefined
  useEffect(() => {
    const operation = generation.current
    return () => { operation.current++ }
  }, [])

  useEffect(() => {
    if (!active || !authenticated || !query) return
    const controller = new AbortController()
    const operation = generation.current
    function load(initial = false) {
      if (reading || operation.writing || Date.now() < retryAt || (!initial && document.hidden)) return
      reading = true
      const version = operation.current
      void client.tenantRequest<AvailabilityResult>(
        prefix(tenantId) + `providers/${providerId}/availability/`,
        { method: 'POST', signal: controller.signal,
          body: { from: date, to: addDays(date, 1), offerings: JSON.parse(selection) as SelectedOffering[] } },
      ).then(response => {
        if (controller.signal.aborted || version !== operation.current) return
        setResult(response); setError('')
        setSelected(value => response.starts_at.includes(value) ? value : '')
      }, failure => {
        if (controller.signal.aborted || version !== operation.current) return
        if (failure instanceof AuthApiError) retryAt = Date.now() + (failure.retryAfter ?? 0) * 1000
        setResult(undefined); setSelected(''); setError(scheduleError(failure))
      }).finally(() => {
        reading = false
        if (!controller.signal.aborted && version === operation.current) setBusy(false)
      })
    }
    let retryAt = 0
    let reading = false
    load(true)
    const interval = window.setInterval(() => load(), 15_000)
    const onFocus = () => load()
    window.addEventListener('focus', onFocus)
    document.addEventListener('visibilitychange', onFocus)
    return () => {
      controller.abort(); window.clearInterval(interval)
      window.removeEventListener('focus', onFocus)
      document.removeEventListener('visibilitychange', onFocus)
    }
  }, [active, authenticated, date, providerId, query, selection, tenantId])

  function calculate(event: FormEvent) {
    event.preventDefault()
    if (generation.current.writing) return
    setBusy(true); setResult(undefined); setSelected(''); setError('')
    setQuery({ date, selection, version: (query?.version ?? 0) + 1 })
  }

  async function reserve() {
    const operation = generation.current
    if (operation.writing || !selected || !offered?.starts_at.includes(selected)) return
    operation.writing = true
    const id = ++operation.current
    setReserving(true); setBusy(true); setError('')
    try {
      const appointment = await hold<Appointment>(prefix(tenantId) + `providers/${providerId}/holds/`,
        { starts_at: selected, offerings })
      if (id === operation.current) void navigate(appointmentPath + '/' + appointment.id)
    } catch (failure) {
      if (id === operation.current) {
        setResult(undefined); setSelected('')
        setError(scheduleError(failure))
        setQuery({ date, selection, version: (query?.version ?? 0) + 1 })
      }
    } finally {
      operation.writing = false
      if (id === operation.current) { setReserving(false); setBusy(false) }
    }
  }

  const slots = offered?.slots ?? offered?.starts_at.map(starts_at => ({ starts_at, state: 'AVAILABLE' as const }))
  return <section className="tenant-panel">
    <h3>{label('appointment_times')}</h3>
    <p>{label('advisory')}</p>
    <form onSubmit={calculate}>
      <label>{label('date')}<input type="date" value={date} min={today} max={addDays(today, 90)} required disabled={reserving} onChange={(event) => {
        generation.current.current++
        setBusy(false); setResult(undefined); setSelected(''); setError(''); setDate(event.target.value)
      }} /></label>
      <button type="submit" disabled={busy || !offerings.length}>{label('check_times')}</button>
    </form>
    {error && <p role="alert">{error} <button type="button" onClick={refresh}>{label('refresh_services')}</button></p>}
    {busy && <p role="status">{label('loading')}</p>}
    {offered && (slots?.length ? <>
      <p>{label('duration', { minutes: formatCount(offered.customer_duration_minutes) })}</p>
      <ul className="schedule-starts">{slots.map(slot => <li key={slot.starts_at}>
        <button type="button" aria-pressed={selected === slot.starts_at && slot.state === 'AVAILABLE'}
          disabled={reserving || slot.state !== 'AVAILABLE'} onClick={() => setSelected(slot.starts_at)}>
          <bdi>{formatTehran(slot.starts_at)}</bdi>
          {offered.slots && <> · {tr('payments:slot_' + slot.state.toLowerCase())}</>}
        </button>
      </li>)}</ul>
    </> : <p role="status">{label('no_times')}</p>)}
    {selected && offered && <p role="status">{label('time_selected')} <bdi>{formatTehran(selected)}</bdi></p>}
    {selected && offered && (offered.hold_creation_enabled ? session?.profile_complete
      ? <button type="button" disabled={busy} onClick={() => void reserve()}>
        {tr(offered.checkout_enabled ? 'payments:reserve' : 'bookings:reserve_preview')}
      </button>
      : <Link to="/app">{tr('bookings:complete_profile')}</Link>
      : <p>{tr('bookings:preview_disabled')}</p>)}
  </section>
}
