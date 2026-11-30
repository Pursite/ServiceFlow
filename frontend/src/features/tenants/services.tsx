import { apiFeedback } from '../../i18n/api-errors'
import { formatAmount, formatCount, formatList } from '../../i18n/format'
import { feedback, language, tr } from '../../i18n'
import { useTranslation } from 'react-i18next'
import { useCallback, useEffect, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { Link, useParams } from 'react-router'
import { AuthApiError, AuthClient } from '../auth/api/client'
import { errorMessage, firstFieldMessage } from '../auth/api/errors'
import { useSession } from '../auth/hooks/session-context'
import './workspace.css'

type Page<T> = { results: T[]; next: string | null; previous: string | null }
type Currency = { code: string; minor_units: number }
type Configuration = { currency: Currency | null; locked: boolean; revision: number; supported_currencies: Currency[] }
type TextFields = { name: string | null; name_fa: string | null; description: string | null; description_fa: string | null }
type PublicOffering = { id: string; name: string; description: string; service_id: string; currency: string; price_amount: string; duration_minutes: number }
type Offering = PublicOffering & {
  provider_id: string; provider_display_name: string; provider_membership_status: string
  definition_kind: 'TEMPLATE' | 'CUSTOM'; template_slug: string | null
  buffer_before_minutes: number; buffer_after_minutes: number; is_active: boolean
  base_text: TextFields; overrides: TextFields; revision: string; updated_at: string
}
type Template = {
  slug: string; display_name: string; suggested_duration_minutes: number | null
  existing_offering_id: string | null
}
type Provider = { id: string; display_name: string; biography: string; professions: { slug: string; display_name: string }[] }

const client = new AuthClient()
const get = <T,>(path: string) => client.tenantRequest<T>(path)
const textKeys = ['name', 'name_fa', 'description', 'description_fa'] as const
const textLabels = { name: 'catalog:service_name', name_fa: 'catalog:persian_name', description: 'catalog:description', description_fa: 'catalog:persian_description' }

function catalogError(error: unknown) {
  if (error instanceof AuthApiError) {
    const messages: Record<string, string> = {
      stale_revision: tr('catalog:the_saved_values_changed_review_the_latest_values'),
      currency_locked: tr('catalog:this_business_already_has_an_offering_its_currency'),
      currency_changed: tr('catalog:the_currency_changed_refresh_the_currency_before_submitting'),
      service_currency_required: tr('catalog:the_owner_needs_to_set_the_business_currency'),
      template_unavailable: tr('catalog:this_template_can_no_longer_be_selected'),
      offering_exists: tr('catalog:you_already_have_an_offering_for_this_template'),
      idempotency_conflict: tr('catalog:this_request_key_was_already_used_for_different'),
      invalid_transition: tr('catalog:the_current_workspace_or_member_status_does_not'),
    }
    const field = firstFieldMessage(error)
    if (field) return field
    if (Object.hasOwn(messages, error.code)) return messages[error.code]
  }
  return errorMessage(error)
}

function useCatalogPage<T>(path: string | null) {
  const [page, setPage] = useState<Page<T>>()
  const [error, setError] = useState('')
  const [missing, setMissing] = useState(false)
  const revision = useRef({ latest: 0 })

  const move = useCallback(async (url: string) => {
    const request = ++revision.current.latest
    try {
      const result = await get<Page<T>>(url)
      if (revision.current.latest === request) { setPage(result); setError(''); setMissing(false) }
    } catch (failure) {
      if (revision.current.latest === request) {
        setMissing(failure instanceof AuthApiError && failure.status === 404)
        setError(catalogError(failure))
      }
    }
  }, [])

  useEffect(() => {
    const counter = revision.current
    if (path) void move(path)
    return () => { counter.latest++ }
  }, [path, move])

  return { page, error, missing, move, setPage }
}

function PageButtons({ page, onMove }: { page?: Page<unknown>; onMove: (url: string) => void }) {
  useTranslation()
  return <div className="tenant-actions">
    {page?.previous && <button type="button" onClick={() => onMove(page.previous!)}>{tr('catalog:previous_page')}</button>}
    {page?.next && <button type="button" onClick={() => onMove(page.next!)}>{tr('catalog:next_page')}</button>}
  </div>
}

function isolated(value: string) {
  return language() === 'fa' ? '⁨' + value + '⁩' : value
}

function offeringName(row: Offering) {
  if (language() === 'en') return row.name
  return (row.overrides.name_fa ?? row.base_text.name_fa) || row.name
}

function TermsHint({ row }: { row: Offering }) {
  useTranslation()
  return <p><bdi>{formatAmount(row.price_amount)}</bdi> <bdi dir="ltr">{row.currency}</bdi> · {minutes(row.duration_minutes)} · {tr('catalog:preparation', { value: formatCount(row.buffer_before_minutes) })} · {tr('catalog:recovery', { value: formatCount(row.buffer_after_minutes) })} · {row.is_active ? tr('catalog:active') : tr('catalog:inactive')}</p>
}

function minutes(value: number) {
  return tr('catalog:minutes', { count: value, value: formatCount(value) })
}

function MoneyInput({ currency, initial }: { currency: Currency; initial?: string }) {
  useTranslation()
  const fraction = currency.minor_units ? '(\\.[0-9]{1,' + currency.minor_units + '})?' : ''
  return <label>{tr('catalog:amount_label', { currency: isolated(currency.code) })}<input dir="ltr"
    name="price_amount" inputMode={currency.minor_units ? 'decimal' : 'numeric'}
    pattern={'(0|[1-9][0-9]{0,11})' + fraction} required maxLength={16} defaultValue={initial}
  /></label>
}

function MinutesInput({ name, label, max, min = 0, initial }: {
  name: string; label: string; max: number; min?: number; initial?: number
}) {
  return <label>{label}<input name={name} dir="ltr" type="number" min={min} max={max} step={1} required defaultValue={initial} /></label>
}

function offeringData(form: FormData, personal: boolean) {
  const price_amount = String(form.get('price_amount') ?? '')
  const duration_minutes = Number(form.get('duration_minutes'))
  if (!personal) return { price_amount, duration_minutes }
  return {
    price_amount, duration_minutes,
    buffer_before_minutes: Number(form.get('buffer_before_minutes')),
    buffer_after_minutes: Number(form.get('buffer_after_minutes')),
  }
}

function TextInputs({ template, current, inherited }: {
  template: boolean; current?: TextFields; inherited?: TextFields
}) {
  useTranslation()
  return <fieldset className="tenant-panel">
    <legend>{template ? tr('catalog:personal_display_text') : tr('catalog:service_details')}</legend>
    {textKeys.map((name) => <div key={name}>
      <label>{tr(textLabels[name])}
        {name.startsWith('description')
          ? <textarea dir="auto" name={name} maxLength={1000} defaultValue={current?.[name] ?? ''} placeholder={inherited?.[name] ?? undefined} />
          : <input dir="auto" name={name} maxLength={120} required={name === 'name' && !template} defaultValue={current?.[name] ?? ''} placeholder={inherited?.[name] ?? undefined} />}
      </label>
      {template && name !== 'name' && <label>
        <input type="checkbox" name={'clear_' + name} defaultChecked={current?.[name] === ''} />
        {name === 'name_fa' ? tr('catalog:use_english_for_the_persian_display_name') : tr('catalog:hide_this_description')}
      </label>}
    </div>)}
  </fieldset>
}

function displayData(form: FormData, template: boolean) {
  return Object.fromEntries(textKeys.map((name) => {
    const value = String(form.get(name) ?? '').trim()
    return [name, template ? (form.has('clear_' + name) ? '' : value || null) : value]
  }))
}

function CreateForm({ prefix, currency, template, onCreated }: {
  prefix: string; currency: Currency; template?: Template; onCreated: (row: Offering) => void
}) {
  useTranslation()
  const { mutate, busy } = useSession()
  const attempt = useRef<{ body: string; key: string } | undefined>(undefined)
  const [error, setError] = useState('')
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    const text = displayData(form, Boolean(template))
    const body = {
      ...offeringData(form, true), currency: currency.code, is_active: form.has('is_active'),
      ...(template ? {
        template_slug: template.slug,
        ...Object.fromEntries(Object.entries(text).map(([name, value]) => [name + '_override', value])),
      } : text),
    }
    const signature = JSON.stringify(body)
    if (attempt.current?.body !== signature) attempt.current = { body: signature, key: crypto.randomUUID() }
    const idempotencyKey = attempt.current.key
    try {
      setError('')
      const row = await mutate((api) => api.tenantRequest<Offering>(
        prefix + 'me/offerings/' + (template ? 'from-template/' : 'custom/'),
        { method: 'POST', body, idempotencyKey },
      ))
      attempt.current = undefined
      onCreated(row)
    } catch (failure) { setError(catalogError(failure)) }
  }
  return <form onSubmit={(event) => void submit(event)}>
    {error && <p role="alert">{feedback(apiFeedback(error))}</p>}
    <TextInputs template={Boolean(template)} />
    <MoneyInput currency={currency} />
    <MinutesInput name="duration_minutes" label={tr('catalog:duration_minutes')} min={1} max={720}
      initial={template?.suggested_duration_minutes ?? undefined} />
    <MinutesInput name="buffer_before_minutes" label={tr('catalog:preparation_minutes')} max={180} initial={0} />
    <MinutesInput name="buffer_after_minutes" label={tr('catalog:recovery_minutes')} max={180} initial={0} />
    <label><input type="checkbox" name="is_active" /> {tr('catalog:activate_this_offering')}</label>
    <button disabled={busy}>{tr('catalog:save_new_offering')}</button>
  </form>
}

