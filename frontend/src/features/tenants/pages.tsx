import { apiFeedback } from '../../i18n/api-errors'
import { formatDate, formatList } from '../../i18n/format'
import { LocalizedFileInput } from '../../i18n/LocalizedFileInput'
import { feedback, language, tr } from '../../i18n'
import { useTranslation } from 'react-i18next'
import { useCallback, useEffect, useRef, useState } from 'react'
import type { FormEvent, ReactNode } from 'react'
import { Link, useNavigate, useParams } from 'react-router'
import { AuthApiError, AuthClient } from '../auth/api/client'
import { errorMessage, firstFieldMessage } from '../auth/api/errors'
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
      stale_revision: tr('tenants:this_workspace_changed_reload_it_before_trying_again'),
      registration_incomplete: tr('tenants:complete_the_required_business_details_first'),
      invalid_location: tr('tenants:select_the_correct_country_administrative_area_and_city'),
      verified_phone_required: tr('tenants:verify_your_phone_in_account_security_to_view'),
      provider_disable_required: tr('tenants:the_owner_must_disable_provider_eligibility_before_this'),
      image_limit_reached: tr('tenants:this_business_already_has_six_images'),
      invitation_conflict: tr('tenants:revoke_the_pending_invitation_before_inviting_this_phone'),
      delivery_outcome_unknown: tr('tenants:sms_delivery_could_not_be_confirmed_check_the'),
      invalid_image: tr('tenants:choose_a_valid_jpeg_png_or_webp_image'),
    }
    const field = firstFieldMessage(error)
    if (field) return field
    if (Object.hasOwn(messages, error.code)) return messages[error.code]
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
  useTranslation()
  return <main className="tenant-shell">
    <header><nav aria-label={tr('tenants:account')}><Link to="/app">{tr('tenants:account')}</Link><Link to="/app/businesses">{tr('tenants:businesses')}</Link><Link to="/app/invitations">{tr('tenants:invitations')}</Link></nav><h1 dir="auto">{title}</h1></header>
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
  useTranslation()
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

  return <Shell title={tr('tenants:your_businesses')}>
    {error && <p role="alert">{feedback(apiFeedback(error))}</p>}
    <button disabled={busy} onClick={() => void create()}>{tr('tenants:register_a_business')}</button>
    {page && <ul className="tenant-list">{page.results.map((business) => <li key={business.id}>
      <Link to={'/app/businesses/' + business.id}><bdi>{business.name || tr('tenants:untitled_draft')}</bdi></Link> <span>{statusLabel(business.status)} · {statusLabel(business.role)}</span>
    </li>)}</ul>}
    {page?.next && <button onClick={() => void load(page.next!, true)}>{tr('tenants:more_businesses')}</button>}
  </Shell>
}

function statusLabel(status: string) {
  const key = 'tenants:status_' + status.toLowerCase()
  return ['DRAFT', 'PENDING_REVIEW', 'APPROVED', 'REJECTED', 'SUSPENDED', 'ARCHIVED', 'OWNER', 'MANAGER',
    'EMPLOYEE', 'ACTIVE', 'INACTIVE', 'PENDING', 'ACCEPTED', 'DECLINED', 'REVOKED', 'EXPIRED'].includes(status)
    ? tr(key) : tr('tenants:state_unknown')
}

function invitationDeliveryLabel(status: string) {
  switch (status) {
    case 'AWAITING_APPROVAL': return tr('tenants:waiting_for_business_approval')
    case 'AWAITING_CONFIGURATION': return tr('tenants:waiting_for_sms_delivery_prerequisites')
    case 'PROVIDER_ACCEPTED': return tr('tenants:sms_accepted_by_provider')
    case 'UNKNOWN_DELIVERY': return tr('tenants:sms_delivery_outcome_unknown')
    case 'FAILED': return tr('tenants:sms_failed')
    case 'QUEUED': return tr('tenants:sms_queued')
    case 'CANCELLED': return tr('tenants:sms_cancelled')
    case 'EXPIRED': return tr('tenants:sms_expired')
    default: return tr('tenants:state_unknown')
  }
}

