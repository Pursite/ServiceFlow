import { apiFeedback } from '../../i18n/api-errors'
import { formatDate, formatList } from '../../i18n/format'
import { LocalizedFileInput } from '../../i18n/LocalizedFileInput'
import { feedback, language, tr } from '../../i18n'
import { useTranslation } from 'react-i18next'
import { useCallback, useEffect, useRef, useState } from 'react'
import type { FormEvent, ReactNode } from 'react'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router'
import { Building2, ClipboardList, Inbox, Plus } from 'lucide-react'
import { PageIntro } from '../../components/ui/PageIntro'
import { ConfirmDialog } from '../../components/ui/ConfirmDialog'
import { AuthApiError, AuthClient } from '../auth/api/client'
import { errorMessage, firstFieldMessage } from '../auth/api/errors'
import { useSession } from '../auth/hooks/session-context'
import { LocationPicker } from '../locations/LocationPicker'
import type { LocationSelection } from '../locations/LocationPicker'
import { OwnerDetails } from './OwnerDetails'
import { WalletPanel } from '../wallets/Wallet'
import { AppointmentList } from '../bookings/Appointments'
import { MySchedule } from './Scheduling'
import { MyServices, ProviderServices } from './services'
import './workspace.css'

const prefix = '/api/v1/tenants/'
type Role = 'OWNER' | 'MANAGER' | 'EMPLOYEE'
type Mode = 'SOLO' | 'TEAM'
type MedicalDiscipline = 'MEDICAL' | 'DENTAL' | 'ALLIED'
const medicalTypes: Record<string, MedicalDiscipline[]> = {
  MEDICAL_PRACTICE: ['MEDICAL'],
  MEDICAL_CLINIC: ['MEDICAL', 'ALLIED'],
  DENTAL_PRACTICE: ['DENTAL'],
  DENTAL_CLINIC: ['DENTAL'],
  ALLIED_HEALTH_PRACTICE: ['ALLIED'],
  ALLIED_HEALTH_CENTER: ['ALLIED'],
}
const medicalCategory = 'medical-dental'
type Page<T> = { results: T[]; next: string | null }
type Summary = { id: string; name: string; status: string; mode: Mode | null; role: Role; membership_id: string }
type Location = { country_code: string; country_name: string; region_id: number | null; administrative_area: string; city_id: string; city_name: string; address: string; address_detail: string; postal_code: string; has_building_number: boolean | null; building_number: string; floor: string; unit: string; address_confirmed_at: string | null; operational_timezone: string | null }
type Workspace = Summary & {
  medical_business_type: string | null; medical_specialty_slugs: string[]
  revision: number; description: string; category_slug: string | null; contact_phone: string
  public_email: string; website: string; social_links: string[]; location: Location | null
  moderation_note: string; capabilities: string[]; registration_completed_at: string | null
}
type Progress = { missing_fields: string[]; can_complete: boolean; can_submit: boolean; location_needs_confirmation: boolean }
type Reference = { slug: string; display_name: string; medical_discipline?: MedicalDiscipline | null }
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

function Shell({ title, children, actions }: { title: string; children: ReactNode; actions?: ReactNode }) {
  return <main className="tenant-shell">
    <PageIntro title={<bdi>{title}</bdi>} actions={actions} />
    {children}
  </main>
}

function usePage<T extends { id: string }>(path: string) {
  const { get } = useTenantClient()
  const [page, setPage] = useState<Page<T>>()
  const [failure, setFailure] = useState<{ cause: unknown; next: string; append: boolean }>()
  const [feedbackMessage, setFeedbackMessage] = useState('')
  const request = useRef({ generation: 0, cursor: '' })
  const load = useCallback(async (next = path, append = false) => {
    const current = request.current
    if (append && current.cursor) return
    const generation = ++current.generation
    current.cursor = next
    try {
      const result = await get<Page<T>>(next)
      if (generation !== current.generation) return
      setFailure(undefined)
      setFeedbackMessage('')
      setPage((previous) => {
        if (!append || !previous) return result
        const existing = new Set(previous.results.map((item) => item.id))
        return { ...result, results: [...previous.results, ...result.results.filter((item) => !existing.has(item.id))] }
      })
    } catch (failure) {
      if (generation === current.generation) {
        const accessLost = failure instanceof AuthApiError && [401, 403, 404].includes(failure.status)
        if (accessLost) setPage(undefined)
        setFeedbackMessage('')
        setFailure({ cause: failure, next: accessLost ? path : next, append: !accessLost && append })
      }
    } finally {
      if (generation === current.generation) current.cursor = ''
    }
  }, [get, path])
  useEffect(() => {
    const current = request.current
    return () => { current.generation++; current.cursor = '' }
  }, [path])
  return {
    page, error: feedbackMessage || (failure ? tenantError(failure.cause) : ''),
    load, setError: setFeedbackMessage,
    retry: () => failure ? load(failure.next, failure.append) : load(),
  }
}