function TemplatePicker({ prefix, select }: { prefix: string; select: (template: Template) => void }) {
  useTranslation()
  const [search, setSearch] = useState('')
  const [scope, setScope] = useState('recommended')
  const [submittedSearch, setSubmittedSearch] = useState('')
  const params = new URLSearchParams({ search: submittedSearch, scope, lang: language() })
  return <section>
    <h3>{tr('catalog:choose_a_template')}</h3>
    <form onSubmit={(event) => { event.preventDefault(); setSubmittedSearch(search) }}>
      <label>{tr('catalog:search_templates')}<input value={search} maxLength={100} onChange={(event) => setSearch(event.target.value)} /></label>
      <label>{tr('catalog:template_scope')}<select value={scope} onChange={(event) => setScope(event.target.value)}>
        <option value="recommended">{tr('catalog:recommended')}</option><option value="all">{tr('catalog:all_active_templates')}</option>
      </select></label>
      <button>{tr('catalog:search')}</button>
    </form>
    <TemplateResults path={prefix + 'me/templates/?' + params} select={select} />
  </section>
}

function TemplateResults({ path, select }: { path: string; select: (template: Template) => void }) {
  useTranslation()
  const { page, error, move } = useCatalogPage<Template>(path)
  if (error) return <p role="alert">{feedback(apiFeedback(error))}</p>
  if (!page) return <p role="status">{tr('catalog:loading_templates')}</p>
  return <>
    {page.results.length === 0 && <p>{tr('catalog:no_templates_match_try_all_active_templates_or')}</p>}
    <ul className="tenant-list">{page.results.map((item) => <li key={item.slug}>
      <button type="button" disabled={Boolean(item.existing_offering_id)} onClick={() => select(item)}>{item.display_name}</button>
      {item.existing_offering_id && <span>{tr('catalog:already_configured')}</span>}
    </li>)}</ul>
    <PageButtons page={page} onMove={(url) => void move(url)} />
  </>
}

