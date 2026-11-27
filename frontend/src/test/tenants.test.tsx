import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { AppRouter } from '../app/AppRouter'

const root = '/api/v1/tenants/'
const tenant = {
  id: 'biz', name: 'Example salon', role: 'OWNER', status: 'DRAFT', mode: 'TEAM', membership_id: 'member',
  revision: 8, description: 'A business description', location: null, category_slug: 'salon',
  contact_phone: '+12025550100', public_email: '', website: '', social_links: [], moderation_note: '',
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
    const confirmation = vi.spyOn(window, 'confirm').mockReturnValue(false)
    const fetch = open('/app/businesses/biz', endpoints({ [root + 'biz/']: { ...tenant, status: 'APPROVED' } }), () => undefined)
    const form = (await screen.findByRole('button', { name: 'Save business details' })).closest('form')
    expect(form).not.toBeNull()
    fireEvent.submit(form!)
    expect(confirmation).toHaveBeenCalledWith(expect.stringContaining('temporarily hides'))
    expect(fetch.mock.calls.some(([path, init]) => path.endsWith('/profile/') && init?.method === 'PATCH')).toBe(false)
    confirmation.mockRestore()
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
})
