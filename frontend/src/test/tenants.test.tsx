import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { AppRouter } from '../app/AppRouter'

const root = '/api/v1/tenants/'
const tenant = {
  id: 'biz', name: 'Example salon', role: 'OWNER', status: 'DRAFT', mode: 'TEAM', membership_id: 'member',
  revision: 8, description: 'A business description', location: null, category_slug: 'salon',
  contact_phone: '+989120000100', public_email: '', website: '', social_links: [], moderation_note: '',
  capabilities: ['edit_profile', 'edit_identity', 'list_team', 'invite_employees', 'invite_managers', 'manage_provider'],
  registration_completed_at: null,
}
const ownProfile = { id: 'member', role: 'OWNER', status: 'ACTIVE', display_name: '', biography: '', profession_slugs: [], is_provider_enabled: true }

const reply = (body: unknown, status = 200) => new Response(JSON.stringify(body), {
  status, headers: { 'Content-Type': 'application/json' },
})

function endpoints(extra: Record<string, unknown> = {}) {
  return {
    '/api/v1/account/auth/session/': { state: 'authenticated', profile_complete: false },
    '/api/v1/account/auth/csrf/': { csrf_token: 'masked-test-csrf' },
    [root + 'biz/']: tenant,
    [root + 'biz/onboarding/']: { missing_fields: [], can_complete: true, can_submit: false, location_needs_confirmation: false },
    [root + 'biz/images/']: [],
    [root + 'biz/members/']: { results: [ownProfile], next: null },
    [root + 'biz/members/member/']: ownProfile,
    [root + 'biz/invitations/']: { results: [], next: null },
    '/api/v1/catalog/business-categories/': [{ slug: 'salon', display_name: 'Salon' }],
    '/api/v1/locations/countries/': [],
    ...extra,
  } as Record<string, unknown>
}

function open(path: string, responses: Record<string, unknown>, action: (path: string, init?: RequestInit) => Response | undefined) {
  const fetch = vi.fn(async (request: string, init?: RequestInit) => {
    const response = action(request, init)
    if (response) return response
    if (!(request in responses)) throw new Error('Unhandled request: ' + request)
    return reply(responses[request])
  })
  vi.stubGlobal('fetch', fetch)
  render(<MemoryRouter initialEntries={[path]}><AppRouter /></MemoryRouter>)
  return fetch
}

afterEach(() => vi.unstubAllGlobals())