function EditOffering({ initial, prefix, currency, ownerOverride, reload, onSaved }: {
  initial: Offering; prefix: string; currency: Currency; ownerOverride: boolean
  reload: () => Promise<Offering>; onSaved: (row: Offering) => void
}) {
  useTranslation()
  const { mutate, busy } = useSession()
  const formRef = useRef<HTMLFormElement>(null)
  const [current, setCurrent] = useState(initial)
  const [baseline, setBaseline] = useState(initial)
  const [stale, setStale] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const personal = !ownerOverride
  const template = initial.definition_kind === 'TEMPLATE'
  const privatePath = prefix + 'me/offerings/' + initial.id + '/'
  const target = personal ? privatePath : prefix + 'providers/' + initial.provider_id + '/offerings/' + initial.id + '/commercial-terms/'

  function values(row: Offering): Record<string, unknown> {
    return {
      price_amount: row.price_amount,
      duration_minutes: row.duration_minutes,
      ...(personal ? {
        buffer_before_minutes: row.buffer_before_minutes,
        buffer_after_minutes: row.buffer_after_minutes,
        ...(template ? row.overrides : row.base_text),
      } : {}),
    }
  }

  function formValues(form: HTMLFormElement): Record<string, unknown> {
    const data = new FormData(form)
    return { ...offeringData(data, personal), ...(personal ? displayData(data, template) : {}) }
  }

  function refreshInputs(row: Offering, keepUnsaved: boolean) {
    const form = formRef.current
    if (!form) return
    const entered = formValues(form)
    const previous = values(baseline)
    for (const [field, value] of Object.entries(values(row))) {
      if (keepUnsaved && entered[field] !== previous[field]) continue
      const input = form.elements.namedItem(field)
      if (input instanceof HTMLInputElement || input instanceof HTMLTextAreaElement) {
        input.value = value == null ? '' : String(value)
      }
      const clear = form.elements.namedItem('clear_' + field)
      if (clear instanceof HTMLInputElement) clear.checked = value === ''
    }
    setBaseline(row)
  }

  async function save(data: Record<string, unknown>, activation = false) {
    setError(''); setNotice('')
    try {
      const row = await mutate((api) => api.tenantRequest<Offering>(
        activation ? privatePath + 'activation/' : target,
        { method: activation ? 'PUT' : 'PATCH', body: data, revision: current.revision },
      ))
      setCurrent(row)
      refreshInputs(row, activation)
      onSaved(row)
      setNotice(tr('catalog:changes_saved'))
    } catch (failure) {
      if (failure instanceof AuthApiError && failure.code === 'stale_revision') setStale(true)
      setError(catalogError(failure))
    }
  }

  async function loadCurrent() {
    try {
      const latest = await reload()
      setCurrent(latest)
      refreshInputs(latest, true)
      setStale(false); setError('')
      setNotice(tr('catalog:latest_values_loaded_your_unsaved_inputs_are_still'))
    } catch (failure) { setError(catalogError(failure)) }
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const data = formValues(event.currentTarget)
    const previous = values(baseline)
    for (const [field, value] of Object.entries(data)) {
      if (value === previous[field]) delete data[field]
    }
    if (!Object.keys(data).length) { setNotice(tr('catalog:no_changes_to_save')); return }
    void save(data)
  }

  return <>
    <TermsHint row={current} />
    {error && <p role="alert">{feedback(apiFeedback(error))}</p>}
    {notice && <p role="status">{feedback(apiFeedback(notice))}</p>}
    {stale && <button type="button" disabled={busy} onClick={() => void loadCurrent()}>{tr('catalog:load_latest_values')}</button>}
    <form ref={formRef} onSubmit={submit}>
      {personal && <TextInputs template={template} current={template ? initial.overrides : initial.base_text} inherited={initial.base_text} />}
      <MoneyInput currency={currency} initial={initial.price_amount} />
      <MinutesInput name="duration_minutes" label={tr('catalog:duration_minutes')} min={1} max={720} initial={initial.duration_minutes} />
      {personal && <>
        <MinutesInput name="buffer_before_minutes" label={tr('catalog:preparation_minutes')} max={180} initial={initial.buffer_before_minutes} />
        <MinutesInput name="buffer_after_minutes" label={tr('catalog:recovery_minutes')} max={180} initial={initial.buffer_after_minutes} />
      </>}
      <div className="tenant-actions">
        <button disabled={busy || stale}>{personal ? tr('catalog:save_offering') : tr('catalog:save_price_and_duration')}</button>
        {personal && <button type="button" disabled={busy || stale}
          onClick={() => void save({ is_active: !current.is_active }, true)}>{current.is_active ? tr('catalog:deactivate_offering') : tr('catalog:activate_offering')}</button>}
      </div>
    </form>
  </>
}