export function InvitationInbox() {
  useTranslation()
  const { mutate, busy } = useTenantClient()
  const { page, error, load, setError } = usePage<PersonalInvitation>(prefix + 'me/invitations/')
  const [result, setResult] = useState('')
  useEffect(() => { void load() }, [load])
  async function respond(invite: PersonalInvitation, action: 'accept' | 'decline') {
    try {
      await mutate((client) => client.tenantRequest(prefix + 'me/invitations/' + invite.id + '/' + action + '/', { method: 'POST', body: {} }))
      setResult(action === 'accept' ? tr('tenants:invitation_accepted_the_business_is_in_your_workspaces') : tr('tenants:invitation_declined'))
      await load()
    } catch (failure) {
      if (failure instanceof AuthApiError && failure.code === 'not_found') {
        await load()
        setError(tr('tenants:this_invitation_is_no_longer_available'))
      } else {
        setError(tenantError(failure))
      }
    }
  }
  const visible = page?.results.filter((invite) => invite.can_accept)
  return <Shell title={tr('tenants:business_invitations')}>
    {error && <p role="alert">{feedback(apiFeedback(error))}</p>}{result && <p role="status">{feedback(apiFeedback(result))}</p>}
    {visible?.length === 0 && <p>{tr('tenants:you_have_no_pending_business_invitations')}</p>}
    <ul className="tenant-list">{visible?.map((invite) => <li key={invite.id}>
      <strong><bdi>{invite.tenant_name}</bdi></strong> · {statusLabel(invite.role)}
      <span>{tr('tenants:expires_date', { date: formatDate(invite.expires_at) })}</span>
      <div className="tenant-actions">
        <button disabled={busy} onClick={() => void respond(invite, 'accept')}>{tr('tenants:accept')}</button>
        <button disabled={busy} onClick={() => void respond(invite, 'decline')}>{tr('tenants:decline')}</button>
      </div>
    </li>)}</ul>
    {page?.next && <button onClick={() => void load(page.next!, true)}>{tr('tenants:more_invitations')}</button>}
  </Shell>
}

function requiredField(field: string) {
  const supported = ['name', 'category_slug', 'description', 'contact_phone', 'mode', 'location',
    'city_id', 'region_id', 'country_code', 'address', 'administrative_area_text']
  return tr(supported.includes(field) ? 'tenants:field_' + field : 'tenants:required_detail')
}

function fields(event: FormEvent<HTMLFormElement>) {
  event.preventDefault()
  return new FormData(event.currentTarget)
}

function ProfileForm({ workspace, categories, save }: { workspace: Workspace; categories: Reference[]; save: Mutation }) {
  useTranslation()
  const identity = workspace.capabilities.includes('edit_identity')
  return <section><h2>{tr('tenants:business_details')}</h2>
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
        <label>{tr('tenants:business_name')}<input name="name" dir="auto" defaultValue={workspace.name} required maxLength={160} /></label>
        <label>{tr('tenants:business_category')}<select name="category" required defaultValue={workspace.category_slug ?? ''}>
          <option value="">{tr('tenants:select_a_category')}</option>
          {workspace.category_slug && !categories.some((category) => category.slug === workspace.category_slug) &&
            <option value={workspace.category_slug}>{workspace.category_slug}</option>}
          {categories.map((category) => <option key={category.slug} value={category.slug}>{category.display_name}</option>)}
        </select></label>
      </>}
      <label>{tr('tenants:business_description')}<textarea name="description" dir="auto" defaultValue={workspace.description} required maxLength={4000} /></label>
      <label>{tr('tenants:public_business_phone')}<input name="phone" dir="ltr" type="tel" defaultValue={workspace.contact_phone} placeholder="+1 202 555 0100" required /></label>
      <label>{tr('tenants:public_email_optional')}<input name="email" type="email" defaultValue={workspace.public_email} /></label>
      <label>{tr('tenants:website_optional')}<input name="website" dir="ltr" type="url" defaultValue={workspace.website} /></label>
      <label>{tr('tenants:social_links_optional_one_per_line')}<textarea name="social" defaultValue={workspace.social_links.join('\n')} /></label>
      <button type="submit">{tr('tenants:save_business_details')}</button>
    </form>
    {identity && <form onSubmit={(event) => {
      const form = fields(event)
      void save('mode/', { method: 'PUT', body: { mode: form.get('mode') }, revision: workspace.revision })
    }}>
      <label>{tr('tenants:operating_mode')}<select name="mode" required defaultValue={workspace.mode ?? ''}>
        <option value="">{tr('tenants:select_a_mode')}</option><option value="SOLO">{tr('tenants:solo')}</option><option value="TEAM">{tr('tenants:team')}</option>
      </select></label>
      <p>{tr('tenants:team_businesses_can_start_with_just_the_owner')}</p>
      <button type="submit">{tr('tenants:save_operating_mode')}</button>
    </form>}
  </section>
}