export function BusinessList() {
  useTranslation()
  const { mutate, busy } = useTenantClient()
  const { page, error: loadError, load, retry } = usePage<Summary>(prefix + 'me/workspaces/')
  const [createError, setCreateError] = useState<{ cause: unknown }>()
  const navigate = useNavigate()
  const draftKey = useRef<string>(undefined)
  useEffect(() => { void load() }, [load])

  async function create() {
    setCreateError(undefined)
    draftKey.current ??= crypto.randomUUID()
    try {
      const created = await mutate((client) => client.tenantRequest<Workspace>(prefix + 'drafts/', { method: 'POST', body: {}, idempotencyKey: draftKey.current }))
      draftKey.current = undefined
      navigate('/app/businesses/' + created.id)
    } catch (failure) { setCreateError({ cause: failure }) }
  }

  return <Shell title={tr('tenants:your_businesses')} actions={
    <button className="sf-button" disabled={busy} onClick={() => void create()}><Plus size={18} aria-hidden="true" />{tr('tenants:register_a_business')}</button>
  }>
    {loadError && <p role="alert">{feedback(apiFeedback(loadError))} <button type="button" onClick={() => void retry()}>{tr('common:try_again')}</button></p>}
    {createError && <p role="alert">{feedback(apiFeedback(tenantError(createError.cause)))} <button type="button" disabled={busy} onClick={() => void create()}>{tr('tenants:retry_draft_creation')}</button></p>}
    {!page && !loadError && <p role="status">{tr('common:one_moment')}</p>}
    {page?.results.length === 0 && <div className="sf-empty"><Building2 size={26} aria-hidden="true" /><p>{tr('workspace:business_empty')}</p></div>}
    {page && <ul className="tenant-list workspace-business-list">{page.results.map((business) => <li key={business.id}>
      <Building2 size={22} aria-hidden="true" />
      <div><Link to={'/app/businesses/' + business.id}><bdi>{business.name || tr('tenants:untitled_draft')}</bdi></Link>
        <p>{statusLabel(business.role)}</p></div>
      <span className="sf-status" data-status={business.status}>{statusLabel(business.status)}</span>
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
    {!page && !error && <p role="status">{tr('common:one_moment')}</p>}
    {visible?.length === 0 && <div className="sf-empty"><Inbox size={24} aria-hidden="true" /><p>{tr('tenants:you_have_no_pending_business_invitations')}</p></div>}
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
    'city_id', 'region_id', 'country_code', 'address', 'administrative_area_text',
    'postal_code', 'building_number', 'legal_details', 'owner_identity', 'medical_specialties', 'medical_offerings']
  return tr(supported.includes(field) ? 'tenants:field_' + field : 'tenants:required_detail')
}

function fields(event: FormEvent<HTMLFormElement>) {
  event.preventDefault()
  return new FormData(event.currentTarget)
}

function ProfileForm({ workspace, categories, save }: { workspace: Workspace; categories: Reference[]; save: Mutation }) {
  const { i18n } = useTranslation()
  const { get } = useTenantClient()
  const identity = workspace.capabilities.includes('edit_identity')
  const [category, setCategory] = useState(workspace.category_slug ?? '')
  const [medicalType, setMedicalType] = useState(workspace.medical_business_type ?? '')
  const [selected, setSelected] = useState(workspace.medical_specialty_slugs ?? [])
  const [specialties, setSpecialties] = useState<Reference[]>()
  const [loadError, setLoadError] = useState(false)
  const [retry, setRetry] = useState(0)
  const showMedical = identity && category === medicalCategory
  const allowed = medicalTypes[medicalType] ?? []
  const choices = specialties?.filter((item) => item.medical_discipline && allowed.includes(item.medical_discipline)) ?? []
  const chosen = choices.filter((item) => selected.includes(item.slug))
  const validMedical = chosen.length > 0 && (medicalType !== 'MEDICAL_CLINIC' || chosen.some((item) => item.medical_discipline === 'MEDICAL'))

  useEffect(() => {
    if (!showMedical) return
    let current = true
    void get<Reference[]>('/api/v1/catalog/professions/?business_category=' + medicalCategory + '&lang=' + language())
      .then((rows) => { if (current) { setSpecialties(rows); setLoadError(false) } })
      .catch(() => { if (current) setLoadError(true) })
    return () => { current = false }
  }, [get, showMedical, i18n.resolvedLanguage, retry])

  return <section><h2>{tr('tenants:business_details')}</h2>
    <form onSubmit={(event) => {
      const form = fields(event)
      const body = {
        ...(identity ? { name: form.get('name'), category_slug: category } : {}),
        ...(showMedical ? {
          medical_business_type: medicalType,
          medical_specialty_slugs: chosen.map((item) => item.slug),
        } : {}),
        description: form.get('description'),
        ...(form.get('phone') ? { contact_phone: form.get('phone') } : {}),
        public_email: form.get('email'),
        website: form.get('website'), social_links: String(form.get('social')).split('\n').map((link) => link.trim()).filter(Boolean),
      }
      void save('profile/', { method: 'PATCH', body, revision: workspace.revision }, true)
    }}>
      {identity && <>
        <label>{tr('tenants:business_name')}<input name="name" dir="auto" defaultValue={workspace.name} required maxLength={160} /></label>
        <label>{tr('tenants:business_category')}<select name="category" required value={category} onChange={(event) => setCategory(event.currentTarget.value)}>
          <option value="">{tr('tenants:select_a_category')}</option>
          {workspace.category_slug && !categories.some((category) => category.slug === workspace.category_slug) &&
            <option value={workspace.category_slug}>{workspace.category_slug}</option>}
          {categories.map((category) => <option key={category.slug} value={category.slug}>{category.display_name}</option>)}
        </select></label>
      </>}
      {showMedical && <fieldset className="tenant-panel">
        <legend>{tr('tenants:medical_classification')}</legend>
        <label>{tr('tenants:medical_business_type')}<select value={medicalType} onChange={(event) => setMedicalType(event.currentTarget.value)} required>
          <option value="">{tr('tenants:select_medical_business_type')}</option>
          {Object.keys(medicalTypes).map((value) => <option key={value} value={value}>{tr('tenants:medical_type_' + value)}</option>)}
        </select></label>
        {loadError && <p role="alert">{tr('tenants:medical_specialties_unavailable')} <button type="button" onClick={() => setRetry(retry + 1)}>{tr('tenants:retry')}</button></p>}
        {!specialties && !loadError && <p role="status">{tr('tenants:loading_medical_specialties')}</p>}
        {medicalType && specialties && <label>{tr('tenants:medical_specialties')}
          <select multiple size={6} value={chosen.map((item) => item.slug)} onChange={(event) => {
            setSelected(Array.from(event.currentTarget.selectedOptions, (item) => item.value))
          }}>
            {choices.map((item) => <option key={item.slug} value={item.slug}>{item.display_name}</option>)}
          </select>
        </label>}
        <p>{tr('tenants:medical_specialties_help')}</p>
      </fieldset>}
      <label>{tr('tenants:business_description')}<textarea name="description" dir="auto" defaultValue={workspace.description} required maxLength={4000} /></label>
      <label>{tr('tenants:public_business_phone')}<input name="phone" dir="ltr" type="tel" defaultValue={workspace.contact_phone} placeholder="021 0000 0000" required /></label>
      <label>{tr('tenants:public_email_optional')}<input name="email" type="email" defaultValue={workspace.public_email} /></label>
      <label>{tr('tenants:website_optional')}<input name="website" dir="ltr" type="url" defaultValue={workspace.website} /></label>
      <label>{tr('tenants:social_links_optional_one_per_line')}<textarea name="social" defaultValue={workspace.social_links.join('\n')} /></label>
      <button type="submit" disabled={showMedical && (loadError || !validMedical)}>{tr('tenants:save_business_details')}</button>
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
  const loc = workspace.location
  const [selection, setSelection] = useState<LocationSelection | null>(() => {
    if (!loc?.address_confirmed_at || !loc.region_id) return null
    const province = { id: loc.region_id, display_name: loc.administrative_area }
    return { province, city: { id: loc.city_id, display_name: loc.city_name, region: province } }
  })
  const [building, setBuilding] = useState(loc?.has_building_number === false ? 'no' : loc?.has_building_number ? 'yes' : '')
  return <section><h2>{tr('tenants:business_address')}</h2>
    <form onSubmit={(event) => {
      const data = fields(event)
      if (!selection) return
      void save('location/', { method: 'PUT', revision: workspace.revision, body: {
        country_code: 'IR', region_id: selection.province.id, city_id: selection.city.id,
        address: data.get('address'), address_detail: data.get('address_detail'), postal_code: data.get('postal_code'),
        has_building_number: building === 'yes', building_number: data.get('building_number') ?? '',
        floor: data.get('floor'), unit: data.get('unit'),
      } }, true)
    }}>
      <LocationPicker value={selection} onChange={setSelection} />
      <label>{tr('tenants:detailed_street_address')}<input name="address" dir="auto" required defaultValue={loc?.address} maxLength={500} /></label>
      <label>{tr('locations:postal_code')}<input name="postal_code" dir="ltr" inputMode="numeric" required defaultValue={loc?.postal_code} maxLength={10} /></label>
      <label>{tr('locations:building_status')}<select required value={building} onChange={(event) => setBuilding(event.target.value)}>
        <option value="">{tr('locations:choose_building_status')}</option>
        <option value="yes">{tr('locations:has_building_number')}</option>
        <option value="no">{tr('locations:no_building_number')}</option>
      </select></label>
      {building === 'yes' && <label>{tr('locations:building_number')}<input name="building_number" dir="auto" required maxLength={32} defaultValue={loc?.building_number} /></label>}
      <label>{tr('locations:floor')}<input name="floor" dir="auto" maxLength={32} defaultValue={loc?.floor} /></label>
      <label>{tr('locations:unit')}<input name="unit" dir="auto" maxLength={32} defaultValue={loc?.unit} /></label>
      <label>{tr('tenants:additional_address_details_optional')}<input name="address_detail" dir="auto" defaultValue={loc?.address_detail} maxLength={250} /></label>
      <button type="submit" disabled={!selection}>{tr('tenants:save_address')}</button>
    </form>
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
      {owner && <label>{tr('tenants:manager_phone_numbers')}<textarea name="MANAGER" dir="ltr" placeholder={tr('tenants:one_iranian_mobile_number_per_line')} onChange={() => { inviteAttempt.current = undefined }} /></label>}
      <label>{tr('tenants:employee_phone_numbers')}<textarea name="EMPLOYEE" dir="ltr" placeholder={tr('tenants:one_iranian_mobile_number_per_line')} onChange={() => { inviteAttempt.current = undefined }} /></label>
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
  const [search, setSearch] = useSearchParams()
  const [pendingPublicChange, setPendingPublicChange] = useState<{ path: string; options: Parameters<Mutation>[1] }>()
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
    if (publicChange && workspace?.status === 'APPROVED') {
      setPendingPublicChange({ path: target, options })
      return
    }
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
  const capabilities = workspace?.capabilities ?? []
  const sections = [
    { id: 'details', label: 'tenants:business_details', visible: true },
    { id: 'team', label: 'tenants:team_and_invitations', visible: true },
    { id: 'my-services', label: 'tenants:my_services', visible: capabilities.includes('configure_services') },
    { id: 'provider-services', label: 'tenants:provider_services', visible: capabilities.includes('view_provider_offerings') },
    { id: 'schedule', label: 'scheduling:my_schedule', visible: capabilities.includes('configure_schedule') },
    { id: 'bookings', label: 'bookings:business', visible: capabilities.includes('view_booking_summaries') },
    { id: 'wallet', label: 'wallets:wallet', visible: owns },
    { id: 'gallery', label: 'tenants:images', visible: canEdit },
  ].filter(section => section.visible)
  const requested = search.get('section')
  const tab = sections.find(section => section.id === requested)?.id ?? 'details'
  function setTab(section: string) {
    setSearch(previous => {
      const updated = new URLSearchParams(previous)
      if (section === 'details') updated.delete('section')
      else updated.set('section', section)
      return updated
    })
  }
  return <Shell title={workspace?.name || tr('tenants:business_workspace')} actions={
    <Link className="sf-button" data-variant="outline" to="/app/businesses">{tr('tenants:your_businesses')}</Link>
  }>
    {pendingPublicChange && <ConfirmDialog title={tr('tenants:business_details')}
      message={tr('tenants:saving_public_changes_temporarily_hides_this_business_submit')}
      dismiss={() => setPendingPublicChange(undefined)} confirm={() => {
        setPendingPublicChange(undefined)
        void save(pendingPublicChange.path, pendingPublicChange.options)
      }} />}
    {error && <p role="alert">{feedback(apiFeedback(error))} <button onClick={() => void load().catch((failure) => setError(tenantError(failure)))}>{tr('tenants:reload_workspace')}</button></p>}
    {!workspace && !error && <p role="status">{tr('common:one_moment')}</p>}
    {notice && <p role="status">{feedback(apiFeedback(notice))}</p>}
    {workspace && <>
      <div className="workspace-heading">
        <span className="sf-status" data-status={workspace.status}>{statusLabel(workspace.status)}</span>
        <span>{statusLabel(workspace.role)}</span>
        {capabilities.includes('view_booking_summaries') && <Link to={'/app/businesses/' + id + '/reports'}>{tr('reports:tenant_title')}</Link>}
        {capabilities.includes('configure_schedule') && <Link to={'/app/reports/provider?tenant=' + id}>{tr('reports:provider_title')}</Link>}
        {workspace.status === 'APPROVED' && <Link to={'/businesses/' + id + '/services'}>{tr('tenants:view_public_service_menu')}</Link>}
      </div>
      {workspace.moderation_note && <p dir="auto">{workspace.moderation_note}</p>}
      {canEdit && workspace.status === 'APPROVED' && <p className="tenant-warning">{tr('tenants:saving_changes_to_public_information_or_images_will')}</p>}
      <nav className="workspace-sections" aria-label={tr('tenants:business_sections')}>
        {sections.map(section => <button key={section.id} type="button" aria-pressed={tab === section.id}
          onClick={() => setTab(section.id)}>{tr(section.label)}</button>)}
      </nav>
      {tab === 'my-services' && workspace.capabilities?.includes('configure_services') && <MyServices tenantId={id} providerEnabled={Boolean(ownMember?.is_provider_enabled)} />}
      {tab === 'wallet' && owns && <WalletPanel tenantId={id} />}
      {tab === 'bookings' && workspace.capabilities?.includes('view_booking_summaries') && <AppointmentList tenantId={id} />}
      {tab === 'schedule' && workspace.capabilities?.includes('configure_schedule') && <MySchedule tenantId={id} enabled={Boolean(ownMember?.is_provider_enabled)} />}
      {tab === 'provider-services' && workspace.capabilities?.includes('view_provider_offerings') && <ProviderServices
        tenantId={id} memberId={workspace.membership_id}
        canOverride={workspace.capabilities.includes('override_provider_terms')} />}
      <fieldset disabled={busy} className="tenant-panel" key={workspace.revision ?? workspace.status}>
        {tab === 'details' && <>
          {canEdit && <><ProfileForm workspace={workspace} categories={categories} save={save} /><AddressForm workspace={workspace} save={save} /></>}
          {owns && workspace.status !== 'ARCHIVED' && <OwnerDetails tenantId={id} revision={workspace.revision} onSaved={() => {
            void load().catch((failure) => setError(tenantError(failure)))
          }} />}
          {owns && progress && <section><h2 className="sf-icon-heading"><ClipboardList size={20} aria-hidden="true" />{tr('tenants:registration_and_review')}</h2>
            {progress.missing_fields.length > 0 && <p>{tr('tenants:required_list', { fields: formatList(progress.missing_fields.map(requiredField)) })}</p>}
            {workspace.capabilities?.includes('configure_schedule') && <button type="button" onClick={() => setTab('schedule')}>{tr('scheduling:optional_setup')}</button>}
            {progress.location_needs_confirmation && <p>{tr('tenants:confirm_the_business_address_again_the_geographic_catalog')}</p>}
            <div className="tenant-actions">
              <button disabled={!progress.can_complete} onClick={() => void save('registration/complete/', { method: 'POST', body: {}, revision: workspace.revision })}>{tr('tenants:complete_registration')}</button>
              <button disabled={!progress.can_submit} onClick={() => void save('moderation/submit/', { method: 'POST', body: {}, revision: workspace.revision })}>{tr('tenants:submit_for_review')}</button>
            </div>
          </section>}
        </>}
        {tab === 'gallery' && canEdit && <Gallery workspace={workspace} images={gallery} save={save} />}
        {tab === 'team' && <Team workspace={workspace} save={save} professions={professions.filter((profession) => workspace.category_slug === medicalCategory
            ? (workspace.medical_specialty_slugs ?? []).includes(profession.slug)
            : !profession.medical_discipline)}
          members={ownMember && !members?.results.some((member) => member.id === ownMember.id) ? [ownMember, ...members?.results ?? []] : members?.results ?? []}
          invitations={invites?.results ?? []}
          moreMembers={members?.next ? () => void more(members, setMembers) : undefined}
          moreInvites={invites?.next ? () => void more(invites, setInvites) : undefined} />}
      </fieldset>
    </>}
  </Shell>
}
