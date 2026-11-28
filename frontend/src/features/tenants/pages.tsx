import { useCallback, useEffect, useRef, useState } from 'react'
import type { FormEvent, ReactNode } from 'react'
import { Link, useNavigate, useParams } from 'react-router'
import { AuthApiError, AuthClient } from '../auth/api/client'
import { errorMessage } from '../auth/api/errors'
import { useSession } from '../auth/hooks/session-context'
import { MyServices, ProviderServices } from './services'
import './workspace.css'

const prefix = '/api/v1/tenants/'
type Role = 'OWNER' | 'MANAGER' | 'EMPLOYEE'
type Mode = 'SOLO' | 'TEAM'
type Page<T> = { results: T[]; next: string | null }
type Summary = { id: string; name: string; status: string; mode: Mode | null; role: Role; membership_id: string }
type Location = { country_code: string; country_name: string; region_id: number | null; administrative_area: string; city_id: string; city_name: string; address: string; address_detail: string; postal_code: string; latitude: string | null; longitude: string | null; operational_timezone: string | null }
type Workspace = Summary & {
  revision: number; description: string; category_slug: string | null; contact_phone: string
  public_email: string; website: string; social_links: string[]; location: Location | null
  moderation_note: string; capabilities: string[]; registration_completed_at: string | null
}
type Progress = { missing_fields: string[]; can_complete: boolean; can_submit: boolean; location_needs_confirmation: boolean }
type Reference = { slug: string; display_name: string }
type Country = { code: string; display_name: string }
type Region = { id: number; display_name: string }
type City = { id: string; display_name: string; region: Region | null }
type Cities = { results: City[]; next: string | null }
type BusinessImage = { id: string; position: number; is_cover: boolean; content_url: string }
type Member = { id: string; role: Role; status: string; display_name: string; biography: string; profession_slugs: string[]; is_provider_enabled: boolean }
type Invitation = { id: string; role: Role; status: string; delivery_status: string; masked_destination: string }
type PersonalInvitation = { id: string; role: Role; tenant_name: string; tenant_id: string; can_accept: boolean; expires_at: string }
type Mutation = (path: string, options: NonNullable<Parameters<AuthClient['tenantRequest']>[1]>, publicChange?: boolean) => Promise<void>

function tenantError(error: unknown): string {
  if (error instanceof AuthApiError) {
    const messages: Record<string, string> = {
      stale_revision: 'This workspace changed. Reload it before trying again.',
      registration_incomplete: 'Complete the required business details first.',
      invalid_location: 'Select the correct country, administrative area, and city.',
      verified_phone_required: 'Verify your phone in Account Security to view or respond to invitations.',
      provider_disable_required: 'The owner must disable provider eligibility before this member can leave or be removed.',
      provider_has_active_bookings: document.documentElement.lang === 'fa'
        ? 'امکان غیرفعال‌سازی این ارائه‌دهنده وجود ندارد. لطفاً ابتدا رزروهای فعال او را لغو کنید یا منتظر بمانید تا رزروهای او تکمیل شوند.'
        : 'Cannot disable this service provider while unresolved bookings exist. Cancel the outstanding bookings or wait until they are completed.',
      image_limit_reached: 'This business already has six images.',
      invitation_conflict: 'Revoke the pending invitation before inviting this phone to a different role.',
      delivery_outcome_unknown: 'SMS delivery could not be confirmed. Check the delivery outcome before resending.',
      invalid_image: 'Choose a valid JPEG, PNG, or WebP image that meets the upload limits.',
    }
    const field = Object.keys(error.fields)[0]
    if (field) return 'Check the value for ' + field.replaceAll('_', ' ') + '.'
    if (messages[error.code]) return messages[error.code]
  }
  return errorMessage(error)
}

function useTenantClient() {
  const { mutate, busy } = useSession()
  const [get] = useState(() => {
    const client = new AuthClient()
    return <T,>(path: string) => client.tenantRequest<T>(path)
  })
  return { get, mutate, busy }
}

function Shell({ title, children }: { title: string; children: ReactNode }) {
  return <main className="tenant-shell">
    <header><nav aria-label="Account"><Link to="/app">Account</Link><Link to="/app/businesses">Businesses</Link><Link to="/app/invitations">Invitations</Link></nav><h1>{title}</h1></header>
    {children}
  </main>
}