function AddressForm({ workspace, save }: { workspace: Workspace; save: Mutation }) {
  useTranslation()
  const { get } = useTenantClient()
  const locale = language()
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
  useEffect(() => {
    let current = true
    void get<Country[]>('/api/v1/locations/countries/?lang=' + locale)
      .then((result) => { if (current) setCountries(result) })
      .catch((error) => { if (current) setCityError(tenantError(error)) })
    return () => { current = false }
  }, [get, locale])
  useEffect(() => {
    if (!country) return
    let current = true
    void get<Region[]>('/api/v1/locations/regions/?country=' + country + '&lang=' + locale).then((result) => { if (current) setRegions(result) }).catch((error) => { if (current) setCityError(tenantError(error)) })
    return () => { current = false }
  }, [country, get, locale])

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
    const params = new URLSearchParams({ country, search, lang: locale })
    if (region !== 'equivalent') params.set('region_id', region)
    const debounce = window.setTimeout(() => { void loadCities('/api/v1/locations/cities/?' + params, false, () => current) }, 180)
    return () => { current = false; window.clearTimeout(debounce) }
  }, [country, region, search, loadCities, locale])

  return <section><h2>{tr('tenants:business_address')}</h2>
    {cityError && <p role="alert">{feedback(apiFeedback(cityError))}</p>}
    <form onSubmit={(event) => {
      const data = fields(event)
      void save('location/', { method: 'PUT', revision: workspace.revision, body: {
        country_code: country, region_id: region === 'equivalent' ? null : Number(region),
        administrative_area_text: data.get('area') ?? '', city_id: city, address: data.get('address'),
        address_detail: data.get('address_detail'), postal_code: data.get('postal_code'),
      } }, true)
    }}>
      <label>{tr('tenants:country')}<select required value={country} onChange={(event) => {
        setCountry(event.target.value); setRegion(''); setCity(''); setRegions([]); setCities([]); setNextCity(null)
      }}>
        <option value="">{tr('tenants:select_a_country')}</option>
        {country && loc?.country_code === country && !countries.some((value) => value.code === country) && <option value={country}>{loc.country_name}</option>}
        {countries.map((value) => <option key={value.code} value={value.code}>{value.display_name}</option>)}
      </select></label>
      <label>{tr('tenants:province_state_or_administrative_region')}<select required disabled={!country} value={region} onChange={(event) => { setRegion(event.target.value); setCity(''); setCities([]); setNextCity(null) }}>
        <option value="">{tr('tenants:select_an_administrative_region')}</option>
        {loc?.region_id && String(loc.region_id) === region && !regions.some((value) => String(value.id) === region) && <option value={region}>{loc.administrative_area}</option>}
        {regions.map((value) => <option key={value.id} value={value.id}>{value.display_name}</option>)}
        <option value="equivalent">{tr('tenants:my_city_has_no_catalog_region')}</option>
      </select></label>
      {region === 'equivalent' && <label>{tr('tenants:administrative_area_or_district')}<input name="area" dir="auto" required maxLength={160} defaultValue={loc?.region_id === null ? loc.administrative_area : ''} /></label>}
      <label>{tr('tenants:find_a_city')}<input value={search} maxLength={100} onChange={(event) => setSearch(event.target.value)} disabled={!region} /></label>
      <label>{tr('tenants:city')}<select disabled={!region} required value={city} onChange={(event) => setCity(event.target.value)}>
        <option value="">{tr('tenants:select_a_city')}</option>
        {city && loc?.city_id === city && !cities.some((value) => value.id === city) && <option value={city}>{loc.city_name}</option>}
        {cities.map((value) => <option key={value.id} value={value.id}>{value.display_name}</option>)}
      </select></label>
      {nextCity && <button type="button" onClick={() => void loadCities(nextCity, true)}>{tr('tenants:load_more_cities')}</button>}
      <label>{tr('tenants:detailed_street_address')}<input name="address" dir="auto" required defaultValue={loc?.address} maxLength={500} /></label>
      <label>{tr('tenants:additional_address_details_optional')}<input name="address_detail" dir="auto" defaultValue={loc?.address_detail} maxLength={250} /></label>
      <label>{tr('tenants:postal_code_optional')}<input name="postal_code" dir="ltr" defaultValue={loc?.postal_code} maxLength={32} /></label>
      <button type="submit">{tr('tenants:save_address')}</button>
    </form>
    <p>{tr('tenants:exact_coordinates_are_optional')}</p>
  </section>
}

