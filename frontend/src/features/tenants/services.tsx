import { useCallback, useEffect, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { useParams } from 'react-router'
import { AuthApiError, AuthClient } from '../auth/api/client'
import { errorMessage } from '../auth/api/errors'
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
const textLabels = { name: 'Service name', name_fa: 'Persian name', description: 'Description', description_fa: 'Persian description' }
const language = () => document.documentElement.lang === 'fa' ? 'fa' : 'en'

function catalogError(error: unknown) {
  if (error instanceof AuthApiError) {
    const messages: Record<string, string> = {
      stale_revision: 'The saved values changed. Review the latest values before retrying.',
      currency_locked: 'This business already has an offering. Its currency is locked.',
      currency_changed: 'The currency changed. Refresh the currency before submitting the price.',
      service_currency_required: 'The owner needs to set the business currency before saving an offering.',
      template_unavailable: 'This template can no longer be selected.',
      offering_exists: 'You already have an offering for this template. Edit it in My Services.',
      idempotency_conflict: 'This request key was already used for different values.',
      invalid_transition: 'The current workspace or member status does not allow this change.',
    }
    const field = Object.keys(error.fields)[0]
    if (field) return 'Check the value for ' + field.replaceAll('_', ' ') + '.'
    if (messages[error.code]) return messages[error.code]
  }
  return errorMessage(error)
}

function useCatalogPage<T>(path: string | null) {
  const [page, setPage] = useState<Page<T>>()
  const [error, setError] = useState('')
  useEffect(() => {
    if (!path) return
    let current = true
    void get<Page<T>>(path).then((result) => {
      if (current) { setPage(result); setError('') }
    }).catch((failure: unknown) => {
      if (current) setError(catalogError(failure))
    })
    return () => { current = false }
  }, [path])

  async function move(url: string) {
    try {
      setPage(await get<Page<T>>(url))
      setError('')
    } catch (failure) { setError(catalogError(failure)) }
  }

  return { page, error, move, setPage }
}

function PageButtons({ page, onMove }: { page?: Page<unknown>; onMove: (url: string) => void }) {
  return <div className="tenant-actions">
    {page?.previous && <button type="button" onClick={() => onMove(page.previous!)}>Previous page</button>}
    {page?.next && <button type="button" onClick={() => onMove(page.next!)}>Next page</button>}
  </div>
}

function TermsHint({ row }: { row: Offering }) {
  return <p>{row.price_amount} {row.currency} · {row.duration_minutes} min · {row.buffer_before_minutes} min preparation · {row.buffer_after_minutes} min recovery · {row.is_active ? 'Active' : 'Inactive'}</p>
}

function MoneyInput({ currency, initial }: { currency: Currency; initial?: string }) {
  const fraction = currency.minor_units ? '(\\.[0-9]{1,' + currency.minor_units + '})?' : ''
  return <label>Price ({currency.code})<input
    name="price_amount" inputMode={currency.minor_units ? 'decimal' : 'numeric'}
    pattern={'(0|[1-9][0-9]{0,11})' + fraction} required maxLength={16} defaultValue={initial}
  /></label>
}

function MinutesInput({ name, label, max, min = 0, initial }: {
  name: string; label: string; max: number; min?: number; initial?: number
}) {
  return <label>{label}<input name={name} type="number" min={min} max={max} step={1} required defaultValue={initial} /></label>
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
  return <fieldset className="tenant-panel">
    <legend>{template ? 'Personal display text' : 'Service details'}</legend>
    {textKeys.map((name) => <div key={name}>
      <label>{textLabels[name]}
        {name.startsWith('description')
          ? <textarea name={name} maxLength={1000} defaultValue={current?.[name] ?? ''} placeholder={inherited?.[name] ?? undefined} />
          : <input name={name} maxLength={120} required={name === 'name' && !template} defaultValue={current?.[name] ?? ''} placeholder={inherited?.[name] ?? undefined} />}
      </label>
      {template && name !== 'name' && <label>
        <input type="checkbox" name={'clear_' + name} defaultChecked={current?.[name] === ''} />
        {name === 'name_fa' ? 'Use English for the Persian display name' : 'Hide this description'}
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
    {error && <p role="alert">{error}</p>}
    <TextInputs template={Boolean(template)} />
    <MoneyInput currency={currency} />
    <MinutesInput name="duration_minutes" label="Duration (minutes)" min={1} max={720}
      initial={template?.suggested_duration_minutes ?? undefined} />
    <MinutesInput name="buffer_before_minutes" label="Preparation (minutes)" max={180} initial={0} />
    <MinutesInput name="buffer_after_minutes" label="Recovery (minutes)" max={180} initial={0} />
    <label><input type="checkbox" name="is_active" /> Activate this offering</label>
    <button disabled={busy}>Save new offering</button>
  </form>
}

function TemplatePicker({ prefix, select }: { prefix: string; select: (template: Template) => void }) {
  const [search, setSearch] = useState('')
  const [scope, setScope] = useState('recommended')
  const [submittedSearch, setSubmittedSearch] = useState('')
  const params = new URLSearchParams({ search: submittedSearch, scope, lang: language() })
  return <section>
    <h3>Choose a template</h3>
    <form onSubmit={(event) => { event.preventDefault(); setSubmittedSearch(search) }}>
      <label>Search templates<input value={search} maxLength={100} onChange={(event) => setSearch(event.target.value)} /></label>
      <label>Template scope<select value={scope} onChange={(event) => setScope(event.target.value)}>
        <option value="recommended">Recommended</option><option value="all">All active templates</option>
      </select></label>
      <button>Search</button>
    </form>
    <TemplateResults key={String(params)} path={prefix + 'me/templates/?' + params} select={select} />
  </section>
}

function TemplateResults({ path, select }: { path: string; select: (template: Template) => void }) {
  const { page, error, move } = useCatalogPage<Template>(path)
  if (error) return <p role="alert">{error}</p>
  if (!page) return <p role="status">Loading templates…</p>
  return <>
    {page.results.length === 0 && <p>No templates match. Try all active templates or create a custom service.</p>}
    <ul className="tenant-list">{page.results.map((item) => <li key={item.slug}>
      <button type="button" disabled={Boolean(item.existing_offering_id)} onClick={() => select(item)}>{item.display_name}</button>
      {item.existing_offering_id && <span>Already configured</span>}
    </li>)}</ul>
    <PageButtons page={page} onMove={(url) => void move(url)} />
  </>
}

function EditOffering({ initial, prefix, currency, ownerOverride, reload, onSaved }: {
  initial: Offering; prefix: string; currency: Currency; ownerOverride: boolean
  reload: () => Promise<Offering>; onSaved: (row: Offering) => void
}) {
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
      setNotice('Changes saved.')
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
      setNotice('Latest values loaded. Your unsaved inputs are still in the form.')
    } catch (failure) { setError(catalogError(failure)) }
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const data = formValues(event.currentTarget)
    const previous = values(baseline)
    for (const [field, value] of Object.entries(data)) {
      if (value === previous[field]) delete data[field]
    }
    if (!Object.keys(data).length) { setNotice('No changes to save.'); return }
    void save(data)
  }

  return <>
    <TermsHint row={current} />
    {error && <p role="alert">{error}</p>}
    {notice && <p role="status">{notice}</p>}
    {stale && <button type="button" disabled={busy} onClick={() => void loadCurrent()}>Load latest values</button>}
    <form ref={formRef} onSubmit={submit}>
      {personal && <TextInputs template={template} current={template ? initial.overrides : initial.base_text} inherited={initial.base_text} />}
      <MoneyInput currency={currency} initial={initial.price_amount} />
      <MinutesInput name="duration_minutes" label="Duration (minutes)" min={1} max={720} initial={initial.duration_minutes} />
      {personal && <>
        <MinutesInput name="buffer_before_minutes" label="Preparation (minutes)" max={180} initial={initial.buffer_before_minutes} />
        <MinutesInput name="buffer_after_minutes" label="Recovery (minutes)" max={180} initial={initial.buffer_after_minutes} />
      </>}
      <div className="tenant-actions">
        <button disabled={busy || stale}>{personal ? 'Save offering' : 'Save price and duration'}</button>
        {personal && <button type="button" disabled={busy || stale}
          onClick={() => void save({ is_active: !current.is_active }, true)}>{current.is_active ? 'Deactivate offering' : 'Activate offering'}</button>}
      </div>
    </form>
  </>
}

export function MyServices({ tenantId, providerEnabled }: { tenantId: string; providerEnabled: boolean }) {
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
    setCreating(undefined); setNotice('Offering saved.'); setEditing(row)
    void move(prefix + 'me/offerings/')
  }

  return <section>
    <h2>My Services</h2>
    <p>Service setup is optional. {providerEnabled ? 'Your provider eligibility is enabled.' : 'Your provider eligibility is disabled. You can still configure offerings.'} Appointment scheduling is unavailable.</p>
    {notice && <p role="status">{notice}</p>}
    {error && <p role="alert">{error}</p>}
    {currencyError && <p role="alert">{currencyError}</p>}
    {!configuration && !currencyError && <p role="status">Loading currency…</p>}
    {configuration && !currency && <p>The owner must set the operational currency before an offering can be saved.</p>}
    <button type="button" onClick={() => void loadCurrency()}>Refresh currency</button>
    {currency && <button type="button" onClick={() => { setCreating('custom'); setEditing(undefined) }}>Add custom service</button>}
    {creating && currency && <section>
      <h3>{creating === 'custom' ? 'New custom service' : creating.display_name}</h3>
      <CreateForm key={(creating === 'custom' ? creating : creating.slug) + currency.code} prefix={prefix} currency={currency} template={creating === 'custom' ? undefined : creating} onCreated={created} />
    </section>}
    <TemplatePicker prefix={prefix} select={(template) => { setCreating(template); setEditing(undefined) }} />
    <h3>Your offerings</h3>
    {!page && !error && <p role="status">Loading offerings…</p>}
    {page?.results.length === 0 && <p>You have no configured offerings.</p>}
    <ul className="tenant-list">{page?.results.map((row) => <li key={row.id}>
      <strong>{row.name}</strong><TermsHint row={row} />
      <button type="button" onClick={() => { setEditing(row); setCreating(undefined) }}>Edit {row.name}</button>
    </li>)}</ul>
    <PageButtons page={page} onMove={(url) => void move(url)} />
    {editing && currency && <section><h3>Edit {editing.name}</h3>
      <EditOffering key={editing.id} initial={editing} prefix={prefix} currency={currency} ownerOverride={false}
        reload={() => get<Offering>(prefix + 'me/offerings/' + editing.id + '/')}
        onSaved={(row) => setPage((old) => old && { ...old, results: old.results.map((item) => item.id === row.id ? row : item) })} />
    </section>}
  </section>
}

function CurrencyForm({ prefix, onChanged }: { prefix: string; onChanged: () => void }) {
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
      setNotice('Operational currency saved.')
      onChanged()
    } catch (failure) {
      setError(catalogError(failure))
      if (failure instanceof AuthApiError && failure.code === 'stale_revision') {
        try { setData(await get<Configuration>(path)) } catch (reloadError) { setError(catalogError(reloadError)) }
      }
    }
  }
  return <section>
    <h3>Operational currency</h3>
    {error && <p role="alert">{error}</p>}
    {notice && <p role="status">{notice}</p>}
    {!data && !error && <p role="status">Loading currency…</p>}
    {data?.locked && <p>{data.currency?.code} is locked because this business has offerings.</p>}
    {data && !data.locked && <form onSubmit={(event) => void save(event)}>
      <p>The currency locks after the first offering is saved.</p>
      <label>Currency<select name="code" required defaultValue={data.currency?.code ?? ''}>
        <option value="">Choose a currency</option>
        {data.supported_currencies.map((item) => <option key={item.code} value={item.code}>{item.code}</option>)}
      </select></label>
      <button disabled={busy}>Set currency</button>
    </form>}
  </section>
}