function usePage<T>(path: string) {
  const { get } = useTenantClient()
  const [page, setPage] = useState<Page<T>>()
  const [error, setError] = useState('')
  const load = useCallback(async (next = path, append = false) => {
    try {
      const result = await get<Page<T>>(next)
      setError('')
      setPage((previous) => append && previous ? { ...result, results: [...previous.results, ...result.results] } : result)
    } catch (failure) {
      setError(tenantError(failure))
    }
  }, [get, path])
  return { page, error, load, setError }
}

export function BusinessList() {
  const { mutate, busy } = useTenantClient()
  const { page, error, load, setError } = usePage<Summary>(prefix + 'me/workspaces/')
  const navigate = useNavigate()
  const draftKey = useRef<string>(undefined)
  useEffect(() => { void load() }, [load])

  async function create() {
    draftKey.current ??= crypto.randomUUID()
    try {
      const created = await mutate((client) => client.tenantRequest<Workspace>(prefix + 'drafts/', { method: 'POST', body: {}, idempotencyKey: draftKey.current }))
      draftKey.current = undefined
      navigate('/app/businesses/' + created.id)
    } catch (failure) { setError(tenantError(failure)) }
  }

  return <Shell title="Your businesses">
    {error && <p role="alert">{error}</p>}
    <button disabled={busy} onClick={() => void create()}>Register a business</button>
    {page && <ul className="tenant-list">{page.results.map((business) => <li key={business.id}>
      <Link to={'/app/businesses/' + business.id}>{business.name || 'Untitled draft'}</Link> <span>{statusLabel(business.status)} · {statusLabel(business.role)}</span>
    </li>)}</ul>}
    {page?.next && <button onClick={() => void load(page.next!, true)}>More businesses</button>}
  </Shell>
}

const statusLabel = (status: string) => {
  const words = status.toLowerCase().replaceAll('_', ' ')
  return words.charAt(0).toUpperCase() + words.slice(1)
}

function invitationDeliveryLabel(status: string) {
  switch (status) {
    case 'AWAITING_APPROVAL': return 'Waiting for business approval'
    case 'AWAITING_CONFIGURATION': return 'Waiting for SMS delivery prerequisites'
    case 'PROVIDER_ACCEPTED': return 'SMS accepted by provider'
    case 'UNKNOWN_DELIVERY': return 'SMS delivery outcome unknown'
    default: return 'SMS ' + statusLabel(status).toLowerCase()
  }
}

export function InvitationInbox() {
  const { mutate, busy } = useTenantClient()
  const { page, error, load, setError } = usePage<PersonalInvitation>(prefix + 'me/invitations/')
  const [result, setResult] = useState('')
  useEffect(() => { void load() }, [load])
  async function respond(invite: PersonalInvitation, action: 'accept' | 'decline') {
    try {
      await mutate((client) => client.tenantRequest(prefix + 'me/invitations/' + invite.id + '/' + action + '/', { method: 'POST', body: {} }))
      setResult(action === 'accept' ? 'Invitation accepted. The business is in your workspaces.' : 'Invitation declined.')
      await load()
    } catch (failure) {
      if (failure instanceof AuthApiError && failure.code === 'not_found') {
        await load()
        setError('This invitation is no longer available.')
      } else {
        setError(tenantError(failure))
      }
    }
  }
  const visible = page?.results.filter((invite) => invite.can_accept)
  return <Shell title="Business invitations">
    {error && <p role="alert">{error}</p>}{result && <p role="status">{result}</p>}
    {visible?.length === 0 && <p>You have no pending business invitations.</p>}
    <ul className="tenant-list">{visible?.map((invite) => <li key={invite.id}>
      <strong>{invite.tenant_name}</strong> · {statusLabel(invite.role)}
      <span>Expires {new Date(invite.expires_at).toLocaleDateString()}</span>
      <div className="tenant-actions">
        <button disabled={busy} onClick={() => void respond(invite, 'accept')}>Accept</button>
        <button disabled={busy} onClick={() => void respond(invite, 'decline')}>Decline</button>
      </div>
    </li>)}</ul>
    {page?.next && <button onClick={() => void load(page.next!, true)}>More invitations</button>}
  </Shell>
}

function fields(event: FormEvent<HTMLFormElement>) {
  event.preventDefault()
  return new FormData(event.currentTarget)
}