function Gallery({ workspace, images, save }: { workspace: Workspace; images: BusinessImage[]; save: Mutation }) {
  useTranslation()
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
  return <section><h2>{tr('tenants:business_images_optional')}</h2>
    {!images.length && <p className="tenant-placeholder">{tr('tenants:no_business_image_has_been_added')}</p>}
    <ul className="tenant-gallery">{images.map((image, index) => <li key={image.id}>
      <img src={image.content_url} alt={image.is_cover ? tr('tenants:business_cover') : tr('tenants:business_gallery_image')} />
      <div className="tenant-actions">
        <button type="button" onClick={() => void save('images/cover/', { method: 'PUT', body: { image_id: image.is_cover ? null : image.id }, revision: workspace.revision }, true)}>{image.is_cover ? tr('tenants:clear_cover') : tr('tenants:make_cover')}</button>
        <button type="button" disabled={!index} onClick={() => slot(image, index, -1)}>{tr('tenants:earlier')}</button>
        <button type="button" disabled={index + 1 === images.length} onClick={() => slot(image, index, 1)}>{tr('tenants:later')}</button>
        <button type="button" onClick={() => void save('images/' + image.id + '/', { method: 'DELETE', revision: workspace.revision }, true)}>{tr('tenants:remove_image')}</button>
      </div>
      <form onSubmit={(event) => upload(event, image.id)}><label>{tr('tenants:replace_image')}<LocalizedFileInput aria-label={tr('tenants:replace_image')} name="image" accept="image/jpeg,image/png,image/webp" required onChange={() => { uploadKey.current = undefined }} /></label><button type="submit">{tr('tenants:replace')}</button></form>
    </li>)}</ul>
    {images.length < 6 && <form onSubmit={(event) => upload(event)}>
      <label>{tr('tenants:upload_image')}<LocalizedFileInput aria-label={tr('tenants:upload_image')} name="image" accept="image/jpeg,image/png,image/webp" required onChange={() => { uploadKey.current = undefined }} /></label>
      <button type="submit">{tr('tenants:add_image')}</button>
      <p>{tr('tenants:jpeg_png_or_webp_up_to_five_mib')}</p>
    </form>}
  </section>
}