export function MyServices({ tenantId, providerEnabled }: { tenantId: string; providerEnabled: boolean }) {
  useTranslation()
  const prefix = '/api/v1/tenants/' + tenantId + '/catalog/'
  const { page, error, move, setPage } = useCatalogPage<Offering>(prefix + 'me/offerings/')
  const [configuration, setConfiguration] = useState<Configuration>()
  const [currencyError, setCurrencyError] = useState('')
  const [creating, setCreating] = useState<Template | 'custom'>()
  const [editing, setEditing] = useState<Offering>()
  const [notice, setNotice] = useState('')
  const loadCurrency = useCallback(async () => {
    try {
      setConfiguration(await get<Configuration>(prefix + 'currency/')); setCurrencyError('')
    } catch (failure) { setCurrencyError(catalogError(failure)) }
  }, [prefix])
  useEffect(() => { void loadCurrency() }, [loadCurrency])
  const currency = configuration?.currency

  function created(row: Offering) {
    setCreating(undefined); setNotice(tr('catalog:offering_saved')); setEditing(row)
    void move(prefix + 'me/offerings/')
  }

  return <section>
    <h2>{tr('catalog:my_services')}</h2>
    <p>{tr('catalog:service_setup_is_optional')} {providerEnabled ? tr('catalog:your_provider_eligibility_is_enabled') : tr('catalog:your_provider_eligibility_is_disabled_you_can_still')} {tr('catalog:appointment_scheduling_is_unavailable')}</p>
    {notice && <p role="status">{feedback(apiFeedback(notice))}</p>}
    {error && <p role="alert">{feedback(apiFeedback(error))}</p>}
    {currencyError && <p role="alert">{feedback(apiFeedback(currencyError))}</p>}
    {!configuration && !currencyError && <p role="status">{tr('catalog:loading_currency')}</p>}
    {configuration && !currency && <p>{tr('catalog:the_owner_must_set_the_operational_currency_before')}</p>}
    <button type="button" onClick={() => void loadCurrency()}>{tr('catalog:refresh_currency')}</button>
    {currency && <button type="button" onClick={() => { setCreating('custom'); setEditing(undefined) }}>{tr('catalog:add_custom_service')}</button>}
    {creating && currency && <section>
      <h3>{creating === 'custom' ? tr('catalog:new_custom_service') : creating.display_name}</h3>
      <CreateForm key={(creating === 'custom' ? creating : creating.slug) + currency.code} prefix={prefix} currency={currency} template={creating === 'custom' ? undefined : creating} onCreated={created} />
    </section>}
    <TemplatePicker prefix={prefix} select={(template) => { setCreating(template); setEditing(undefined) }} />
    <h3>{tr('catalog:your_offerings')}</h3>
    {!page && !error && <p role="status">{tr('catalog:loading_offerings')}</p>}
    {page?.results.length === 0 && <p>{tr('catalog:you_have_no_configured_offerings')}</p>}
    <ul className="tenant-list">{page?.results.map((row) => <li key={row.id}>
      <strong><bdi>{offeringName(row)}</bdi></strong><TermsHint row={row} />
      <button type="button" onClick={() => { setEditing(row); setCreating(undefined) }}>{tr('catalog:edit_service', { name: isolated(offeringName(row)) })}</button>
    </li>)}</ul>
    <PageButtons page={page} onMove={(url) => void move(url)} />
    {editing && currency && <section><h3>{tr('catalog:edit_service', { name: isolated(offeringName(editing)) })}</h3>
      <EditOffering key={editing.id} initial={editing} prefix={prefix} currency={currency} ownerOverride={false}
        reload={() => get<Offering>(prefix + 'me/offerings/' + editing.id + '/')}
        onSaved={(row) => setPage((old) => old && { ...old, results: old.results.map((item) => item.id === row.id ? row : item) })} />
    </section>}
  </section>
}