function ProfileForm({ workspace, categories, save }: { workspace: Workspace; categories: Reference[]; save: Mutation }) {
  const identity = workspace.capabilities.includes('edit_identity')
  return <section><h2>Business details</h2>
    <form onSubmit={(event) => {
      const form = fields(event)
      const body = {
        ...(identity ? { name: form.get('name'), category_slug: form.get('category') } : {}),
        description: form.get('description'), contact_phone: form.get('phone'), public_email: form.get('email'),
        website: form.get('website'), social_links: String(form.get('social')).split('\n').map((link) => link.trim()).filter(Boolean),
      }
      void save('profile/', { method: 'PATCH', body, revision: workspace.revision }, true)
    }}>
      {identity && <>
        <label>Business name<input name="name" defaultValue={workspace.name} required maxLength={160} /></label>
        <label>Business category<select name="category" required defaultValue={workspace.category_slug ?? ''}>
          <option value="">Select a category</option>
          {workspace.category_slug && !categories.some((category) => category.slug === workspace.category_slug) &&
            <option value={workspace.category_slug}>{workspace.category_slug}</option>}
          {categories.map((category) => <option key={category.slug} value={category.slug}>{category.display_name}</option>)}
        </select></label>
      </>}
      <label>Business description<textarea name="description" defaultValue={workspace.description} required maxLength={4000} /></label>
      <label>Public business phone<input name="phone" type="tel" defaultValue={workspace.contact_phone} placeholder="+1 202 555 0100" required /></label>
      <label>Public email (optional)<input name="email" type="email" defaultValue={workspace.public_email} /></label>
      <label>Website (optional)<input name="website" type="url" defaultValue={workspace.website} /></label>
      <label>Social links (optional, one per line)<textarea name="social" defaultValue={workspace.social_links.join('\n')} /></label>
      <button type="submit">Save business details</button>
    </form>
    {identity && <form onSubmit={(event) => {
      const form = fields(event)
      void save('mode/', { method: 'PUT', body: { mode: form.get('mode') }, revision: workspace.revision })
    }}>
      <label>Operating mode<select name="mode" required defaultValue={workspace.mode ?? ''}>
        <option value="">Select a mode</option><option value="SOLO">Solo</option><option value="TEAM">Team</option>
      </select></label>
      <p>Team businesses can start with just the owner. Managers and employees are optional.</p>
      <button type="submit">Save operating mode</button>
    </form>}
  </section>
}