export function ProviderServices({ tenantId, memberId, canOverride, canSetCurrency, onCurrencyChanged }: {
  tenantId: string; memberId: string; canOverride: boolean
  canSetCurrency: boolean; onCurrencyChanged: () => void
}) {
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
    return row.provider_display_name?.trim() || 'Provider ' + row.provider_id.slice(0, 8)
  }
  return <section>
    <h2>Provider Services</h2>
    {canSetCurrency && <CurrencyForm prefix={prefix} onChanged={onCurrencyChanged} />}
    {currencyError && <p role="alert">{currencyError}</p>}
    {error && <p role="alert">{error}</p>}
    {!page && !error && <p role="status">Loading provider offerings…</p>}
    {page?.results.length === 0 && <p>No provider offerings are configured.</p>}
    <ul className="tenant-list">{page?.results.map((row) => <li key={row.id}>
      <strong>{row.name} · {providerName(row)}</strong><TermsHint row={row} />
      {canOverride && row.provider_id !== memberId && row.provider_membership_status === 'ACTIVE' &&
        <button type="button" onClick={() => setEditing(row)}>Edit price or duration for {row.name}</button>}
    </li>)}</ul>
    <PageButtons page={page} onMove={(url) => void move(url)} />
    {editing && configuration?.currency && <section><h3>Edit price or duration for {editing.name} · {providerName(editing)}</h3>
      <EditOffering key={editing.id} initial={editing} prefix={prefix} currency={configuration.currency} ownerOverride
        reload={() => reload(editing)}
        onSaved={(row) => setPage((old) => old && { ...old, results: old.results.map((item) => item.id === row.id ? row : item) })} />
    </section>}
  </section>
}