function Team({ workspace, members, invitations, professions, save, moreMembers, moreInvites }: {
  workspace: Workspace; members: Member[]; invitations: Invitation[]; professions: Reference[]; save: Mutation; moreMembers?: () => void; moreInvites?: () => void
}) {
  useTranslation()
  const owner = workspace.role === 'OWNER'
  const operator = owner || workspace.role === 'MANAGER'
  const inviteAttempt = useRef<{ key: string; locale: ReturnType<typeof language> }>(undefined)
  return <section><h2>{tr('tenants:team_and_professional_profiles')}</h2>
    {operator && workspace.mode === 'TEAM' && workspace.capabilities.includes('invite_employees') && <form onSubmit={(event) => {
      const data = fields(event)
      const items = (['MANAGER', 'EMPLOYEE'] as const).flatMap((role) =>
        String(data.get(role) ?? '').split(/[\n,]/).map((phone) => phone.trim()).filter(Boolean).map((phone) => ({ phone, role })))
      if (!items.length) return
      const { key, locale } = inviteAttempt.current ??= { key: crypto.randomUUID(), locale: language() }
      void save('invitations/', { method: 'POST', body: { items: items.map((item) => ({ ...item, locale })) }, idempotencyKey: key })
    }}>
      <h3>{tr('tenants:invite_team_members_optional')}</h3>
      {owner && <label>{tr('tenants:manager_phone_numbers')}<textarea name="MANAGER" dir="ltr" placeholder={tr('tenants:one_international_phone_number_per_line')} onChange={() => { inviteAttempt.current = undefined }} /></label>}
      <label>{tr('tenants:employee_phone_numbers')}<textarea name="EMPLOYEE" dir="ltr" placeholder={tr('tenants:one_international_phone_number_per_line')} onChange={() => { inviteAttempt.current = undefined }} /></label>
      <p>{tr('tenants:save_up_to_20_invitations_per_request_recipients')}</p>
      <button type="submit">{tr('tenants:save_invitations')}</button>
    </form>}
    {invitations.length > 0 && <ul className="tenant-list">{invitations.map((invite) => <li key={invite.id}>
      <bdi dir="ltr">{invite.masked_destination}</bdi> · {statusLabel(invite.role)} · {statusLabel(invite.status)} · {invitationDeliveryLabel(invite.delivery_status)}
      {invite.status === 'PENDING' && <div className="tenant-actions">
        {workspace.status === 'APPROVED' && <button type="button" onClick={() => void save('invitations/' + invite.id + '/resend/', { method: 'POST', body: {}, idempotencyKey: crypto.randomUUID() })}>{tr('tenants:request_another_sms')}</button>}
        <button type="button" onClick={() => void save('invitations/' + invite.id + '/revoke/', { method: 'POST', body: {} })}>{tr('tenants:revoke')}</button>
      </div>}
    </li>)}</ul>}
    {moreInvites && <button type="button" onClick={moreInvites}>{tr('tenants:more_invitations')}</button>}
    <ul className="tenant-list">{members.map((member) => {
      const path = 'members/' + member.id + '/'
      const me = member.id === workspace.membership_id
      return <li key={member.id}>
        <h3><bdi>{member.display_name || (me ? tr('tenants:your_profile') : tr('tenants:team_member'))}</bdi> · {statusLabel(member.role)}</h3>
        <p>{statusLabel(member.status)}</p>
        {workspace.capabilities.includes('professional_profile') && (operator || me) && <form onSubmit={(event) => {
          const form = fields(event)
          void save(path + 'professional-profile/', { method: 'PATCH', body: { display_name: form.get('display_name'), biography: form.get('biography') } })
        }}>
          <label>{tr('tenants:professional_display_name')}<input name="display_name" dir="auto" defaultValue={member.display_name} maxLength={120} /></label>
          <label>{tr('tenants:professional_biography')}<textarea name="biography" dir="auto" defaultValue={member.biography} maxLength={1000} /></label>
          <button type="submit">{tr('tenants:save_professional_profile')}</button>
        </form>}
        {owner && workspace.capabilities.includes('manage_professions') && <form onSubmit={(event) => {
          const form = fields(event)
          void save(path + 'professions/', { method: 'PUT', body: { profession_slugs: form.getAll('profession') } })
        }}>
          <label>{tr('tenants:professions')}<select name="profession" multiple defaultValue={member.profession_slugs}>
            {member.profession_slugs.filter((slug) => !professions.some((option) => option.slug === slug)).map((slug) => <option value={slug} key={slug}>{slug} {tr('tenants:inactive')}</option>)}
            {professions.map((option) => <option value={option.slug} key={option.slug}>{option.display_name}</option>)}
          </select></label>
          <button type="submit">{tr('tenants:save_professions')}</button>
        </form>}
        {workspace.capabilities.includes('manage_provider') && member.status === 'ACTIVE' && workspace.registration_completed_at && <label>
          <input type="checkbox" checked={member.is_provider_enabled} onChange={(event) => void save(path + 'provider-eligibility/', { method: 'PUT', body: { enabled: event.target.checked } })} /> {tr('tenants:provider_eligibility')}
        </label>}
        {owner && workspace.capabilities.includes('manage_roles') && member.role !== 'OWNER' && member.status === 'ACTIVE' && <button type="button" onClick={() => void save(path + 'role/', { method: 'PUT', body: { role: member.role === 'MANAGER' ? 'EMPLOYEE' : 'MANAGER' } })}>
          {tr('tenants:change_role', { role: statusLabel(member.role === 'MANAGER' ? 'EMPLOYEE' : 'MANAGER') })}
        </button>}
        {workspace.capabilities.includes('list_team') && operator && !me && member.role !== 'OWNER' && member.status === 'ACTIVE' &&
          <button type="button" onClick={() => void save(path + 'deactivate/', { method: 'POST', body: {} })}>{tr('tenants:deactivate_membership')}</button>}
      </li>
    })}</ul>
    {moreMembers && <button type="button" onClick={moreMembers}>{tr('tenants:more_team_members')}</button>}
  </section>
}

export function BusinessWorkspace() {
  const { workspaceId } = useParams()
  return workspaceId ? <WorkspacePage key={workspaceId} id={workspaceId} /> : null
}

