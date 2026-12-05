import { useCallback, useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import { Link, Navigate, Outlet, Route, Routes, useNavigate, useParams } from 'react-router'
import { useTranslation } from 'react-i18next'
import { LanguageSwitcher } from '../../i18n/LanguageSwitcher'
import { formatDateTime } from '../../i18n/format'
import { useSession } from '../auth/hooks/session-context'
import { authDestination } from '../../app/return-path'
import { api, endpoint, message, routeRole, t, workspace } from './api'
import type { Role, Session } from './api'
import { Dashboard, Directory, DirectoryDetail, Performance } from './management'
import { TicketQueue, TicketWorkspace } from './ticket-workspace'
import { useRefresh } from './useRefresh'
import './backoffice.css'

const ownerLinks = ['tickets', 'customers', 'tenants', 'bookings', 'payments', 'wallets', 'support-members', 'performance'] as const
const supportLinks = ['tickets', 'performance'] as const

function SignIn({ role }: { role: Role }) {
  const { session } = useSession()
  const navigate = useNavigate()
  const [challenge, setChallenge] = useState<string>()
  const [pending, setPending] = useState(false)
  const [error, setError] = useState('')
  const privileged = role === 'SITE_OWNER'
  const root = endpoint(role)
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (pending) return
    const form = event.currentTarget
    const values = new FormData(form)
    const password = String(values.get('password') ?? '')
    const code = String(values.get('code') ?? '')
    setPending(true)
    setError('')
    try {
      if (privileged) {
        await api.tenantRequest(root + 'session/login/', {
          method: 'POST', body: { username: values.get('username'), password, code },
        })
      } else if (challenge) {
        await api.tenantRequest(root + 'session/verify/', {
          method: 'POST', body: { challenge_id: challenge, code },
        })
      } else {
        const response = await api.tenantRequest<{ challenge_id: string }>(root + 'session/start/', {
          method: 'POST', body: { password },
        })
        setChallenge(response.challenge_id)
        return
      }
      navigate(workspace(role), { replace: true })
    } catch (failure) {
      setError(message(failure))
    } finally {
      form.reset()
      setPending(false)
    }
  }
  return <main className="backoffice-signin">
    <LanguageSwitcher />
    <h1>{t(privileged ? 'owner_signin' : 'support_signin')}</h1>
    {!privileged && session?.state !== 'authenticated'
      ? <Link to={authDestination('/login', '/backoffice/support/sign-in')}>{t('public_signin')}</Link>
      : <form onSubmit={event => void submit(event)}>
          {privileged && <label>{t('username')}<input name="username" required autoComplete="username" maxLength={150} /></label>}
          {!challenge && <label>{t('password')}<input name="password" type="password" required autoComplete="current-password" maxLength={128} /></label>}
          {(privileged || challenge) && <label>{t(privileged ? 'authenticator_code' : 'email_code')}
            <input name="code" required inputMode="numeric" autoComplete="one-time-code" pattern="[0-9]{6}" maxLength={6} dir="ltr" />
          </label>}
          {privileged && <p>{t('code_hint')}</p>}
          {challenge && <p>{t('email_hint')}</p>}
          <button disabled={pending}>{t(challenge || privileged ? 'sign_in' : 'send_code')}</button>
          {challenge && <button type="button" disabled={pending} onClick={() => { setChallenge(undefined); setError('') }}>{t('start_again')}</button>}
        </form>}
    {error && <p role="alert">{error}</p>}
    <Link to="/backoffice/">{t('choose_workspace')}</Link>
  </main>
}

function SecureLayout({ role }: { role: Role }) {
  const navigate = useNavigate()
  const { session: publicSession } = useSession()
  const [leaving, setLeaving] = useState(false)
  const [logoutError, setLogoutError] = useState('')
  const root = workspace(role)
  const denied = useCallback(() => {
    api.clearCsrf()
    navigate(root + '/sign-in/', { replace: true })
  }, [navigate, root])
  const load = useCallback((signal: AbortSignal) => api.tenantRequest<Session>(endpoint(role) + 'session/', { signal }), [role])
  const access = useRefresh(load, denied)
  const session = access.data
  useEffect(() => {
    if (role === 'PLATFORM_SUPPORT' && publicSession?.state === 'anonymous') denied()
  }, [publicSession?.state, role, denied])
  useEffect(() => {
    if (!session) return
    const timeout = window.setTimeout(denied, Math.min(15 * 60_000, Math.max(0, Date.parse(session.expires_at) - Date.now())))
    return () => window.clearTimeout(timeout)
  }, [session, denied])
  async function logout() {
    setLeaving(true)
    setLogoutError('')
    try {
      await api.tenantRequest(endpoint(role) + 'session/logout/', { method: 'POST', body: {} })
      denied()
    } catch (failure) {
      setLogoutError(message(failure))
    }
  }
  if (leaving) return <main className="backoffice-signin">
    <p role={logoutError ? 'alert' : 'status'}>{logoutError || t('signing_out')}</p>
    {logoutError && <button onClick={() => void logout()}>{t('sign_out')}</button>}
  </main>
  if (!session) return <main className="backoffice-signin">
    <p role={access.error ? 'alert' : 'status'}>{access.error || t('checking_session')}</p>
    {access.error && <button onClick={access.refresh}>{t('refresh')}</button>}
  </main>
  if (session.role !== role) return <Navigate to={root + '/sign-in/'} replace />
  return <div className="backoffice-shell">
    <header>
      <Link to={root}>{t('title')}</Link>
      <div className="backoffice-session">
        <LanguageSwitcher />
        <span>{t('expires')} <bdi>{formatDateTime(session.expires_at)}</bdi></span>
        <button onClick={() => void logout()}>{t('sign_out')}</button>
      </div>
    </header>
    <aside><nav aria-label={t('navigation')}>
      <Link to={root}>{t('dashboard')}</Link>
      {(role === 'SITE_OWNER' && session.capabilities.includes('management') ? ownerLinks : supportLinks)
        .map(screen => <Link key={screen} to={root + '/' + screen}>{t(screen)}</Link>)}
    </nav></aside>
    <main id="backoffice-content"><Outlet context={{ role, denied }} /></main>
  </div>
}

function LoginRoute() {
  const { mode } = useParams()
  if (mode !== 'owner' && mode !== 'support') return <Navigate to="/backoffice/" replace />
  return <SignIn key={mode} role={routeRole(mode)} />
}

function Guard() {
  const { mode } = useParams()
  return mode === 'owner' || mode === 'support'
    ? <SecureLayout key={mode} role={routeRole(mode)} />
    : <Navigate to="/backoffice/" replace />
}

export default function Backoffice() {
  useTranslation()
  return <Routes>
    <Route index element={<main className="backoffice-signin"><LanguageSwitcher /><h1>{t('title')}</h1>
      <Link to="owner/sign-in/">{t('owner_signin')}</Link><Link to="support/sign-in/">{t('support_signin')}</Link>
    </main>} />
    <Route path=":mode/sign-in" element={<LoginRoute />} />
    <Route path=":mode" element={<Guard />}>
      <Route index element={<Dashboard />} />
      <Route path="tickets" element={<TicketQueue />} />
      <Route path="tickets/:id" element={<TicketWorkspace />} />
      <Route path="performance" element={<Performance />} />
      <Route path=":resource" element={<Directory />} />
      <Route path=":resource/:id" element={<DirectoryDetail />} />
    </Route>
    <Route path="*" element={<Navigate to="/backoffice/" replace />} />
  </Routes>
}