function AddressForm({ workspace, save }: { workspace: Workspace; save: Mutation }) {
  const { get } = useTenantClient()
  const loc = workspace.location
  const [countries, setCountries] = useState<Country[]>([])
  const [regions, setRegions] = useState<Region[]>([])
  const [cities, setCities] = useState<City[]>([])
  const [nextCity, setNextCity] = useState<string | null>(null)
  const [country, setCountry] = useState(loc?.country_code ?? '')
  const [region, setRegion] = useState(loc ? String(loc.region_id ?? 'equivalent') : '')
  const [city, setCity] = useState(loc?.city_id ?? '')
  const [search, setSearch] = useState('')
  const [cityError, setCityError] = useState('')
  useEffect(() => { void get<Country[]>('/api/v1/locations/countries/').then(setCountries).catch((error) => setCityError(tenantError(error))) }, [get])
  useEffect(() => {
    if (!country) return
    let current = true
    void get<Region[]>('/api/v1/locations/regions/?country=' + country).then((result) => { if (current) setRegions(result) }).catch((error) => { if (current) setCityError(tenantError(error)) })
    return () => { current = false }
  }, [country, get])

  const loadCities = useCallback(async (path: string, append: boolean, current: () => boolean = () => true) => {
    try {
      const result = await get<Cities>(path)
      if (!current()) return
      setCityError('')
      setNextCity(result.next)
      const eligible = region === 'equivalent' ? result.results.filter((value) => value.region === null) : result.results
      setCities((previous) => append ? [...previous, ...eligible] : eligible)
    } catch (error) { if (current()) setCityError(tenantError(error)) }
  }, [get, region])

  useEffect(() => {
    if (!country || !region) return
    let current = true
    const params = new URLSearchParams({ country, search })
    if (region !== 'equivalent') params.set('region_id', region)
    const debounce = window.setTimeout(() => { void loadCities('/api/v1/locations/cities/?' + params, false, () => current) }, 180)
    return () => { current = false; window.clearTimeout(debounce) }
  }, [country, region, search, loadCities])

  return <section><h2>Business address</h2>
    {cityError && <p role="alert">{cityError}</p>}
    <form onSubmit={(event) => {
      const data = fields(event)
      void save('location/', { method: 'PUT', revision: workspace.revision, body: {
        country_code: country, region_id: region === 'equivalent' ? null : Number(region),
        administrative_area_text: data.get('area') ?? '', city_id: city, address: data.get('address'),
        address_detail: data.get('address_detail'), postal_code: data.get('postal_code'),
      } }, true)
    }}>
      <label>Country<select required value={country} onChange={(event) => {
        setCountry(event.target.value); setRegion(''); setCity(''); setRegions([]); setCities([]); setNextCity(null)
      }}>
        <option value="">Select a country</option>
        {country && loc?.country_code === country && !countries.some((value) => value.code === country) && <option value={country}>{loc.country_name}</option>}
        {countries.map((value) => <option key={value.code} value={value.code}>{value.display_name}</option>)}
      </select></label>
      <label>Province, state, or administrative region<select required disabled={!country} value={region} onChange={(event) => { setRegion(event.target.value); setCity(''); setCities([]); setNextCity(null) }}>
        <option value="">Select an administrative region</option>
        {loc?.region_id && String(loc.region_id) === region && !regions.some((value) => String(value.id) === region) && <option value={region}>{loc.administrative_area}</option>}
        {regions.map((value) => <option key={value.id} value={value.id}>{value.display_name}</option>)}
        <option value="equivalent">My city has no catalog region</option>
      </select></label>
      {region === 'equivalent' && <label>Administrative area or district<input name="area" required maxLength={160} defaultValue={loc?.region_id === null ? loc.administrative_area : ''} /></label>}
      <label>Find a city<input value={search} maxLength={100} onChange={(event) => setSearch(event.target.value)} disabled={!region} /></label>
      <label>City<select disabled={!region} required value={city} onChange={(event) => setCity(event.target.value)}>
        <option value="">Select a city</option>
        {city && loc?.city_id === city && !cities.some((value) => value.id === city) && <option value={city}>{loc.city_name}</option>}
        {cities.map((value) => <option key={value.id} value={value.id}>{value.display_name}</option>)}
      </select></label>
      {nextCity && <button type="button" onClick={() => void loadCities(nextCity, true)}>Load more cities</button>}
      <label>Detailed street address<input name="address" required defaultValue={loc?.address} maxLength={500} /></label>
      <label>Additional address details (optional)<input name="address_detail" defaultValue={loc?.address_detail} maxLength={250} /></label>
      <label>Postal code (optional)<input name="postal_code" defaultValue={loc?.postal_code} maxLength={32} /></label>
      <button type="submit">Save address</button>
    </form>
    <p>Exact coordinates are optional.</p>
  </section>
}

function Gallery({ workspace, images, save }: { workspace: Workspace; images: BusinessImage[]; save: Mutation }) {
  const uploadKey = useRef<string>(undefined)
  const upload = (event: FormEvent<HTMLFormElement>, id?: string) => {
    const body = fields(event)
    uploadKey.current ??= crypto.randomUUID()
    void save(id ? 'images/' + id + '/' : 'images/', {
      method: id ? 'PUT' : 'POST', body, revision: workspace.revision, idempotencyKey: uploadKey.current,
    }, true)
  }
  const slot = (image: BusinessImage, index: number, move: number) => {
    const next = [...images]
    next.splice(index, 1)
    next.splice(index + move, 0, image)
    void save('images/order/', { method: 'PUT', body: { image_ids: next.map((item) => item.id) }, revision: workspace.revision }, true)
  }
  return <section><h2>Business images (optional)</h2>
    {!images.length && <p className="tenant-placeholder">No business image has been added.</p>}
    <ul className="tenant-gallery">{images.map((image, index) => <li key={image.id}>
      <img src={image.content_url} alt={image.is_cover ? 'Business cover' : 'Business gallery image'} />
      <div className="tenant-actions">
        <button type="button" onClick={() => void save('images/cover/', { method: 'PUT', body: { image_id: image.is_cover ? null : image.id }, revision: workspace.revision }, true)}>{image.is_cover ? 'Clear cover' : 'Make cover'}</button>
        <button type="button" disabled={!index} onClick={() => slot(image, index, -1)}>Earlier</button>
        <button type="button" disabled={index + 1 === images.length} onClick={() => slot(image, index, 1)}>Later</button>
        <button type="button" onClick={() => void save('images/' + image.id + '/', { method: 'DELETE', revision: workspace.revision }, true)}>Remove image</button>
      </div>
      <form onSubmit={(event) => upload(event, image.id)}><label>Replace image<input type="file" name="image" accept="image/jpeg,image/png,image/webp" required onChange={() => { uploadKey.current = undefined }} /></label><button type="submit">Replace</button></form>
    </li>)}</ul>
    {images.length < 6 && <form onSubmit={(event) => upload(event)}>
      <label>Upload image<input type="file" name="image" accept="image/jpeg,image/png,image/webp" required onChange={() => { uploadKey.current = undefined }} /></label>
      <button type="submit">Add image</button>
      <p>JPEG, PNG, or WebP. Up to five MiB per image.</p>
    </form>}
  </section>
}