function WorkspacePage({ id }: { id: string }) {
  useTranslation()
  const locale = language()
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
        get<BusinessImage[]>(path + 'images/'),
      ])
      setProgress(updates[0]); setGallery(updates[1])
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
  }, [get, path])
  useEffect(() => { void load().catch((failure) => setError(tenantError(failure))) }, [load])

  const canEdit = workspace?.capabilities?.includes('edit_profile')
  const canManageProfessions = workspace?.capabilities?.includes('manage_professions')
  useEffect(() => {
    let current = true
    const report = (failure: unknown) => { if (current) setError(tenantError(failure)) }
    if (canEdit) void get<Reference[]>('/api/v1/catalog/business-categories/?lang=' + locale)
      .then((result) => { if (current) setCategories(result) }).catch(report)
    if (canManageProfessions) void get<Reference[]>('/api/v1/catalog/professions/?lang=' + locale)
      .then((result) => { if (current) setProfessions(result) }).catch(report)
    return () => { current = false }
  }, [canEdit, canManageProfessions, get, locale])

  const save: Mutation = async (target, options, publicChange) => {
    if (busy) return
    if (publicChange && workspace?.status === 'APPROVED' && !window.confirm(tr('tenants:saving_public_changes_temporarily_hides_this_business_submit'))) return
    setError(''); setNotice('')
    try {
      await mutate((client) => client.tenantRequest(path + target, options))
      await load()
      setNotice(tr('tenants:changes_saved'))
    } catch (failure) { setError(tenantError(failure)) }
  }

  async function more<T>(page: Page<T> | undefined, set: (result: Page<T>) => void) {
    if (!page?.next) return
    try {
      const response = await get<Page<T>>(page.next)
      set({ ...response, results: [...page.results, ...response.results] })
    } catch (failure) { setError(tenantError(failure)) }
  }

  const owns = workspace?.role === 'OWNER'
  return <Shell title={workspace?.name || tr('tenants:business_workspace')}>
    {error && <p role="alert">{feedback(apiFeedback(error))} <button onClick={() => void load().catch((failure) => setError(tenantError(failure)))}>{tr('tenants:reload_workspace')}</button></p>}
    {notice && <p role="status">{feedback(apiFeedback(notice))}</p>}
    {workspace && <>
      <p>{statusLabel(workspace.status)} · {statusLabel(workspace.role)}</p>
      {workspace.moderation_note && <p dir="auto">{workspace.moderation_note}</p>}
      {canEdit && workspace.status === 'APPROVED' && <p className="tenant-warning">{tr('tenants:saving_changes_to_public_information_or_images_will')}</p>}
      {workspace.status === 'APPROVED' && <p><Link to={'/businesses/' + id + '/services'}>{tr('tenants:view_public_service_menu')}</Link></p>}
      <nav aria-label={tr('tenants:business_sections')}>
        <button aria-pressed={tab === 'details'} onClick={() => setTab('details')}>{tr('tenants:business_details')}</button>
        <button aria-pressed={tab === 'team'} onClick={() => setTab('team')}>{tr('tenants:team_and_invitations')}</button>
        {workspace.capabilities?.includes('configure_services') && <button aria-pressed={tab === 'my-services'} onClick={() => setTab('my-services')}>{tr('tenants:my_services')}</button>}
        {workspace.capabilities?.includes('view_provider_offerings') && <button aria-pressed={tab === 'provider-services'} onClick={() => setTab('provider-services')}>{tr('tenants:provider_services')}</button>}
        {canEdit && <button aria-pressed={tab === 'gallery'} onClick={() => setTab('gallery')}>{tr('tenants:images')}</button>}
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
          {owns && progress && <section><h2>{tr('tenants:registration_and_review')}</h2>
            {progress.missing_fields.length > 0 && <p>{tr('tenants:required_list', { fields: formatList(progress.missing_fields.map(requiredField)) })}</p>}
            {progress.location_needs_confirmation && <p>{tr('tenants:confirm_the_business_address_again_the_geographic_catalog')}</p>}
            <div className="tenant-actions">
              <button disabled={!progress.can_complete} onClick={() => void save('registration/complete/', { method: 'POST', body: {}, revision: workspace.revision })}>{tr('tenants:complete_registration')}</button>
              <button disabled={!progress.can_submit} onClick={() => void save('moderation/submit/', { method: 'POST', body: {}, revision: workspace.revision })}>{tr('tenants:submit_for_review')}</button>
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