function CurrencyForm({ prefix, onChanged }: { prefix: string; onChanged: () => void }) {
  useTranslation()
  const { mutate, busy } = useSession()
  const [data, setData] = useState<Configuration>()
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const path = prefix + 'currency/'
  useEffect(() => {
    let current = true
    void get<Configuration>(path).then((value) => { if (current) setData(value) })
      .catch((failure: unknown) => { if (current) setError(catalogError(failure)) })
    return () => { current = false }
  }, [path])
  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!data) return
    const code = new FormData(event.currentTarget).get('code')
    setError(''); setNotice('')
    try {
      setData(await mutate((api) => api.tenantRequest<Configuration>(path, {
        method: 'PUT', body: { code }, revision: data.revision,
      })))
      setNotice(tr('catalog:operational_currency_saved'))
      onChanged()
    } catch (failure) {
      setError(catalogError(failure))
      if (failure instanceof AuthApiError && failure.code === 'stale_revision') {
        try { setData(await get<Configuration>(path)) } catch (reloadError) { setError(catalogError(reloadError)) }
      }
    }
  }
  return <section>
    <h3>{tr('catalog:operational_currency')}</h3>
    {error && <p role="alert">{feedback(apiFeedback(error))}</p>}
    {notice && <p role="status">{feedback(apiFeedback(notice))}</p>}
    {!data && !error && <p role="status">{tr('catalog:loading_currency')}</p>}
    {data?.locked && <p>{tr('catalog:currency_locked_detail', { currency: isolated(data.currency?.code ?? '') })}</p>}
    {data && !data.locked && <form onSubmit={(event) => void save(event)}>
      <p>{tr('catalog:the_currency_locks_after_the_first_offering_is')}</p>
      <label>{tr('catalog:currency')}<select name="code" required defaultValue={data.currency?.code ?? ''}>
        <option value="">{tr('catalog:choose_a_currency')}</option>
        {data.supported_currencies.map((item) => <option key={item.code} value={item.code}>{item.code}</option>)}
      </select></label>
      <button disabled={busy}>{tr('catalog:set_currency')}</button>
    </form>}
  </section>
}