function Team({ workspace, members, invitations, professions, save, moreMembers, moreInvites }: {
  workspace: Workspace; members: Member[]; invitations: Invitation[]; professions: Reference[]; save: Mutation; moreMembers?: () => void; moreInvites?: () => void
}) {
  const owner = workspace.role === 'OWNER'
  const operator = owner || workspace.role === 'MANAGER'
  const inviteKey = useRef<string>(undefined)
  return <section><h2>Team and professional profiles</h2>
    {operator && workspace.mode === 'TEAM' && workspace.capabilities.includes('invite_employees') && <form onSubmit={(event) => {
      const data = fields(event)
      const items = (['MANAGER', 'EMPLOYEE'] as const).flatMap((role) =>
        String(data.get(role) ?? '').split(/[\n,]/).map((phone) => phone.trim()).filter(Boolean).map((phone) => ({ phone, role })))
      if (!items.length) return
      inviteKey.current ??= crypto.randomUUID()
      void save('invitations/', { method: 'POST', body: { items }, idempotencyKey: inviteKey.current })
    }}>
      <h3>Invite team members (optional)</h3>
      {owner && <label>Manager phone numbers<textarea name="MANAGER" placeholder="One international phone number per line" onChange={() => { inviteKey.current = undefined }} /></label>}
      <label>Employee phone numbers<textarea name="EMPLOYEE" placeholder="One international phone number per line" onChange={() => { inviteKey.current = undefined }} /></label>
      <p>Save up to 20 invitations per request. Recipients can see and respond to them after business approval.</p>
      <button type="submit">Save invitations</button>
    </form>}
    {invitations.length > 0 && <ul className="tenant-list">{invitations.map((invite) => <li key={invite.id}>
      {invite.masked_destination} · {statusLabel(invite.role)} · {statusLabel(invite.status)} · {invitationDeliveryLabel(invite.delivery_status)}
      {invite.status === 'PENDING' && <div className="tenant-actions">
        {workspace.status === 'APPROVED' && <button type="button" onClick={() => void save('invitations/' + invite.id + '/resend/', { method: 'POST', body: {}, idempotencyKey: crypto.randomUUID() })}>Request another SMS</button>}
        <button type="button" onClick={() => void save('invitations/' + invite.id + '/revoke/', { method: 'POST', body: {} })}>Revoke</button>
      </div>}
    </li>)}</ul>}
    {moreInvites && <button type="button" onClick={moreInvites}>More invitations</button>}
    <ul className="tenant-list">{members.map((member) => {
      const path = 'members/' + member.id + '/'
      const me = member.id === workspace.membership_id
      return <li key={member.id}>
        <h3>{member.display_name || (me ? 'Your profile' : 'Team member')} · {statusLabel(member.role)}</h3>
        <p>{statusLabel(member.status)}</p>
        {workspace.capabilities.includes('professional_profile') && (operator || me) && <form onSubmit={(event) => {
          const form = fields(event)
          void save(path + 'professional-profile/', { method: 'PATCH', body: { display_name: form.get('display_name'), biography: form.get('biography') } })
        }}>
          <label>Professional display name<input name="display_name" defaultValue={member.display_name} maxLength={120} /></label>
          <label>Professional biography<textarea name="biography" defaultValue={member.biography} maxLength={1000} /></label>
          <button type="submit">Save professional profile</button>
        </form>}
        {owner && workspace.capabilities.includes('manage_professions') && <form onSubmit={(event) => {
          const form = fields(event)
          void save(path + 'professions/', { method: 'PUT', body: { profession_slugs: form.getAll('profession') } })
        }}>
          <label>Professions<select name="profession" multiple defaultValue={member.profession_slugs}>
            {member.profession_slugs.filter((slug) => !professions.some((option) => option.slug === slug)).map((slug) => <option value={slug} key={slug}>{slug} (inactive)</option>)}
            {professions.map((option) => <option value={option.slug} key={option.slug}>{option.display_name}</option>)}
          </select></label>
          <button type="submit">Save professions</button>
        </form>}
        {workspace.capabilities.includes('manage_provider') && member.status === 'ACTIVE' && workspace.registration_completed_at && <label>
          <input type="checkbox" checked={member.is_provider_enabled} onChange={(event) => void save(path + 'provider-eligibility/', { method: 'PUT', body: { enabled: event.target.checked } })} /> Provider eligibility
        </label>}
        {owner && workspace.capabilities.includes('manage_roles') && member.role !== 'OWNER' && member.status === 'ACTIVE' && <button type="button" onClick={() => void save(path + 'role/', { method: 'PUT', body: { role: member.role === 'MANAGER' ? 'EMPLOYEE' : 'MANAGER' } })}>
          Change to {member.role === 'MANAGER' ? 'employee' : 'manager'}
        </button>}
        {workspace.capabilities.includes('list_team') && operator && !me && member.role !== 'OWNER' && member.status === 'ACTIVE' &&
          <button type="button" onClick={() => void save(path + 'deactivate/', { method: 'POST', body: {} })}>Deactivate membership</button>}
      </li>
    })}</ul>
    {moreMembers && <button type="button" onClick={moreMembers}>More team members</button>}
  </section>
}

