import { useCallback, useEffect, useState } from 'react'
import type { FormEvent, ReactNode } from 'react'
import { Link, NavLink, Navigate, Outlet, Route, Routes, useNavigate, useParams } from 'react-router'
import { Building2, CalendarDays, ChartNoAxesCombined, CreditCard, Headset, House, Menu, ShieldCheck, Ticket, Users, Wallet, X } from 'lucide-react'
import { Brand } from '../../components/ui/Brand'
import { tr } from '../../i18n'
import { ErrorScreen } from '../../i18n/LocalizedApplication'
import { useTranslation } from 'react-i18next'
import { LanguageSwitcher } from '../../i18n/LanguageSwitcher'
import { formatDateTime } from '../../i18n/format'
import { useSession } from '../auth/hooks/session-context'
import { useMobileNavigation } from '../../app/useMobileNavigation'
import { authDestination } from '../../app/return-path'
import { api, endpoint, message, routeRole, t, workspace } from './api'
import type { Role, Session } from './api'
import { Dashboard, Directory, DirectoryDetail, Performance } from './management'
import { TicketQueue, TicketWorkspace } from './ticket-workspace'
import { useRefresh } from './useRefresh'
import './backoffice.css'

const ownerLinks = ['tickets', 'customers', 'tenants', 'bookings', 'payments', 'wallets', 'support-members', 'performance'] as const
const supportLinks = ['tickets', 'performance'] as const

const icons = {
  tickets: Ticket, customers: Users, tenants: Building2, bookings: CalendarDays, payments: CreditCard,
  wallets: Wallet, 'support-members': Headset, performance: ChartNoAxesCombined,
}

function EntryLayout({ title, children }: { title: string; children: ReactNode }) {
  useEffect(() => { document.title = title + ' | ServiceFlow' }, [title])
  return <main className="backoffice-signin">
    <header className="backoffice-entry-header"><Brand /><LanguageSwitcher /></header>
    <div className="backoffice-entry">
      <div className="backoffice-entry-title"><span><ShieldCheck size={26} strokeWidth={1.6} aria-hidden="true" /></span><h1>{title}</h1></div>
      {children}
    </div>
  </main>
}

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
          method: 'POST', body: { username: values.get('username'), password },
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
  return <EntryLayout title={t(privileged ? 'owner_signin' : 'support_signin')}>
    {!privileged && session?.state !== 'authenticated'
      ? <Link className="sf-button" to={authDestination('/login', '/backoffice/support/sign-in')}>{t('public_signin')}</Link>
      : <form onSubmit={event => void submit(event)}>
          {privileged && <label>{t('username')}<input name="username" dir="ltr" required autoComplete="username" maxLength={150} /></label>}
          {!challenge && <label>{t('password')}<input name="password" dir="ltr" type="password" required autoComplete="current-password" maxLength={128} /></label>}
          {challenge && <label>{t('email_code')}
            <input name="code" required inputMode="numeric" autoComplete="one-time-code" pattern="[0-9]{6}" maxLength={6} dir="ltr" />
          </label>}
          {challenge && <p>{t('email_hint')}</p>}
          <button disabled={pending}>{t(challenge || privileged ? 'sign_in' : 'send_code')}</button>
          {challenge && <button type="button" disabled={pending} onClick={() => { setChallenge(undefined); setError('') }}>{t('start_again')}</button>}
        </form>}
    {error && <p role="alert">{error}</p>}
    <Link to="/backoffice/">{t('choose_workspace')}</Link>
  </EntryLayout>
}