export function ProviderServices({ tenantId, memberId, canOverride, canSetCurrency, onCurrencyChanged }: {
  tenantId: string; memberId: string; canOverride: boolean
  canSetCurrency: boolean; onCurrencyChanged: () => void
}) {
  useTranslation()
  const prefix = '/api/v1/tenants/' + tenantId + '/catalog/'
  const { page, error, move, setPage } = useCatalogPage<Offering>(prefix + 'providers/offerings/')
  const [editing, setEditing] = useState<Offering>()
  const [configuration, setConfiguration] = useState<Configuration>()
  const [currencyError, setCurrencyError] = useState('')
  useEffect(() => {
    if (!canOverride) return
    let current = true
    void get<Configuration>(prefix + 'currency/').then((data) => { if (current) setConfiguration(data) })
      .catch((failure: unknown) => { if (current) setCurrencyError(catalogError(failure)) })
    return () => { current = false }
  }, [prefix, canOverride])
  async function reload(row: Offering) {
    let next: string | null = prefix + 'providers/offerings/?provider_id=' + row.provider_id
    while (next) {
      const found: Page<Offering> = await get<Page<Offering>>(next)
      const latest = found.results.find((item) => item.id === row.id)
      if (latest) return latest
      next = found.next
    }
    throw new AuthApiError('not_found', 404)
  }
  function providerName(row: Offering) {
    return row.provider_display_name?.trim() || tr('catalog:provider_label', { reference: isolated(row.provider_id.slice(0, 8)) })
  }
  return <section>
    <h2>{tr('catalog:provider_services')}</h2>
    {canSetCurrency && <CurrencyForm prefix={prefix} onChanged={onCurrencyChanged} />}
    {currencyError && <p role="alert">{feedback(apiFeedback(currencyError))}</p>}
    {error && <p role="alert">{feedback(apiFeedback(error))}</p>}
    {!page && !error && <p role="status">{tr('catalog:loading_provider_offerings')}</p>}
    {page?.results.length === 0 && <p>{tr('catalog:no_provider_offerings_are_configured')}</p>}
    <ul className="tenant-list">{page?.results.map((row) => <li key={row.id}>
      <strong>{language() === 'en' ? offeringName(row) : isolated(offeringName(row))} · {providerName(row)}</strong><TermsHint row={row} />
      {canOverride && row.provider_id !== memberId && row.provider_membership_status === 'ACTIVE' &&
        <button type="button" onClick={() => setEditing(row)}>{tr('catalog:edit_terms', { name: isolated(offeringName(row)) })}</button>}
    </li>)}</ul>
    <PageButtons page={page} onMove={(url) => void move(url)} />
    {editing && configuration?.currency && <section><h3>{tr('catalog:edit_terms', { name: isolated(offeringName(editing)) })} · {providerName(editing)}</h3>
      <EditOffering key={editing.id} initial={editing} prefix={prefix} currency={configuration.currency} ownerOverride
        reload={() => reload(editing)}
        onSaved={(row) => setPage((old) => old && { ...old, results: old.results.map((item) => item.id === row.id ? row : item) })} />
    </section>}
  </section>
}