describe('tenant workspace', () => {
  it('retries the failed workspace page and appends it to the existing results', async () => {
    const list = root + 'me/workspaces/'
    const next = list + '?cursor=fixture'
    let pages = 0
    const fetch = open('/app/businesses', endpoints({
      [list]: { results: [tenant], next },
    }), path => {
      if (path === next) return ++pages === 1 ? reply({ error: { code: 'security_unavailable' } }, 503)
        : reply({ results: [{ ...tenant, id: 'second', name: 'Second workspace' }], next: null })
    })
    fireEvent.click(await screen.findByRole('button', { name: 'More businesses' }, { timeout: 3000 }))
    fireEvent.click(await screen.findByRole('button', { name: 'Try Again' }))
    expect(await screen.findByRole('link', { name: 'Second workspace' })).toBeVisible()
    expect(screen.getByRole('link', { name: tenant.name })).toBeVisible()
    expect(fetch.mock.calls.filter(([url]) => url === list || url === next).map(([url]) => url)).toEqual([list, next, next])
  })
  it('retries list reads and draft creation independently, reusing the draft key', async () => {
    const list = root + 'me/workspaces/'
    const drafts = root + 'drafts/'
    let reads = 0
    let creates = 0
    const fetch = open('/app/businesses', endpoints(), path => {
      if (path === list) return ++reads === 1 ? reply({ error: { code: 'security_unavailable' } }, 503)
        : reply({ results: [], next: null })
      if (path === drafts) return ++creates === 1 ? reply({ error: { code: 'security_unavailable' } }, 503)
        : reply(tenant, 201)
    })

    const retryList = await screen.findByRole('button', { name: 'Try Again' }, { timeout: 3000 })
    fireEvent.click(screen.getByRole('button', { name: 'Register a business' }))
    const retryDraft = await screen.findByRole('button', { name: 'Retry draft creation' })
    const originalKey = new Headers(fetch.mock.calls.find(([path]) => path === drafts)?.[1]?.headers).get('Idempotency-Key')
    expect(originalKey).toBeTruthy()
    fireEvent.click(retryList)
    expect(await screen.findByText('You are not in any business workspaces yet.')).toBeVisible()
    expect(retryDraft).toBeVisible()
    expect(creates).toBe(1)

    fireEvent.click(retryDraft)
    expect(await screen.findByRole('heading', { name: 'Example salon' })).toBeVisible()
    expect(reads).toBe(2)
    expect(creates).toBe(2)
    const [, retry] = fetch.mock.calls.filter(([path]) => path === drafts)
    expect(new Headers(retry[1]?.headers).get('Idempotency-Key')).toBe(originalKey)
  })

  it('completes a Team registration without an invitation or an image', async () => {
    const fetch = open('/app/businesses/biz', endpoints(), (path) =>
      path.endsWith('/registration/complete/') ? reply(tenant) : undefined)
    const complete = await screen.findByRole('button', { name: 'Complete registration' })
    fireEvent.click(complete)
    await waitFor(() => expect(fetch).toHaveBeenCalledWith(root + 'biz/registration/complete/', expect.objectContaining({
      method: 'POST', headers: expect.objectContaining({ 'If-Match': '"8"', 'X-CSRFToken': 'masked-test-csrf' }),
    })))
    expect(fetch.mock.calls.some(([path, init]) => path.endsWith('/invitations/') && init?.method === 'POST')).toBe(false)
  })

  it('submits only medical specialties compatible with the selected business type', async () => {
    const categories = [{ slug: 'salon', display_name: 'Salon' }, { slug: 'medical-dental', display_name: 'Medical & Dental' }]
    const fetch = open('/app/businesses/biz', endpoints({
      '/api/v1/catalog/business-categories/?lang=en': categories,
      '/api/v1/catalog/professions/?business_category=medical-dental&lang=en': [
        { slug: 'physiotherapy', display_name: 'Physiotherapy', medical_discipline: 'ALLIED' },
        { slug: 'dermatology', display_name: 'Dermatology', medical_discipline: 'MEDICAL' },
        { slug: 'orthodontics', display_name: 'Orthodontics', medical_discipline: 'DENTAL' },
      ],
    }), (path, init) => path === root + 'biz/profile/' && init?.method === 'PATCH' ? reply(tenant) : undefined)
    await screen.findByRole('option', { name: 'Medical & Dental' })
    fireEvent.change(screen.getByLabelText('Business category'), { target: { value: 'medical-dental' } })
    fireEvent.change(screen.getByLabelText('Medical business type'), { target: { value: 'MEDICAL_CLINIC' } })
    const dermatology = await screen.findByRole<HTMLOptionElement>('option', { name: 'Dermatology' })
    const physiotherapy = screen.getByRole<HTMLOptionElement>('option', { name: 'Physiotherapy' })
    expect(screen.queryByRole('option', { name: 'Orthodontics' })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Save business details' })).toBeDisabled()
    dermatology.selected = true
    physiotherapy.selected = true
    fireEvent.change(screen.getByRole('listbox', { name: 'Specialties' }))
    fireEvent.click(screen.getByRole('button', { name: 'Save business details' }))
    await waitFor(() => expect(fetch.mock.calls.some(([path]) => path === root + 'biz/profile/')).toBe(true))
    const options = fetch.mock.calls.find(([path]) => path === root + 'biz/profile/')?.[1]
    expect(JSON.parse(String(options?.body))).toMatchObject({
      category_slug: 'medical-dental', medical_business_type: 'MEDICAL_CLINIC',
      medical_specialty_slugs: ['physiotherapy', 'dermatology'],
    })
  })

  it('keeps an enabled provider toggle checked after a booking conflict', async () => {
    open('/app/businesses/biz', endpoints({ [root + 'biz/']: { ...tenant, registration_completed_at: '2026-11-27T12:00:00Z' } }), (path) =>
      path.endsWith('/provider-eligibility/') ? reply({ error: { code: 'provider_has_active_bookings' } }, 409) : undefined)
    fireEvent.click(await screen.findByRole('button', { name: 'Team and invitations' }))
    const provider = await screen.findByRole('checkbox', { name: 'Provider eligibility' })
    expect(provider).toBeChecked()
    fireEvent.click(provider)
    expect(await screen.findByRole('alert')).toHaveTextContent('Cannot disable this service provider while unresolved bookings exist')
    expect(provider).toBeChecked()
  })

  it('warns before a published profile edit is saved', async () => {
    const fetch = open('/app/businesses/biz', endpoints({ [root + 'biz/']: { ...tenant, status: 'APPROVED' } }), () => undefined)
    const form = (await screen.findByRole('button', { name: 'Save business details' })).closest('form')
    expect(form).not.toBeNull()
    fireEvent.submit(form!)
    expect(await screen.findByRole('dialog')).toHaveTextContent('temporarily hides')
    expect(screen.getByRole('button', { name: 'Go back' })).toHaveFocus()
    fireEvent.click(screen.getByRole('button', { name: 'Go back' }))
    expect(fetch.mock.calls.some(([path, init]) => path.endsWith('/profile/') && init?.method === 'PATCH')).toBe(false)
  })

  it('uses the existing session and CSRF when explicitly accepting an invitation', async () => {
    const inbox = root + 'me/invitations/'
    const invitation = { id: 'invite', tenant_name: 'Example salon', tenant_id: 'biz', role: 'MANAGER', can_accept: true, expires_at: '2026-12-02T12:00:00Z' }
    const responses = endpoints({ [inbox]: { results: [invitation], next: null } })
    const fetch = open('/app/invitations', responses, (path) => {
      if (!path.endsWith('/accept/')) return undefined
      responses[inbox] = { results: [], next: null }
      return reply(ownProfile)
    })
    expect(await screen.findByText('Example salon')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Accept' }))
    expect(await screen.findByText('Invitation accepted. The business is in your workspaces.')).toBeInTheDocument()
    expect(fetch).toHaveBeenCalledWith(inbox + 'invite/accept/', expect.objectContaining({
      method: 'POST', headers: expect.objectContaining({ 'X-CSRFToken': 'masked-test-csrf' }),
    }))
  })

  it('shows prepared invitations to the owner as waiting for approval', async () => {
    open('/app/businesses/biz', endpoints({
      [root + 'biz/invitations/']: { results: [{
        id: 'invite', masked_destination: '••••••55', role: 'EMPLOYEE',
        status: 'PENDING', delivery_status: 'AWAITING_APPROVAL',
      }], next: null },
    }), () => undefined)
    fireEvent.click(await screen.findByRole('button', { name: 'Team and invitations' }))
    expect(await screen.findByText(/Waiting for business approval/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Save invitations' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Request another SMS' })).not.toBeInTheDocument()
  })

  it('refreshes the inbox when approval is withdrawn before consent', async () => {
    const inbox = root + 'me/invitations/'
    const responses = endpoints({ [inbox]: { results: [{
      id: 'invite', tenant_name: 'Example salon', role: 'EMPLOYEE',
      can_accept: true, expires_at: '2026-12-02T12:00:00Z',
    }], next: null } })
    open('/app/invitations', responses, (path) => {
      if (!path.endsWith('/decline/')) return undefined
      responses[inbox] = { results: [], next: null }
      return reply({ error: { code: 'not_found' } }, 404)
    })
    fireEvent.click(await screen.findByRole('button', { name: 'Decline' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('This invitation is no longer available.')
    expect(screen.queryByText('Example salon')).not.toBeInTheDocument()
    expect(screen.getByText('You have no pending business invitations.')).toBeInTheDocument()
  })
})

const catalog = root + 'biz/catalog/'
const ownedOffering = {
  id: 'offering', service_id: 'service', provider_id: 'member', template_slug: null,
  provider_display_name: '', provider_membership_status: 'ACTIVE',
  definition_kind: 'CUSTOM', name: 'Detailed haircut', description: '',
  price_tomans: '20', price_unit: 'TOMAN', duration_minutes: 30,
  buffer_before_minutes: 0, buffer_after_minutes: 5, is_active: true,
  revision: '2', base_text: { name: 'Detailed haircut', name_fa: '', description: '', description_fa: '' },
  overrides: { name: null, name_fa: null, description: null, description_fa: null },
}

function servicesEndpoints(extra: Record<string, unknown> = {}) {
  return endpoints({
    [root + 'biz/']: {
      ...tenant, capabilities: [...tenant.capabilities, 'configure_services', 'view_provider_offerings',
        'override_provider_terms'],
    },
    [catalog + 'me/offerings/']: { results: [], next: null },
    [catalog + 'me/templates/?search=&scope=recommended&lang=en']: { results: [], next: null },
    [catalog + 'me/templates/?search=&scope=all&lang=en']: { results: [
      { slug: 'mens-haircut', display_name: "Men's Haircut", suggested_duration_minutes: 35, existing_offering_id: null },
    ], next: null },
    ...extra,
  })
}

describe('provider services', () => {
  it('offers the complete template list and prefills suggested duration only', async () => {
    open('/app/businesses/biz', servicesEndpoints(), () => undefined)
    fireEvent.click(await screen.findByRole('button', { name: 'My Services' }))
    expect(await screen.findByText(/Service setup is optional/)).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('Template scope'), { target: { value: 'all' } })
    fireEvent.click(await screen.findByRole('button', { name: "Men's Haircut" }))
    expect(screen.getByLabelText('Duration (minutes)')).toHaveValue(35)
    expect(screen.getByLabelText('Price (toman)')).toHaveValue('')
  })

  it('reuses the same CSRF-protected creation key when a response is lost', async () => {
    const responses = servicesEndpoints({ [root + 'biz/members/member/']: { ...ownProfile, is_provider_enabled: false } })
    const destination = catalog + 'me/offerings/custom/'
    let calls = 0
    const fetch = open('/app/businesses/biz', responses, (path, init) => {
      if (path !== destination || init?.method !== 'POST') return undefined
      calls += 1
      if (calls === 1) throw new Error('Response lost')
      responses[catalog + 'me/offerings/'] = { results: [ownedOffering], next: null }
      return reply(ownedOffering)
    })
    fireEvent.click(await screen.findByRole('button', { name: 'My Services' }))
    expect(await screen.findByText(/Your provider eligibility is disabled/)).toBeInTheDocument()
    fireEvent.click(await screen.findByRole('button', { name: 'Add custom service' }))
    fireEvent.change(screen.getByLabelText('Service name'), { target: { value: 'Detailed haircut' } })
    fireEvent.change(screen.getByLabelText('Price (toman)'), { target: { value: '۰' } })
    fireEvent.change(screen.getByLabelText('Duration (minutes)'), { target: { value: '30' } })
    fireEvent.change(screen.getByLabelText('Recovery (minutes)'), { target: { value: '5' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save new offering' }))
    expect(await screen.findByRole('alert')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Save new offering' }))
    expect(await screen.findByText('Offering saved.')).toBeInTheDocument()
    const writes = fetch.mock.calls.filter(([path]) => path === destination)
    expect(writes).toHaveLength(2)
    expect(writes[0][1]?.headers).toEqual(writes[1][1]?.headers)
    expect(writes[0][1]?.headers).toEqual(expect.objectContaining({
      'Idempotency-Key': expect.any(String), 'X-CSRFToken': 'masked-test-csrf',
    }))
    expect(JSON.parse(String(writes[1][1]?.body))).toMatchObject({ price_tomans: '0', price_unit: 'TOMAN', buffer_after_minutes: 5 })
  })

  it('preserves unsaved input after stale revision and leaves unrelated terms out of the retry', async () => {
    const detail = catalog + 'me/offerings/offering/'
    const fresh = { ...ownedOffering, price_tomans: '25', revision: '3' }
    const responses = servicesEndpoints({
      [catalog + 'me/offerings/']: { results: [ownedOffering], next: null },
      [detail]: fresh,
    })
    let calls = 0
    const fetch = open('/app/businesses/biz', responses, (path, init) => {
      if (path !== detail || init?.method !== 'PATCH') return undefined
      calls += 1
      return calls === 1 ? reply({ error: { code: 'stale_revision' } }, 412)
        : reply({ ...fresh, duration_minutes: 45, revision: '4' })
    })
    fireEvent.click(await screen.findByRole('button', { name: 'My Services' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Edit Detailed haircut' }))
    fireEvent.change(screen.getByLabelText('Duration (minutes)'), { target: { value: '45' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save offering' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Load latest values' }))
    expect(await screen.findByText(/Your unsaved inputs/)).toBeInTheDocument()
    expect(screen.getByLabelText('Duration (minutes)')).toHaveValue(45)
    expect(screen.getByLabelText('Price (toman)')).toHaveValue('25')
    fireEvent.click(screen.getByRole('button', { name: 'Save offering' }))
    expect(await screen.findByText('Changes saved.')).toBeInTheDocument()
    const writes = fetch.mock.calls.filter(([path, init]) => path === detail && init?.method === 'PATCH')
    expect(writes[1][1]?.headers).toMatchObject({ 'If-Match': '"3"' })
    expect(JSON.parse(String(writes[1][1]?.body))).toEqual({ duration_minutes: 45 })
  })

  it('shows no override controls for managers inspecting employee offerings', async () => {
    const lookup = catalog + 'providers/offerings/'
    open('/app/businesses/biz', servicesEndpoints({
      [root + 'biz/']: { ...tenant, role: 'MANAGER', capabilities: ['view_provider_offerings', 'configure_services'] },
      [lookup]: { results: [{ ...ownedOffering, provider_id: 'employee' }], next: null },
    }), () => undefined)
    fireEvent.click(await screen.findByRole('button', { name: 'Provider Services' }))
    expect(await screen.findByText(/Detailed haircut · Provider employee/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Edit price or duration/ })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Set currency' })).not.toBeInTheDocument()
  })

  it('lets the owner save only another provider’s price and duration', async () => {
    const list = catalog + 'providers/offerings/'
    const endpoint = catalog + 'providers/employee/offerings/offering/commercial-terms/'
    const employeeOffering = { ...ownedOffering, provider_id: 'employee', provider_display_name: 'Employee provider' }
    const fetch = open('/app/businesses/biz', servicesEndpoints({
      [list]: { results: [employeeOffering], next: null },
    }), (path, init) => path === endpoint && init?.method === 'PATCH'
      ? reply({ ...employeeOffering, duration_minutes: 50, revision: '3' }) : undefined)
    fireEvent.click(await screen.findByRole('button', { name: 'Provider Services' }))
    expect(screen.queryByRole('button', { name: 'Set currency' })).not.toBeInTheDocument()
    fireEvent.click(await screen.findByRole('button', { name: 'Edit price or duration for Detailed haircut' }))
    expect(await screen.findByLabelText('Duration (minutes)')).toHaveValue(30)
    expect(screen.queryByLabelText('Recovery (minutes)')).not.toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('Duration (minutes)'), { target: { value: '50' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save price and duration' }))
    expect(await screen.findByText('Changes saved.')).toBeInTheDocument()
    const [, request] = fetch.mock.calls.find(([path]) => path === endpoint)!
    expect(request?.headers).toMatchObject({ 'If-Match': '"2"', 'X-CSRFToken': 'masked-test-csrf' })
    expect(JSON.parse(String(request?.body))).toEqual({ duration_minutes: 50 })
  })

  it('loads only the chosen public provider’s offerings and switches to independent terms', async () => {
    const prefix = root + 'public/biz/providers/'
    const fetch = open('/businesses/biz/services', endpoints({
      [root + 'public/biz/?lang=en']: { name: 'Example salon' },
      [prefix + '?lang=en']: { results: [
        { id: 'provider-a', display_name: 'Provider A', biography: '', professions: [] },
        { id: 'provider-b', display_name: 'Provider B', biography: '', professions: [] },
      ], next: null },
      [prefix + 'provider-a/services/?lang=en']: { results: [ownedOffering], next: null },
      [prefix + 'provider-b/services/?lang=en']: { results: [
        { ...ownedOffering, id: 'offering-b', price_tomans: '30', duration_minutes: 40 },
      ], next: null },
    }), () => undefined)
    const first = await screen.findByRole('button', { name: 'Provider A' })
    expect(fetch.mock.calls.some(([path]) => path.includes('/services/'))).toBe(false)
    fireEvent.click(first)
    expect(await screen.findByText('20 toman')).toBeInTheDocument()
    expect(screen.getByText('30 min')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Provider B' }))
    expect(await screen.findByText('30 toman')).toBeInTheDocument()
    expect(screen.getByText('40 min')).toBeInTheDocument()
    expect(screen.queryByText('20 toman')).not.toBeInTheDocument()
  })
})

describe('localized workspaces', () => {
  it('keeps a selected upload and reloads reference labels in Persian', async () => {
    const references = {
      '/api/v1/catalog/business-categories/?lang=en': [{ slug: 'salon', display_name: 'Salon' }],
      '/api/v1/catalog/business-categories/?lang=fa': [{ slug: 'salon', display_name: 'آرایشگاه' }],
      '/api/v1/locations/countries/?lang=en': [],
    }
    const fetch = open('/app/businesses/biz', endpoints(references), () => undefined)
    const name = await screen.findByLabelText('Business name')
    fireEvent.change(name, { target: { value: 'Unsaved studio' } })
    fireEvent.click(screen.getByLabelText('Language · English'))
    fireEvent.click(screen.getByRole('button', { name: 'فارسی' }))
    expect(name).toHaveValue('Unsaved studio')
    expect(await screen.findByRole('option', { name: 'آرایشگاه' })).toHaveValue('salon')
    fireEvent.click(screen.getByRole('button', { name: 'تصاویر' }))
    const upload = screen.getByLabelText('بارگذاری تصویر') as HTMLInputElement
    const file = new File(['synthetic'], 'example.webp', { type: 'image/webp' })
    fireEvent.change(upload, { target: { files: [file] } })
    fireEvent.click(screen.getByLabelText('زبان · فارسی'))
    fireEvent.click(screen.getByRole('button', { name: 'English' }))
    expect(await screen.findByLabelText('Upload image')).toBe(upload)
    expect(upload.files?.[0]).toBe(file)
    expect(screen.getByText('example.webp')).toBeVisible()
    expect(fetch).toHaveBeenCalledWith('/api/v1/catalog/business-categories/?lang=fa', expect.objectContaining({
      headers: expect.objectContaining({ 'Accept-Language': 'fa' }),
    }))
  })

  it('preserves the original locale and key of an invitation retry', async () => {
    const path = root + 'biz/invitations/'
    const fetch = open('/app/businesses/biz', endpoints(), (url, init) => {
      if (url === path && init?.method === 'POST') throw new Error('Response lost')
      return undefined
    })
    fireEvent.click(await screen.findByRole('button', { name: 'Team and invitations' }))
    fireEvent.change(screen.getByLabelText('Employee phone numbers'), { target: { value: '+989120000123' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save invitations' }))
    await screen.findByRole('alert')
    fireEvent.click(screen.getByLabelText('Language · English'))
    fireEvent.click(screen.getByRole('button', { name: 'فارسی' }))
    fireEvent.click(await screen.findByRole('button', { name: 'ثبت دعوت‌نامه‌ها' }))
    await waitFor(() => expect(fetch.mock.calls.filter(([url, init]) => url === path && init?.method === 'POST')).toHaveLength(2))
    const [first, retry] = fetch.mock.calls.filter(([url, init]) => url === path && init?.method === 'POST')
    expect(first[1]?.body).toBe(retry[1]?.body)
    expect(retry[1]?.body).toContain('"locale":"en"')
    expect(retry[1]?.headers).toMatchObject({
      'Idempotency-Key': (first[1]?.headers as Record<string, string>)['Idempotency-Key'],
      'Accept-Language': 'fa',
    })
  })
})

describe('provider calendar and advisory times', () => {
  it.each(['en', 'fa'] as const)('opens My schedule in %s and submits the provider grid', async (locale) => {
    const path = root + 'biz/scheduling/me/'
    const policy = { mode: 'ROLLING', minimum_notice_minutes: 0, rolling_days: 14,
      fixed_start_date: null, fixed_end_date: null, slot_increment_minutes: 15,
      appointment_gap_minutes: 0, revision: '0', timezone: 'Asia/Tehran' }
    const fetch = open('/app/businesses/biz', endpoints({
      [root + 'biz/']: { ...tenant, capabilities: ['configure_schedule'] },
    }), (url, init) => {
      if (url === path + 'policy/') return reply(init?.method === 'PUT'
        ? { ...policy, slot_increment_minutes: 5, revision: '1' } : policy)
      if (url === path + 'weekly/') return reply({ intervals: [], revision: '0' })
      if (url.startsWith(path + 'overrides/')) return reply({ overrides: [], revision: '0' })
      if (url.startsWith(path + 'blocks/')) return reply({ blocks: [], revision: '0' })
    })
    if (locale === 'fa') {
      fireEvent.click(await screen.findByLabelText('Language · English'))
      fireEvent.click(screen.getByRole('button', { name: 'فارسی' }))
    }
    fireEvent.click(await screen.findByRole('button', { name: locale === 'fa' ? 'برنامهٔ من' : 'My schedule' }))
    const step = await screen.findByLabelText(locale === 'fa' ? 'گام زمان شروع (دقیقه)' : 'Start-time increment (minutes)')
    fireEvent.change(step, { target: { value: '5' } })
    fireEvent.click(screen.getByRole('button', { name: locale === 'fa' ? 'ذخیرهٔ تنظیمات نوبت‌دهی' : 'Save booking settings' }))
    await screen.findByText(locale === 'fa' ? 'تغییرات برنامه ذخیره شد.' : 'Schedule changes saved.')
    const mutation = fetch.mock.calls.find(([url, opts]) => url === path + 'policy/' && opts?.method === 'PUT')?.[1]
    expect(JSON.parse(String(mutation?.body))).toMatchObject({ slot_increment_minutes: 5 })
    expect(mutation?.headers).toMatchObject({ 'If-Match': '"0"', 'Accept-Language': locale, 'X-CSRFToken': 'masked-test-csrf' })
    expect(document.documentElement.dir).toBe(locale === 'fa' ? 'rtl' : 'ltr')
  })

  it.each(['en', 'fa'] as const)('requests advisory times for an ordered bundle in %s', async (locale) => {
    const providers = root + 'public/biz/providers/'
    const availability = root + 'biz/providers/provider-a/availability/'
    const fetch = open('/businesses/biz/services', endpoints(), (path) => {
      if (path.startsWith(root + 'public/biz/?lang=')) return reply({ name: 'Example salon' })
      if (path.startsWith(providers + '?lang=')) return reply({ results: [
        { id: 'provider-a', display_name: 'Provider A', biography: '', professions: [] },
      ] })
      if (path.startsWith(providers + 'provider-a/services/?lang=')) return reply({ results: [
        { ...ownedOffering, id: 'service-one', name: 'First service', configuration_revision: '2' },
        { ...ownedOffering, id: 'service-two', name: 'Second service', configuration_revision: '4' },
      ] })
      if (path === availability) return reply({ customer_duration_minutes: 65, starts_at: ['2030-01-05T05:30:00Z'] })
    })
    if (locale === 'fa') {
      fireEvent.click(await screen.findByLabelText('Language · English'))
      fireEvent.click(screen.getByRole('button', { name: 'فارسی' }))
    }
    fireEvent.click(await screen.findByRole('button', { name: 'Provider A' }))
    fireEvent.click(await screen.findByRole('button', { name: /Second service/ }))
    fireEvent.click(await screen.findByRole('button', { name: /First service/ }))
    fireEvent.click(screen.getByRole('button', { name: locale === 'fa' ? 'بررسی زمان‌های آزاد' : 'Check available times' }))
    const time = await screen.findByRole('button', { name: locale === 'fa' ? /۹:۰۰/ : /9:00 AM/ })
    fireEvent.click(time)
    expect(time).toHaveAttribute('aria-pressed', 'true')
    const options = fetch.mock.calls.find(([path]) => path === availability)?.[1]
    expect(options?.headers).toMatchObject({ 'Accept-Language': locale, 'X-CSRFToken': 'masked-test-csrf' })
    expect(JSON.parse(String(options?.body)).offerings).toEqual([
      { id: 'service-two', configuration_revision: '4' }, { id: 'service-one', configuration_revision: '2' },
    ])
    expect(document.documentElement.dir).toBe(locale === 'fa' ? 'rtl' : 'ltr')
  })
})