function SecureLayout({ role }: { role: Role }) {
  const navigate = useNavigate()
  const { session: publicSession } = useSession()
  const [leaving, setLeaving] = useState(false)
  const [logoutError, setLogoutError] = useState('')
  const { open, toggle, content, closeMenu, followLink, toggleMenu } = useMobileNavigation<HTMLElement>()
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
  if (leaving) return <EntryLayout title={t('title')}>
    <p role={logoutError ? 'alert' : 'status'}>{logoutError || t('signing_out')}</p>
    {logoutError && <button onClick={() => void logout()}>{t('sign_out')}</button>}
  </EntryLayout>
  if (!session) return <EntryLayout title={t('title')}>
    <p role={access.error ? 'alert' : 'status'}>{access.error || t('checking_session')}</p>
    {access.error && <button onClick={access.refresh}>{t('refresh')}</button>}
  </EntryLayout>
  if (session.role !== role) return <Navigate to={root + '/sign-in/'} replace />
  return <div className="backoffice-shell" onKeyDown={event => {
    if (event.key === 'Escape' && open) closeMenu()
  }}>
    <a className="sf-skip" href="#backoffice-content">{tr('workspace:skip_content')}</a>
    <header>
      <div className="backoffice-brand"><Brand to={root} /><span>{t('title')}</span></div>
      <div className="backoffice-session">
        <LanguageSwitcher />
        <span className="backoffice-expiry">{t('expires')} <bdi>{formatDateTime(session.expires_at)}</bdi></span>
        <button className="sf-button" data-variant="outline" type="button" onClick={() => void logout()}>{t('sign_out')}</button>
        <button ref={toggle} type="button" className="sf-icon-button sf-mobile-menu" aria-expanded={open}
          aria-controls="backoffice-navigation" aria-label={tr(open ? 'workspace:close_menu' : 'workspace:open_menu')}
          onClick={toggleMenu}>{open ? <X size={20} aria-hidden="true" /> : <Menu size={20} aria-hidden="true" />}</button>
      </div>
    </header>
    <aside id="backoffice-navigation" data-mobile-open={open}>
      <nav aria-label={t('navigation')}>
        <div className="backoffice-role">{t(role === 'SITE_OWNER' ? 'owner_workspace' : 'support_workspace')}</div>
        <NavLink end to={root} onClick={followLink}><House size={18} aria-hidden="true" />{t('dashboard')}</NavLink>
        {(role === 'SITE_OWNER' && session.capabilities.includes('management') ? ownerLinks : supportLinks)
          .map(screen => { const Icon = icons[screen]; return <NavLink key={screen} to={root + '/' + screen}
            onClick={followLink}><Icon size={18} aria-hidden="true" />{t(screen)}</NavLink> })}
      </nav>
    </aside>
    <main ref={content} id="backoffice-content" tabIndex={-1}><Outlet context={{ role, denied }} /></main>
  </div>
}

function LoginRoute() {
  const { mode } = useParams()
  if (mode !== 'owner' && mode !== 'support') return <ErrorScreen withLanguage />
  return <SignIn key={mode} role={routeRole(mode)} />
}

function Guard() {
  const { mode } = useParams()
  return mode === 'owner' || mode === 'support'
    ? <SecureLayout key={mode} role={routeRole(mode)} />
    : <ErrorScreen withLanguage />
}

export default function Backoffice() {
  useTranslation()
  return <Routes>
    <Route index element={<EntryLayout title={t('title')}>
      <div className="backoffice-entry-choices">
        <Link className="sf-button" to="owner/sign-in/"><ShieldCheck size={18} aria-hidden="true" />{t('owner_signin')}</Link>
        <Link className="sf-button" data-variant="outline" to="support/sign-in/"><Headset size={18} aria-hidden="true" />{t('support_signin')}</Link>
      </div>
    </EntryLayout>} />
    <Route path=":mode/sign-in" element={<LoginRoute />} />
    <Route path=":mode" element={<Guard />}>
      <Route index element={<Dashboard />} />
      <Route path="tickets" element={<TicketQueue />} />
      <Route path="tickets/:id" element={<TicketWorkspace />} />
      <Route path="performance" element={<Performance />} />
      <Route path=":resource" element={<Directory />} />
      <Route path=":resource/:id" element={<DirectoryDetail />} />
    </Route>
    <Route path="*" element={<ErrorScreen withLanguage />} />
  </Routes>
}