function PublicServiceList({ path, stale }: { path: string; stale: () => void }) {
  useTranslation()
  const { page, error, move } = useCatalogPage<PublicOffering>(path)
  if (error) return <p role="alert">{feedback(apiFeedback(error))} <button type="button" onClick={stale}>{tr('catalog:refresh_providers')}</button></p>
  if (!page) return <p role="status">{tr('catalog:loading_services')}</p>
  return <>
    {page.results.length === 0 && <p>{tr('catalog:this_provider_currently_has_no_public_offerings')}</p>}
    <ul className="tenant-list">{page.results.map((row) => <li key={row.id}>
      <strong><bdi>{row.name}</bdi></strong>
      {row.description && <p dir="auto">{row.description}</p>}
      <span>{isolated(formatAmount(row.price_amount))} {isolated(row.currency)} · {minutes(row.duration_minutes)}</span>
    </li>)}</ul>
    <PageButtons page={page} onMove={(url) => void move(url)} />
  </>
}

function ProviderMenu({ tenantId, refresh }: { tenantId: string; refresh: () => void }) {
  useTranslation()
  const prefix = '/api/v1/tenants/public/' + tenantId + '/providers/'
  const lang = language()
  const { page, error, move, missing } = useCatalogPage<Provider>(prefix + '?lang=' + lang)
  useEffect(() => { if (missing) refresh() }, [missing, refresh])
  const [selected, setSelected] = useState<Provider>()
  const currentProvider = page?.results.find((provider) => provider.id === selected?.id)
  return <>
    {error && <p role="alert">{feedback(apiFeedback(error))}</p>}
    {!page && !error && <p role="status">{tr('catalog:loading_providers')}</p>}
    {page?.results.length === 0 && <p>{tr('catalog:this_business_has_no_public_service_providers')}</p>}
    <ul className="tenant-list">{page?.results.map((provider) => <li key={provider.id}>
      <button type="button" aria-pressed={selected?.id === provider.id} onClick={() => setSelected(provider)}><bdi>{provider.display_name}</bdi></button>
      {provider.biography && <p dir="auto">{provider.biography}</p>}
      {provider.professions.length > 0 && <span>{formatList(provider.professions.map((item) => isolated(item.display_name)))}</span>}
    </li>)}</ul>
    <PageButtons page={page} onMove={(url) => void move(url)} />
    {selected && <section><h2>{tr('catalog:services_from', { name: isolated(currentProvider?.display_name ?? selected.display_name) })}</h2>
      <PublicServiceList key={selected.id} path={prefix + selected.id + '/services/?lang=' + lang} stale={refresh} />
    </section>}
  </>
}

