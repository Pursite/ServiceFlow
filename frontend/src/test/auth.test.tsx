import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, useLocation } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { AppRouter } from '../app/AppRouter'
import { authAvailability } from '../features/auth/availability'
import { anonymous, apiError, authenticated, json, mockAuth, proof, receipt, replacement } from './mockAuth'

const email = 'person@example.invalid'
const password = 'a generous checkout phrase'
const phone = '+989120000123'
const configuredPhoneAvailability = authAvailability.phoneOtpPublicEnabled

afterEach(() => { authAvailability.phoneOtpPublicEnabled = configuredPhoneAvailability })

function RoutePath() {
  const { pathname, search } = useLocation()
  return <output aria-label="Current route">{pathname + search}</output>
}

function authView(path: string) {
  return <MemoryRouter initialEntries={[path]}><AppRouter /><RoutePath /></MemoryRouter>
}

function open(path = '/login') {
  return render(authView(path))
}

async function fillEmail(user: ReturnType<typeof userEvent.setup>) {
  await user.type(screen.getByRole('textbox', { name: 'Email' }), email)
  await user.type(screen.getByLabelText('Password', { exact: true }), password)
}

async function submitSignup(user: ReturnType<typeof userEvent.setup>) {
  await screen.findByRole('heading', { name: 'Create Account' })
  await fillEmail(user)
  await user.type(screen.getByLabelText('Confirm password'), password)
  await user.click(screen.getByRole('button', { name: 'Create Account' }))
}

async function enterPhone() {
  fireEvent.click(screen.getByRole('button', { name: 'Phone OTP' }))
  fireEvent.change(screen.getByRole('textbox', { name: 'Phone number' }), { target: { value: '۰۹۱۲ ۰۰۰ ۰۱۲۳' } })
  await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Send Verification Code' })) })
}

function digits() {
  return within(screen.getByRole('group', { name: 'Six-digit verification code' })).getAllByRole<HTMLInputElement>('textbox')
}

function pasteCode(value = '012345', index = 0) {
  fireEvent.paste(digits()[index], { clipboardData: { getData: () => value } })
}