function PublicServiceList({ path, stale }: { path: string; stale: () => void }) {
  const { page, error, move } = useCatalogPage<PublicOffering>(path)
  if (error) return <p role="alert">{error} <button type="button" onClick={stale}>Refresh providers</button></p>
  if (!page) return <p role="status">Loading services…</p>
  return <>
    {page.results.length === 0 && <p>This provider currently has no public offerings.</p>}
    <ul className="tenant-list">{page.results.map((row) => <li key={row.id}>
      <strong>{row.name}</strong>
      {row.description && <p>{row.description}</p>}
      <span>{row.price_amount} {row.currency} · {row.duration_minutes} min</span>
    </li>)}</ul>
    <PageButtons page={page} onMove={(url) => void move(url)} />
  </>
}

function ProviderMenu({ tenantId, refresh }: { tenantId: string; refresh: () => void }) {
  const prefix = '/api/v1/tenants/public/' + tenantId + '/providers/'
  const lang = language()
  const { page, error, move } = useCatalogPage<Provider>(prefix + '?lang=' + lang)
  const [selected, setSelected] = useState<Provider>()
  return <>
    {error && <p role="alert">{error}</p>}
    {!page && !error && <p role="status">Loading providers…</p>}
    {page?.results.length === 0 && <p>This business has no public service providers.</p>}
    <ul className="tenant-list">{page?.results.map((provider) => <li key={provider.id}>
      <button type="button" aria-pressed={selected?.id === provider.id} onClick={() => setSelected(provider)}>{provider.display_name}</button>
      {provider.biography && <p>{provider.biography}</p>}
      {provider.professions.length > 0 && <span>{provider.professions.map((item) => item.display_name).join(', ')}</span>}
    </li>)}</ul>
    <PageButtons page={page} onMove={(url) => void move(url)} />
    {selected && <section><h2>Services from {selected.display_name}</h2>
      <PublicServiceList key={selected.id} path={prefix + selected.id + '/services/?lang=' + lang} stale={refresh} />
    </section>}
  </>
}

export function PublicServiceMenu() {
  const { tenantId } = useParams()
  const [load, setLoad] = useState(0)
  if (!tenantId) return null
  return <main className="tenant-shell"><h1>Service menu</h1>
    <p>Choose a provider to see their services, prices, and durations.</p>
    <ProviderMenu key={tenantId + String(load)} tenantId={tenantId} refresh={() => setLoad((current) => current + 1)} />
  </main>
}
