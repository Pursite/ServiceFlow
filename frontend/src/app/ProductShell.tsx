import { Suspense, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { NavLink, Outlet, useLocation } from 'react-router'
import { Building2, CalendarDays, ChartNoAxesCombined, ChevronDown, Compass, House, Inbox, LifeBuoy, LogOut, Menu, Settings, Wallet, X } from 'lucide-react'
import { tr } from '../i18n'
import { LanguageSwitcher } from '../i18n/LanguageSwitcher'
import { Brand } from '../components/ui/Brand'
import { useSession } from '../features/auth/hooks/session-context'
import { useMobileNavigation } from './useMobileNavigation'
import { errorMessage } from '../features/auth/api/errors'

const groups = [
  { title: 'workspace:customer', links: [
    { to: '/app', label: 'workspace:overview', Icon: House },
    { to: '/businesses', label: 'workspace:discover', Icon: Compass },
    { to: '/app/appointments', label: 'bookings:appointments', Icon: CalendarDays },
    { to: '/app/wallet', label: 'wallets:wallet', Icon: Wallet },
  ] },
  { title: 'workspace:workspaces', links: [
    { to: '/app/businesses', label: 'tenants:your_businesses', Icon: Building2 },
    { to: '/app/reports/provider', label: 'reports:provider_title', Icon: ChartNoAxesCombined },
    { to: '/app/invitations', label: 'auth:invitations', Icon: Inbox },
  ] },
  { title: 'workspace:account', links: [
    { to: '/app/reports/customer', label: 'reports:customer_title', Icon: ChartNoAxesCombined },
    { to: '/app/tickets', label: 'tickets:title', Icon: LifeBuoy },
    { to: '/app?section=settings', label: 'workspace:settings', Icon: Settings },
  ] },
]

export function ProductShell() {
  useTranslation()
  const location = useLocation()
  const { open, toggle, content, closeMenu, followLink, toggleMenu } = useMobileNavigation<HTMLDivElement>()
  const { busy, isBusy, mutate } = useSession()
  const [logoutError, setLogoutError] = useState('')
  async function signOut() {
    if (isBusy()) return
    setLogoutError('')
    try {
      await mutate(api => api.logout(), 'anonymous')
    } catch (failure) {
      setLogoutError(errorMessage(failure))
    }
  }
  const settings = location.pathname === '/app' && new URLSearchParams(location.search).get('section') === 'settings'
  const business = /^\/app\/businesses\/[^/]+/.test(location.pathname)
  const label = business ? 'tenants:business_workspace' : 'workspace:customer'

  return <div className="sf-shell" onKeyDown={event => {
    if (event.key === 'Escape' && open) closeMenu()
  }}>
    <a className="sf-skip" href="#workspace-content">{tr('workspace:skip_content')}</a>
    <header className="sf-shell-header">
      <Brand to="/app" />
      <div className="sf-shell-header-actions">
        <details className="sf-context">
          <summary>{tr(label)}<ChevronDown size={14} aria-hidden="true" /></summary>
          <div className="sf-context-links">
            <NavLink end to="/app" onClick={event => event.currentTarget.closest('details')?.removeAttribute('open')}>{tr('workspace:customer')}</NavLink>
            <NavLink to="/app/businesses" onClick={event => event.currentTarget.closest('details')?.removeAttribute('open')}>{tr('workspace:workspaces')}</NavLink>
          </div>
        </details>
        <LanguageSwitcher />
        <button type="button" className="sf-icon-button" aria-label={tr('auth:sign_out')} title={tr('auth:sign_out')}
          disabled={busy} onClick={() => void signOut()}><LogOut size={18} aria-hidden="true" /></button>
        <button ref={toggle} type="button" className="sf-icon-button sf-mobile-menu" aria-controls="workspace-navigation"
          aria-expanded={open} aria-label={tr(open ? 'workspace:close_menu' : 'workspace:open_menu')}
          onClick={toggleMenu}>
          {open ? <X aria-hidden="true" size={20} /> : <Menu aria-hidden="true" size={20} />}
        </button>
      </div>
    </header>
    <aside className="sf-sidebar" data-mobile-open={open} id="workspace-navigation">
      <nav aria-label={tr('workspace:navigation')}>
        {groups.map(group => <div className="sf-nav-group" key={group.title}>
          <div className="sf-nav-label">{tr(group.title)}</div>
          {group.links.map(({ to, label, Icon }) => {
            const accountLink = to.startsWith('/app?')
            return <NavLink key={to} end={to === '/app' || accountLink} to={to}
              className={({ isActive }) => 'sf-nav-link' + ((accountLink ? settings : isActive && !(to === '/app' && settings)) ? ' is-active' : '')}
              aria-current={accountLink ? (settings ? 'page' : false) : to === '/app' && settings ? false : 'page'}
              onClick={followLink}>
              <Icon size={18} strokeWidth={1.7} aria-hidden="true" />
              <span>{tr(label)}</span>
            </NavLink>
          })}
        </div>)}
      </nav>
    </aside>
    <div ref={content} className="sf-content" id="workspace-content" tabIndex={-1}>
      {logoutError && <p className="sf-route-loading" role="alert">{logoutError}</p>}
      <Suspense fallback={<p role="status" className="sf-route-loading">{tr('common:one_moment')}</p>}><Outlet /></Suspense>
    </div>
  </div>
}