export function PublicServiceMenu() {
  const { tenantId } = useParams()
  return <CheckedServiceMenu key={tenantId} tenantId={tenantId ?? ''} />
}

function CheckedServiceMenu({ tenantId }: { tenantId: string }) {
  useTranslation()
  const [load, setLoad] = useState(0)
  const [publication, setPublication] = useState<{ attempt: number; name?: string; unavailable?: boolean }>()
  const locale = language()
  useEffect(() => {
    let active = true
    void get<{ name: string }>(`/api/v1/tenants/public/${tenantId}/?lang=${locale}`).then(
      (result) => { if (active) setPublication({ attempt: load, name: result.name }) },
      (error: unknown) => {
        if (active) setPublication({ attempt: load, unavailable: error instanceof AuthApiError && error.status === 404 })
      },
    )
    return () => { active = false }
  }, [tenantId, locale, load])
  const refresh = useCallback(() => setLoad((current) => current + 1), [])
  return <main className="tenant-shell">
    <Link to="/businesses">{tr('landing:businesses')}</Link>
    <h1>{tr('catalog:service_menu')}{publication?.name && <> · <bdi>{publication.name}</bdi></>}</h1>
    {publication?.attempt !== load ? <p role="status">{tr('landing:loading')}</p>
      : publication.name ? <>
        <p>{tr('catalog:choose_a_provider_to_see_their_services_prices')}</p>
        <ProviderMenu key={load} tenantId={tenantId} refresh={refresh} />
      </> : publication.unavailable ? <p role="alert">{tr('landing:unavailable')}</p>
        : <button onClick={refresh}>{tr('common:try_again')}</button>}
  </main>
}

type BusinessCard = {
  id: string; name: string; category: string; city: string; description: string
  cover_url: string | null; is_demo: boolean
}

export function CustomerDirectory() {
  useTranslation()
  const path = '/api/v1/tenants/directory/?lang=' + language()
  const { page, error, move } = useCatalogPage<BusinessCard>(path)
  return <main className="tenant-shell">
    <h1>{tr('landing:businesses')}</h1>
    <a href="/">{tr('landing:home')}</a>
    {error && <p role="alert">{feedback(error)} <button onClick={() => void move(path)}>{tr('common:try_again')}</button></p>}
    {!page && !error && <p role="status">{tr('landing:loading')}</p>}
    {page?.results.length === 0 && <p>{tr('landing:empty')}</p>}
    <ul className="tenant-list customer-businesses">
      {page?.results.map((business) => <li key={business.id}>
        {business.cover_url && <img src={business.cover_url} alt="" loading="lazy" width="240" height="160" />}
        <div>
          <h2><bdi>{business.name}</bdi></h2>
          <p><bdi>{business.category}</bdi> · <bdi>{business.city}</bdi>{business.is_demo && <> · {tr('landing:demo')}</>}</p>
          {business.description && <p dir="auto">{business.description}</p>}
          <Link to={`/businesses/${business.id}/services`}>{tr('landing:view_services', { business: isolated(business.name) })}</Link>
        </div>
      </li>)}
    </ul>
    <PageButtons page={page} onMove={(url) => void move(url)} />
  </main>
}