describe('email and session routes', () => {
  const workspaceId = 'cf2c09f0-0bda-44a9-9d27-b95c21fd4528'
  const workspace = '/app/businesses/' + workspaceId
  it.each([
    ['/app?section=settings', 'Settings'],
    [workspace + '?section=wallet', 'Synthetic business'],
  ])('returns to %s after sign-in and keeps the workspace access check', async (destination, heading) => {
    const api = mockAuth()
    api.reply('login/email', () => {
      api.setSession(authenticated)
      return json(200, authenticated)
    })
    const fetch = vi.mocked(globalThis.fetch)
    const auth = fetch.getMockImplementation()!
    const tenantPath = '/api/v1/tenants/' + workspaceId + '/'
    fetch.mockImplementation(async (input, init) => {
      if (input === tenantPath) return json(200, { id: workspaceId, name: 'Synthetic business', status: 'APPROVED',
        role: 'MANAGER', capabilities: [], membership_id: 'member' })
      if (input === tenantPath + 'members/member/') return json(200, { id: 'member' })
      return auth(input, init)
    })
    const user = userEvent.setup()
    open(destination)
    await screen.findByRole('heading', { name: 'Sign In' }, { timeout: 3000 })
    expect(screen.getByLabelText('Current route').textContent).toBe('/login?' + new URLSearchParams({ returnTo: destination }))
    await fillEmail(user)
    await user.click(screen.getByRole('button', { name: 'Sign In' }))
    expect(await screen.findByRole('heading', { name: heading }, { timeout: 3000 })).toBeVisible()
    expect(screen.getByLabelText('Current route').textContent).toBe(destination)
    if (destination.startsWith(workspace)) {
      expect(screen.getByRole('button', { name: 'Business details' })).toHaveAttribute('aria-pressed', 'true')
      expect(fetch.mock.calls.some(([url]) => String(url).includes('/wallet'))).toBe(false)
    }
  })

  it('signs in with the real contract, rotates the token and waits for session confirmation', async () => {
    const api = mockAuth()
    const confirmation = Promise.withResolvers<Response>()
    api.reply('login/email', () => {
      api.reply('session', () => confirmation.promise)
      return json(200, authenticated)
    })
    const user = userEvent.setup()
    open()
    await screen.findByRole('heading', { name: 'Sign In' })
    await fillEmail(user)
    await user.click(screen.getByRole('button', { name: 'Show password' }))
    expect(screen.getByLabelText('Password', { exact: true })).toHaveAttribute('type', 'text')
    await user.click(screen.getByRole('button', { name: 'Hide password' }))
    await user.click(screen.getByRole('button', { name: 'Sign In' }))
    expect(api.calls.map(({ path }) => path)).toEqual(['session', 'csrf', 'login/email', 'csrf', 'session'])
    const [request] = api.operations('login/email')
    expect(request.body).toEqual({ email, password })
    expect(request.init).toMatchObject({ credentials: 'include', headers: { 'X-CSRFToken': 'masked-1' } })
    expect(screen.getByLabelText('Current route')).toHaveTextContent('/login')
    expect(screen.getByRole('button', { name: 'Signing In…' })).toBeDisabled()
    confirmation.resolve(json(200, authenticated))
    expect(await screen.findByRole('heading', { name: 'Complete Your Profile' })).toBeVisible()
    expect(screen.getByLabelText('Current route')).toHaveTextContent('/app')
  })

  it('focuses the email for missing input and gives a generic invalid-credentials message', async () => {
    const api = mockAuth()
    api.reply('login/email', apiError(400, 'invalid_credentials'))
    const user = userEvent.setup()
    open()
    await user.click(await screen.findByRole('button', { name: 'Sign In' }))
    const address = screen.getByRole('textbox', { name: 'Email' })
    expect(address).toHaveFocus()
    expect(address).toHaveAccessibleDescription('Enter your email address.')
    expect(api.operations('login/email')).toHaveLength(0)
    await fillEmail(user)
    await user.click(screen.getByRole('button', { name: 'Sign In' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('The email or password is incorrect.')
    expect(screen.getByLabelText('Current route')).toHaveTextContent('/login')
  })

  it('confirms the session and opens the app after password signup', async () => {
    const api = mockAuth()
    api.reply('register/email', () => {
      api.setSession(authenticated)
      return json(201, authenticated)
    })
    const user = userEvent.setup()
    open('/signup')
    await submitSignup(user)
    expect(await screen.findByRole('heading', { name: 'Complete Your Profile' })).toBeVisible()
    expect(api.operations('register/email')[0].body).toEqual({ email, password, confirm_password: password })
    expect(api.operations('email/verify')).toHaveLength(0)
    expect(screen.getByLabelText('Current route')).toHaveTextContent('/app')
  })

  it('validates weak and mismatched passwords and maps backend validation and safe conflicts', async () => {
    const api = mockAuth()
    api.reply('register/email', apiError(400, 'weak_password'))
    api.reply('register/email', apiError(409, 'identity_conflict'))
    const user = userEvent.setup()
    open('/signup')
    await user.type(await screen.findByRole('textbox', { name: 'Email' }), email)
    const first = screen.getByLabelText('Password', { exact: true })
    const second = screen.getByLabelText('Confirm password')
    await user.type(first, 'short')
    await user.type(second, 'different')
    await user.click(screen.getByRole('button', { name: 'Create Account' }))
    expect(first).toHaveFocus()
    expect(first).toHaveAccessibleDescription('Password must be at least 15 characters.')
    expect(second).toHaveAccessibleDescription('Passwords do not match.')
    expect(api.operations('register/email')).toHaveLength(0)
    fireEvent.change(first, { target: { value: password } })
    fireEvent.change(second, { target: { value: password } })
    await user.click(screen.getByRole('button', { name: 'Create Account' }))
    expect(await screen.findByText(/Choose a stronger password/)).toBeVisible()
    await user.click(screen.getByRole('button', { name: 'Create Account' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('This contact could not be used.')
  })

  it('redirects anonymous visits to the protected route and restores a session on refresh', async () => {
    const api = mockAuth()
    const view = open('/app')
    expect(await screen.findByRole('heading', { name: 'Sign In' })).toBeVisible()
    expect(screen.getByLabelText('Current route')).toHaveTextContent('/login')
    view.unmount()

    api.setSession({ state: 'authenticated', profile_complete: true })
    api.reply('logout', () => {
      api.setSession(anonymous)
      return json(204, undefined)
    })
    const user = userEvent.setup()
    open('/app')
    expect(await screen.findByRole('heading', { name: 'Your next appointment starts here.' })).toBeVisible()
    await user.click(screen.getByRole('button', { name: 'Sign Out' }))
    expect(await screen.findByRole('heading', { name: 'Sign In' })).toBeVisible()
    expect(api.calls.map(({ path }) => path)).toEqual(['session', 'session', 'csrf', 'logout', 'csrf', 'session'])
  })

  it('allows recovery from a temporary session failure without rendering protected content', async () => {
    const api = mockAuth()
    api.reply('session', apiError(503, 'security_unavailable'))
    api.setSession(authenticated)
    const user = userEvent.setup()
    open('/app')
    expect(await screen.findByRole('alert')).toHaveTextContent('Authentication is temporarily unavailable.')
    expect(screen.queryByRole('button', { name: 'Sign Out' })).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Try Again' }))
    expect(await screen.findByRole('heading', { name: 'Complete Your Profile' })).toBeVisible()
  })
})

describe('signup with a conflicting browser session', () => {
  it('redirects a full public session away from signup', async () => {
    const api = mockAuth()
    api.setSession(authenticated)
    open('/signup')
    expect(await screen.findByRole('heading', { name: 'Complete Your Profile' })).toBeVisible()
    expect(screen.getByLabelText('Current route')).toHaveTextContent('/app')
    expect(api.calls.map(({ path }) => path)).toEqual(['session'])
  })

  it('redirects without logging out if the forbidden response is followed by a full session', async () => {
    const api = mockAuth()
    api.reply('register/email', () => {
      api.setSession(authenticated)
      return apiError(403, 'forbidden')
    })
    const user = userEvent.setup()
    open('/signup')
    await submitSignup(user)
    expect(await screen.findByRole('heading', { name: 'Complete Your Profile' })).toBeVisible()
    expect(screen.getByLabelText('Current route')).toHaveTextContent('/app')
    expect(api.calls.map(({ path }) => path)).toEqual(['session', 'csrf', 'register/email', 'session'])
  })

  it.each(['missing assurance', 'staff'] as const)('recovers from a %s conflict only on explicit activation', async (kind) => {
    const api = mockAuth()
    const privateDetail = 'fixture-only ' + kind + ' session details'
    api.reply('register/email', json(403, { error: { code: 'forbidden', message: privateDetail } }))
    api.reply('register/email', () => {
      api.setSession(authenticated)
      return json(201, authenticated)
    })
    const logout = Promise.withResolvers<Response>()
    api.reply('logout', () => logout.promise)
    const user = userEvent.setup()
    open('/signup')
    await submitSignup(user)

    const startFresh = await screen.findByRole('button', { name: 'Start Fresh Session' })
    expect(startFresh).toHaveAccessibleDescription(/may sign you out of another ServiceFlow or Django session on this host/)
    expect(screen.queryByText(privateDetail)).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Phone OTP' })).toHaveAttribute('aria-disabled', 'true')
    expect(screen.getByLabelText('Password', { exact: true })).toHaveValue('')
    expect(screen.getByLabelText('Confirm password')).toHaveValue('')
    expect(api.calls.map(({ path }) => path)).toEqual(['session', 'csrf', 'register/email', 'session'])
    const form = screen.getByLabelText('Password', { exact: true }).closest('form')!
    fireEvent.submit(form)
    expect(api.operations('logout')).toHaveLength(0)
    expect(api.operations('register/email')).toHaveLength(1)

    await user.click(startFresh)
    expect(screen.getByRole('button', { name: 'Starting Fresh Session…' })).toBeDisabled()
    expect(api.operations('logout')[0].init).toMatchObject({
      method: 'POST', credentials: 'include', headers: { 'X-CSRFToken': 'masked-2' },
    })
    logout.resolve(json(204, undefined))
    expect(await screen.findByText('Fresh session started. Enter your password and submit again.')).toBeVisible()
    expect(api.calls.map(({ path }) => path)).toEqual([
      'session', 'csrf', 'register/email', 'session', 'csrf', 'logout', 'csrf', 'session',
    ])
    expect(api.operations('register/email')).toHaveLength(1)
    expect(screen.getByRole('textbox', { name: 'Email' })).toHaveValue(email)
    await user.type(screen.getByLabelText('Password', { exact: true }), password)
    await user.type(screen.getByLabelText('Confirm password'), password)
    await user.click(screen.getByRole('button', { name: 'Create Account' }))
    expect(await screen.findByRole('heading', { name: 'Complete Your Profile' })).toBeVisible()
    expect(api.operations('register/email')[1].init).toMatchObject({ headers: { 'X-CSRFToken': 'masked-3' } })
  })

  it.each(['logout', 'csrf', 'session'] as const)('keeps registration blocked if fresh-session %s fails', async (step) => {
    const api = mockAuth()
    api.reply('register/email', apiError(403, 'forbidden'))
    api.reply('logout', () => {
      if (step === 'logout') return apiError(503, 'security_unavailable')
      api.reply(step, apiError(503, 'security_unavailable'))
      return json(204, undefined)
    })
    const user = userEvent.setup()
    open('/signup')
    await submitSignup(user)
    await user.click(await screen.findByRole('button', { name: 'Start Fresh Session' }))
    expect(await screen.findByText('Authentication is temporarily unavailable. Please try again shortly.')).toBeVisible()
    expect(screen.getByRole('button', { name: 'Start Fresh Session' })).toBeEnabled()
    expect(screen.queryByRole('button', { name: 'Create Account' })).not.toBeInTheDocument()
    expect(api.operations('register/email')).toHaveLength(1)
    expect(api.operations('logout')).toHaveLength(1)
  })

  it('does not infer a conflict after a failed session recheck', async () => {
    const api = mockAuth()
    api.reply('register/email', () => {
      api.reply('session', apiError(503, 'security_unavailable'))
      return apiError(403, 'forbidden')
    })
    const user = userEvent.setup()
    open('/signup')
    await submitSignup(user)
    expect(await screen.findByRole('alert')).toHaveTextContent('This action is unavailable in your current session.')
    expect(screen.queryByRole('button', { name: 'Start Fresh Session' })).not.toBeInTheDocument()
    expect(api.calls.map(({ path }) => path)).toEqual(['session', 'csrf', 'register/email', 'session'])
  })

  it('distinguishes a CSRF rejection and waits for a manual retry', async () => {
    const api = mockAuth()
    api.reply('register/email', apiError(403, 'csrf_failed'))
    api.reply('register/email', () => {
      api.setSession(authenticated)
      return json(201, authenticated)
    })
    const user = userEvent.setup()
    open('/signup')
    await submitSignup(user)
    expect(await screen.findByRole('alert')).toHaveTextContent('The request could not be verified.')
    expect(screen.queryByRole('button', { name: 'Start Fresh Session' })).not.toBeInTheDocument()
    expect(api.calls.map(({ path }) => path)).toEqual(['session', 'csrf', 'register/email'])
    await user.click(screen.getByRole('button', { name: 'Create Account' }))
    expect(await screen.findByRole('heading', { name: 'Complete Your Profile' })).toBeVisible()
    expect(api.operations('register/email')[1].init).toMatchObject({ headers: { 'X-CSRFToken': 'masked-2' } })
  })
})

describe('phone verification and resend', () => {
  beforeEach(() => { authAvailability.phoneOtpPublicEnabled = true })

  it('exposes keyboard controls and preserves a leading zero through phone-first sign-up', async () => {
    const api = mockAuth()
    api.reply('phone/start', json(202, receipt))
    api.reply('phone/verify', () => {
      api.setSession(authenticated)
      return json(200, authenticated)
    })
    const user = userEvent.setup()
    open('/signup')
    await screen.findByRole('heading', { name: 'Create Account' })
    await enterPhone()
    expect(await screen.findByRole('heading', { name: 'Verify Your Phone' })).toBeVisible()
    expect(screen.getByText('+98 ••••••0123')).toBeVisible()
    expect(api.operations('phone/start')[0].body).toEqual({ phone_number: phone, locale: 'en' })
    expect(digits()[0]).toHaveFocus()
    expect(digits()[0]).toHaveAttribute('autocomplete', 'one-time-code')
    await user.keyboard('01{Backspace}')
    expect(digits()[1]).toHaveFocus()
    expect(digits()[1]).toHaveValue('')
    await user.keyboard('{End}{ArrowLeft}')
    expect(digits()[4]).toHaveFocus()
    pasteCode('012345', 4)
    await user.click(screen.getByRole('button', { name: 'Verify Code' }))
    expect(await screen.findByRole('heading', { name: 'Complete Your Profile' })).toBeVisible()
    expect(api.operations('phone/verify')[0].body).toEqual({ phone_number: phone, flow_id: receipt.flow_id, challenge_id: receipt.challenge_id, code: '012345' })
  })

  it('keeps the same design for incorrect OTP and preserves digits until a resend returns 202', async () => {
    vi.useFakeTimers()
    const api = mockAuth()
    api.reply('phone/start', json(202, receipt))
    api.reply('phone/verify', apiError(400, 'invalid_otp'))
    const accepted = Promise.withResolvers<Response>()
    api.reply('phone/resend', () => accepted.promise)
    open()
    await act(async () => {})
    const card = screen.getByRole('region', { name: 'Sign In' })
    await enterPhone()
    pasteCode('098765')
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Verify Code' })) })
    const alert = screen.getByRole('alert')
    expect(alert).toHaveTextContent('Incorrect verification code. Please try again.')
    expect(digits()[0]).toHaveAttribute('aria-invalid', 'true')
    expect(screen.getByRole('region', { name: 'Verify Your Phone' })).toBe(card)
    expect(screen.getByRole('button', { name: 'Resend Code in 01:00' })).toBeDisabled()

    await act(async () => { await vi.advanceTimersByTimeAsync(59_000) })
    expect(screen.getByRole('button', { name: 'Resend Code in 00:01' })).toBeDisabled()
    await act(async () => { await vi.advanceTimersByTimeAsync(1_000) })
    const resend = screen.getByRole('button', { name: 'Resend Code' })
    await act(async () => { fireEvent.click(resend); fireEvent.click(resend) })
    expect(api.operations('phone/resend')).toHaveLength(1)
    expect(digits().map((input) => input.value)).toEqual(['0', '9', '8', '7', '6', '5'])
    expect(alert).toBeVisible()
    expect(api.operations('phone/resend')[0].body).toEqual({
      phone_number: phone, flow_id: receipt.flow_id, challenge_id: receipt.challenge_id,
    })

    await act(async () => { accepted.resolve(json(202, replacement)) })
    expect(digits().map((input) => input.value)).toEqual(['', '', '', '', '', ''])
    expect(digits()[0]).toHaveFocus()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    expect(screen.getByText('A new code has been requested.')).toBeVisible()
    expect(screen.getByRole('button', { name: 'Resend Code in 01:00' })).toBeDisabled()

    api.reply('phone/verify', apiError(400, 'invalid_otp'))
    pasteCode()
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Verify Code' })) })
    expect(api.operations('phone/verify')[1].body).toMatchObject({
      flow_id: receipt.flow_id, challenge_id: replacement.challenge_id,
    })
  })

  it('honors Retry-After on failed resend and uses the original identifiers after failure', async () => {
    vi.useFakeTimers()
    const api = mockAuth()
    api.reply('phone/start', json(202, receipt))
    api.reply('phone/resend', apiError(429, 'rate_limited', { 'Retry-After': '25' }))
    api.reply('phone/resend', json(202, replacement))
    open()
    await act(async () => {})
    await enterPhone()
    pasteCode()

    await act(async () => { await vi.advanceTimersByTimeAsync(60_000) })
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Resend Code' })) })
    expect(screen.getByRole('alert')).toHaveTextContent('Too many requests.')
    expect(digits().map((input) => input.value)).toEqual(['0', '1', '2', '3', '4', '5'])
    expect(screen.getByRole('button', { name: 'Resend Code in 00:25' })).toBeDisabled()

    await act(async () => { await vi.advanceTimersByTimeAsync(25_000) })
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Resend Code' })) })
    expect(api.operations('phone/resend')[1].body).toEqual(api.operations('phone/resend')[0].body)
    expect(screen.getByText('A new code has been requested.')).toBeVisible()
  })

  it('shows expiry and allows restarting an invalid flow', async () => {
    vi.useFakeTimers()
    const api = mockAuth()
    api.reply('phone/start', json(202, { ...receipt, expires_in: 3 }))
    api.reply('phone/resend', apiError(400, 'invalid_flow'))
    open()
    await act(async () => {})
    await enterPhone()
    await act(async () => { await vi.advanceTimersByTimeAsync(3_000) })
    expect(screen.getByRole('alert')).toHaveTextContent('This verification code has expired.')
    expect(screen.getByRole('button', { name: 'Verify Code' })).toBeDisabled()
    await act(async () => { await vi.advanceTimersByTimeAsync(57_000) })
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Resend Code' })) })
    expect(screen.getByRole('alert')).toHaveTextContent('This verification session has ended.')
    fireEvent.click(screen.getByRole('button', { name: 'Start Again' }))
    expect(screen.getByRole('heading', { name: 'Sign In with Phone' })).toBeVisible()
    expect(screen.getByRole('textbox', { name: 'Phone number' })).toHaveValue(phone)
  })

  it('stays on the phone form for invalid receipts and network failures', async () => {
    const api = mockAuth()
    api.reply('phone/start', json(202, { challenge_id: receipt.challenge_id }))
    api.reply('phone/start', () => { throw new TypeError('Connection failed') })
    open()
    await screen.findByRole('heading', { name: 'Sign In' })
    await enterPhone()
    expect(screen.getByRole('alert')).toHaveTextContent('Something went wrong.')
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Send Verification Code' })) })
    expect(screen.getByRole('alert')).toHaveTextContent('Could not connect to ServiceFlow.')
    expect(screen.getByRole('heading', { name: 'Sign In with Phone' })).toBeVisible()
  })
})

describe('unavailable public phone OTP', () => {
  beforeEach(() => { authAvailability.phoneOtpPublicEnabled = false })

  it('shows a hover tooltip, supports Escape, and keeps the email method selected', async () => {
    const api = mockAuth()
    const user = userEvent.setup()
    open()
    const phoneMethod = await screen.findByRole('button', { name: 'Phone OTP' })
    expect(phoneMethod).toHaveAttribute('aria-disabled', 'true')
    expect(phoneMethod).toHaveAccessibleDescription('Currently unavailable')
    expect(screen.queryByRole('tooltip')).not.toBeInTheDocument()
    await user.hover(phoneMethod)
    expect(screen.getByRole('tooltip')).toHaveTextContent(/^Currently unavailable$/)
    await user.keyboard('{Escape}')
    expect(screen.queryByRole('tooltip')).not.toBeInTheDocument()
    await user.unhover(phoneMethod)
    await user.click(phoneMethod)
    expect(screen.getByRole('button', { name: 'Email & Password' })).toHaveAttribute('aria-pressed', 'true')
    expect(screen.getByRole('heading', { name: 'Sign In' })).toBeVisible()
    expect(api.calls.map(({ path }) => path)).toEqual(['session'])
  })

  it.each([
    { path: '/signup', phoneLabel: 'Phone OTP', heading: 'Create Account' },
    { path: '/forgot-password', phoneLabel: 'Recover with Phone', heading: 'Forgot Password?' },
  ])('announces unavailability on keyboard focus without submitting $path', async ({ path, phoneLabel, heading }) => {
    const api = mockAuth()
    const user = userEvent.setup()
    open(path)
    const phoneMethod = await screen.findByRole('button', { name: phoneLabel })
    const emailLabel = path === '/signup' ? 'Email' : 'Recover with Email'
    await waitFor(() => expect(screen.getByRole('button', { name: emailLabel })).not.toHaveAttribute('aria-disabled'))
    const emailMethod = screen.getByRole('button', { name: emailLabel })
    emailMethod.focus()
    await user.tab()
    expect(phoneMethod).toHaveFocus()
    expect(screen.getByRole('tooltip')).toHaveTextContent(/^Currently unavailable$/)
    await user.keyboard('{Enter} ')
    expect(screen.getByRole('button', { name: path === '/signup' ? 'Email' : 'Recover with Email' })).toHaveAttribute('aria-pressed', 'true')
    expect(screen.getByRole('heading', { name: heading })).toBeVisible()
    expect(screen.queryByRole('textbox', { name: 'Phone number' })).not.toBeInTheDocument()
    expect(api.calls.map(({ path }) => path)).toEqual(path === '/signup' ? ['session'] : ['session', 'password/recovery/options'])
  })

  it('removes an existing phone verification form when availability changes', async () => {
    authAvailability.phoneOtpPublicEnabled = true
    const api = mockAuth()
    api.reply('phone/start', json(202, receipt))
    const view = open()
    await screen.findByRole('button', { name: 'Phone OTP' })
    await enterPhone()
    expect(screen.getByRole('heading', { name: 'Verify Your Phone' })).toBeVisible()
    authAvailability.phoneOtpPublicEnabled = false
    view.rerender(authView('/login'))
    expect(screen.getByRole('heading', { name: 'Sign In' })).toBeVisible()
    expect(screen.queryByRole('button', { name: 'Verify Code' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Resend Code/ })).not.toBeInTheDocument()
    expect(api.calls.map(({ path }) => path)).toEqual(['session', 'csrf', 'phone/start'])
  })
})

describe('password recovery', () => {
  it.each(['email', 'sms'] as const)('resets a password over %s and returns to login', async (channel) => {
    authAvailability.phoneOtpPublicEnabled = false
    const api = mockAuth()
    api.reply('password/recovery/options', json(200, { email_available: true, phone_available: true }))
    api.reply('password/recovery/start', json(202, receipt))
    api.reply('password/recovery/verify', json(200, proof))
    api.reply('password/recovery/complete', json(204, undefined))
    const user = userEvent.setup()
    open()
    await user.click(await screen.findByRole('link', { name: 'Forgot Password?' }))
    const contact = channel === 'email' ? { channel, email } : { channel, phone_number: phone }
    if (channel === 'email') {
      await user.type(await screen.findByRole('textbox', { name: 'Email' }), email)
    } else {
      await waitFor(() => expect(screen.getByRole('button', { name: 'Recover with Phone' })).not.toHaveAttribute('aria-disabled', 'true'))
      await user.click(screen.getByRole('button', { name: 'Recover with Phone' }))
      await user.type(screen.getByRole('textbox', { name: 'Phone number' }), phone)
    }
    await user.click(screen.getByRole('button', { name: 'Send Verification Code' }))
    expect(await screen.findByRole('heading', { name: 'Verify Your Recovery Code' })).toBeVisible()
    expect(screen.queryByLabelText('New password')).not.toBeInTheDocument()
    expect(api.operations('password/recovery/start')[0].body).toEqual({ ...contact, locale: 'en' })
    pasteCode()
    await user.click(screen.getByRole('button', { name: 'Verify Code' }))
    await user.type(await screen.findByLabelText('New password'), password)
    await user.type(screen.getByLabelText('Confirm password'), password)
    await user.click(screen.getByRole('button', { name: 'Reset Password' }))
    expect(await screen.findByRole('heading', { name: 'Sign In' })).toBeVisible()
    expect(api.operations('password/recovery/verify')[0].body).toEqual({
      ...contact, flow_id: receipt.flow_id, challenge_id: receipt.challenge_id, code: '012345',
    })
    expect(api.operations('password/recovery/complete')[0].body).toEqual({
      channel, flow_id: receipt.flow_id, proof: proof.proof, new_password: password, confirm_password: password,
    })
    expect(screen.getByLabelText('Current route')).toHaveTextContent('/login')
  })
})

describe('account security', () => {
  it('edits email with a password and allows separate optional mailbox verification', async () => {
    const api = mockAuth()
    api.setSession(authenticated)
    const profile = {
      email, phone_number: null, has_verified_email: true, has_verified_phone: false, has_usable_password: true,
    }
    const changed = { ...profile, email: 'changed@example.invalid', has_verified_email: false }
    api.reply('me', json(200, profile))
    api.reply('me/email/change', json(200, changed))
    api.reply('me/email/ownership/start', json(202, receipt))
    api.reply('me/email/ownership/verify', json(200, { ...changed, has_verified_email: true }))
    const user = userEvent.setup()
    open('/app')
    await user.click(await screen.findByRole('link', { name: 'Settings' }))
    await user.click(await screen.findByRole('button', { name: 'Account Security' }))
    await user.click(await screen.findByRole('button', { name: 'Edit Email' }))
    await user.clear(screen.getByRole('textbox', { name: 'New email' }))
    await user.type(screen.getByRole('textbox', { name: 'New email' }), changed.email)
    await user.type(screen.getByLabelText('Current password'), password)
    await user.click(screen.getByRole('button', { name: 'Save Email' }))
    expect(await screen.findByText('Email saved.')).toBeVisible()
    expect(api.operations('me/email/change')[0].body).toEqual({ email: changed.email, current_password: password })
    expect(api.operations('me/email/ownership/start')).toHaveLength(0)

    await user.click(screen.getByRole('button', { name: 'Verify Email for Recovery' }))
    await user.type(screen.getByLabelText('Current password'), password)
    await user.click(screen.getByRole('button', { name: 'Send Verification Code' }))
    expect(await screen.findByRole('heading', { name: 'Verify Your Email' })).toBeVisible()
    pasteCode()
    await user.click(screen.getByRole('button', { name: 'Verify Email' }))
    expect(await screen.findByText('Email verified for password recovery.')).toBeVisible()
    expect(api.operations('me/email/ownership/start')[0].body).toEqual({ current_password: password, locale: 'en' })
    expect(api.operations('me/email/ownership/verify')[0].body).toEqual({ challenge_id: receipt.challenge_id, code: '012345' })
  })
})

it('changes the authenticated password with the three password fields only', async () => {
  const api = mockAuth()
  api.setSession(authenticated)
  const profile = {
    email, phone_number: null, has_verified_email: false, has_verified_phone: false, has_usable_password: true,
  }
  api.reply('me', json(200, profile))
  api.reply('me', json(200, profile))
  api.reply('me/password/change', json(204, undefined))
  const user = userEvent.setup()
  open('/app')
  await user.click(await screen.findByRole('link', { name: 'Settings' }))
  await user.click(await screen.findByRole('button', { name: 'Account Security' }))
  await user.click(await screen.findByRole('button', { name: 'Change Password' }))
  const newPassword = 'another sufficiently strong phrase'
  await user.type(screen.getByLabelText('Current password'), password)
  await user.type(screen.getByLabelText('New password'), newPassword)
  await user.type(screen.getByLabelText('Confirm password'), newPassword)
  await user.click(screen.getByRole('button', { name: 'Change Password' }))
  expect(await screen.findByText('Password saved.')).toBeVisible()
  expect(api.operations('me/password/change')[0].body).toEqual({
    current_password: password, new_password: newPassword, confirm_password: newPassword,
  })
  expect(api.operations('me')).toHaveLength(2)
  expect(api.operations('me/email/ownership/start')).toHaveLength(0)
  expect(api.operations('me/reauth/phone/start')).toHaveLength(0)
})

describe('application language', () => {
  it('switches a fresh Persian sign-in form without resetting its values or route', async () => {
    const { applyLanguage, language } = await import('../i18n')
    const { getPreference } = await import('../i18n/language')
    const api = mockAuth()
    applyLanguage(getPreference())
    const user = userEvent.setup()
    open()
    await screen.findByRole('heading', { name: 'ورود' })
    expect(document.documentElement).toHaveAttribute('lang', 'fa')
    expect(document.documentElement).toHaveAttribute('dir', 'rtl')
    const address = screen.getByLabelText('ایمیل', { exact: true })
    const secret = screen.getByLabelText('گذرواژه', { exact: true })
    await user.type(address, email)
    await user.type(secret, password)
    expect(address).toHaveAttribute('dir', 'ltr')
    expect(secret).toHaveAttribute('dir', 'ltr')
    const selector = screen.getByLabelText('زبان · فارسی')
    await user.click(selector)
    await user.click(screen.getByRole('button', { name: 'English' }))
    expect(selector).toHaveFocus()
    expect(await screen.findByRole('heading', { name: 'Sign In' })).toBeVisible()
    expect(address).toHaveValue(email)
    expect(secret).toHaveValue(password)
    expect(document.documentElement).toHaveAttribute('dir', 'ltr')
    expect(getPreference()).toBe('en')
    expect(language()).toBe('en')
    expect(screen.getByLabelText('Current route')).toHaveTextContent('/login')
    expect(api.calls.map(({ path }) => path)).toEqual(['session'])
  })

  it('dismisses the disclosure with Escape or an outside click', async () => {
    mockAuth()
    const user = userEvent.setup()
    open('/signup')
    const heading = await screen.findByRole('heading', { name: 'Create Account' })
    const trigger = screen.getByLabelText('Language · English')
    await user.click(trigger)
    expect(trigger.closest('details')).toHaveAttribute('open')
    await user.tab()
    expect(screen.getByRole('button', { name: 'فارسی' })).toHaveFocus()
    await user.keyboard('{Escape}')
    expect(trigger).toHaveFocus()
    expect(trigger.closest('details')).not.toHaveAttribute('open')
    await user.click(trigger)
    await user.click(heading)
    expect(trigger.closest('details')).not.toHaveAttribute('open')
  })

  it('keeps previously displayed field and notification feedback localized after switching', async () => {
    mockAuth()
    const user = userEvent.setup()
    open()
    await user.click(await screen.findByRole('button', { name: 'Sign In' }))
    expect(screen.getByText('Enter your email address.')).toBeVisible()
    await user.click(screen.getByLabelText('Language · English'))
    await user.click(screen.getByRole('button', { name: 'فارسی' }))
    expect(screen.getByText('نشانی ایمیل خود را وارد کنید.')).toBeVisible()
    expect(screen.getByLabelText('ایمیل', { exact: true })).toHaveAttribute('aria-invalid', 'true')
  })
})