export function BusinessWorkspace() {
  const { workspaceId } = useParams()
  return workspaceId ? <WorkspacePage key={workspaceId} id={workspaceId} /> : null
}

function WorkspacePage({ id }: { id: string }) {
  const { get, mutate, busy } = useTenantClient()
  const [workspace, setWorkspace] = useState<Workspace>()
  const [progress, setProgress] = useState<Progress>()
  const [categories, setCategories] = useState<Reference[]>([])
  const [professions, setProfessions] = useState<Reference[]>([])
  const [gallery, setGallery] = useState<BusinessImage[]>([])
  const [members, setMembers] = useState<Page<Member>>()
  const [ownMember, setOwnMember] = useState<Member>()
  const [invites, setInvites] = useState<Page<Invitation>>()
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [tab, setTab] = useState<'details' | 'team' | 'gallery' | 'my-services' | 'provider-services'>('details')
  const path = prefix + id + '/'

  const load = useCallback(async () => {
    const current = await get<Workspace>(path)
    setWorkspace(current)
    if (current.capabilities?.includes('edit_profile')) {
      const updates = await Promise.all([
        get<Progress>(path + 'onboarding/'),
        get<Reference[]>('/api/v1/catalog/business-categories/'),
        get<BusinessImage[]>(path + 'images/'),
      ])
      setProgress(updates[0]); setCategories(updates[1]); setGallery(updates[2])
    }
    const self = await get<Member>(path + 'members/' + current.membership_id + '/')
    setOwnMember(self)
    if (current.capabilities?.includes('list_team')) {
      setMembers(await get<Page<Member>>(path + 'members/'))
      if (current.mode === 'TEAM') setInvites(await get<Page<Invitation>>(path + 'invitations/'))
      else setInvites(undefined)
    } else {
      setMembers(undefined)
      setInvites(undefined)
    }
    if (current.capabilities?.includes('manage_professions')) setProfessions(await get<Reference[]>('/api/v1/catalog/professions/'))
  }, [get, path])
  useEffect(() => { void load().catch((failure) => setError(tenantError(failure))) }, [load])

  const save: Mutation = async (target, options, publicChange) => {
    if (busy) return
    if (publicChange && workspace?.status === 'APPROVED' && !window.confirm('Saving public changes temporarily hides this business. Submit it for review again to republish it. Save changes?')) return
    setError(''); setNotice('')
    try {
      await mutate((client) => client.tenantRequest(path + target, options))
      await load()
      setNotice('Changes saved.')
    } catch (failure) { setError(tenantError(failure)) }
  }

  async function more<T>(page: Page<T> | undefined, set: (result: Page<T>) => void) {
    if (!page?.next) return
    try {
      const response = await get<Page<T>>(page.next)
      set({ ...response, results: [...page.results, ...response.results] })
    } catch (failure) { setError(tenantError(failure)) }
  }

  const canEdit = workspace?.capabilities?.includes('edit_profile')
  const owns = workspace?.role === 'OWNER'
  return <Shell title={workspace?.name || 'Business workspace'}>
    {error && <p role="alert">{error} <button onClick={() => void load().catch((failure) => setError(tenantError(failure)))}>Reload workspace</button></p>}
    {notice && <p role="status">{notice}</p>}
    {workspace && <>
      <p>{statusLabel(workspace.status)} · {statusLabel(workspace.role)}</p>
      {workspace.moderation_note && <p>{workspace.moderation_note}</p>}
      {canEdit && workspace.status === 'APPROVED' && <p className="tenant-warning">Saving changes to public information or images will hide this listing until it is approved again.</p>}
      {workspace.status === 'APPROVED' && <p><Link to={'/businesses/' + id + '/services'}>View public service menu</Link></p>}
      <nav aria-label="Business sections">
        <button aria-pressed={tab === 'details'} onClick={() => setTab('details')}>Business details</button>
        <button aria-pressed={tab === 'team'} onClick={() => setTab('team')}>Team and invitations</button>
        {workspace.capabilities?.includes('configure_services') && <button aria-pressed={tab === 'my-services'} onClick={() => setTab('my-services')}>My Services</button>}
        {workspace.capabilities?.includes('view_provider_offerings') && <button aria-pressed={tab === 'provider-services'} onClick={() => setTab('provider-services')}>Provider Services</button>}
        {canEdit && <button aria-pressed={tab === 'gallery'} onClick={() => setTab('gallery')}>Images</button>}
      </nav>
      {tab === 'my-services' && workspace.capabilities?.includes('configure_services') && <MyServices tenantId={id} providerEnabled={Boolean(ownMember?.is_provider_enabled)} />}
      {tab === 'provider-services' && workspace.capabilities?.includes('view_provider_offerings') && <ProviderServices
        tenantId={id} memberId={workspace.membership_id}
        canOverride={workspace.capabilities.includes('override_provider_terms')}
        canSetCurrency={workspace.capabilities.includes('manage_service_currency')}
        onCurrencyChanged={() => void load().catch((failure) => setError(tenantError(failure)))} />}
      <fieldset disabled={busy} className="tenant-panel" key={workspace.revision ?? workspace.status}>
        {tab === 'details' && <>
          {canEdit && <><ProfileForm workspace={workspace} categories={categories} save={save} /><AddressForm workspace={workspace} save={save} /></>}
          {owns && progress && <section><h2>Registration and review</h2>
            {progress.missing_fields.length > 0 && <p>Still required: {progress.missing_fields.map((field) => field.replaceAll('_', ' ')).join(', ')}.</p>}
            {progress.location_needs_confirmation && <p>Confirm the business address again. The geographic catalog has changed.</p>}
            <div className="tenant-actions">
              <button disabled={!progress.can_complete} onClick={() => void save('registration/complete/', { method: 'POST', body: {}, revision: workspace.revision })}>Complete registration</button>
              <button disabled={!progress.can_submit} onClick={() => void save('moderation/submit/', { method: 'POST', body: {}, revision: workspace.revision })}>Submit for review</button>
            </div>
          </section>}
        </>}
        {tab === 'gallery' && canEdit && <Gallery workspace={workspace} images={gallery} save={save} />}
        {tab === 'team' && <Team workspace={workspace} save={save} professions={professions}
          members={ownMember && !members?.results.some((member) => member.id === ownMember.id) ? [ownMember, ...members?.results ?? []] : members?.results ?? []}
          invitations={invites?.results ?? []}
          moreMembers={members?.next ? () => void more(members, setMembers) : undefined}
          moreInvites={invites?.next ? () => void more(invites, setInvites) : undefined} />}
      </fieldset>
    </>}
  </Shell>
}
