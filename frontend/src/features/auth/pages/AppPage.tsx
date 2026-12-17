import { tr } from '../../../i18n'
import { useTranslation } from 'react-i18next'
import { useEffect, useState } from 'react'
import { Link, useSearchParams } from 'react-router'
import { ArrowUpRight, Building2, CalendarDays, Compass, Wallet } from 'lucide-react'
import { PageIntro } from '../../../components/ui/PageIntro'
import { formatCount, formatDateTime } from '../../../i18n/format'
import { errorMessage } from '../api/errors'
import { AuthApiError } from '../api/client'
import { AccountSecurity } from '../components/AccountSecurity'
import { PersonalLocation } from '../../locations/PersonalLocation'
import { bookingClient, bookingPath } from '../../bookings/client'
import type { Appointment, Page } from '../../bookings/client'
import { useSession } from '../hooks/session-context'

function Dashboard({ profileComplete }: { profileComplete: boolean }) {
  const { refreshSession } = useSession()
  const [bookings, setBookings] = useState<Page<Appointment>>()
  const [balance, setBalance] = useState<string>()
  const [bookingError, setBookingError] = useState<{ cause: unknown }>()
  const [walletError, setWalletError] = useState<{ cause: unknown }>()
  const [attempt, setAttempt] = useState(0)

  useEffect(() => {
    const controller = new AbortController()
    const { signal } = controller
    function fail(error: unknown, show: (failure: { cause: unknown }) => void) {
      if (signal.aborted) return
      if (error instanceof AuthApiError && [401, 403].includes(error.status)) void refreshSession()
      show({ cause: error })
    }
    void bookingClient.tenantRequest<Page<Appointment>>(bookingPath + 'me/customer/?view=upcoming', { signal })
      .then(result => { if (!signal.aborted) { setBookings(result); setBookingError(undefined) } }, error => fail(error, setBookingError))
    void bookingClient.tenantRequest<{available_tomans: string}>('/api/v1/wallets/me/', { signal })
      .then(result => { if (!signal.aborted) { setBalance(result.available_tomans); setWalletError(undefined) } }, error => fail(error, setWalletError))
    return () => controller.abort()
  }, [attempt, refreshSession])

  return <>
    <section className="sf-dashboard-hero" aria-labelledby="dashboard-welcome">
      <div>
        <h1 id="dashboard-welcome">{tr('workspace:welcome')}</h1>
        <p>{tr('workspace:welcome_description')}</p>
        <Link className="sf-button" to="/businesses"><Compass size={18} aria-hidden="true" />{tr('workspace:discover')}</Link>
      </div>
      <img src="/static/serviceflow/landing/v2/hero-720.webp" alt="" width="720" height="480" />
    </section>
    {!profileComplete && <section className="sf-surface" aria-labelledby="profile-completion">
      <h2 id="profile-completion">{tr('auth:complete_your_profile')}</h2>
      <p>{tr('workspace:profile_message')}</p>
    </section>}
    <div className="sf-dashboard-grid">
      <section className="sf-surface" aria-labelledby="upcoming-title">
        <header className="sf-section-header">
          <h2 id="upcoming-title"><CalendarDays size={20} aria-hidden="true" />{tr('workspace:upcoming')}</h2>
          <Link to="/app/appointments">{tr('workspace:all_appointments')}</Link>
        </header>
        {bookingError ? <p role="alert">{errorMessage(bookingError.cause)} <button type="button" className="sf-button" data-variant="outline" onClick={() => setAttempt(attempt + 1)}>{tr('common:try_again')}</button></p>
          : !bookings ? <p role="status">{tr('common:one_moment')}</p>
            : bookings.results.length ? <ul className="sf-lines">
              {bookings.results.slice(0, 3).map(booking => <li key={booking.id}>
                <Link to={'/app/appointments/' + booking.id}><bdi>{booking.tenant_label || booking.provider_label}</bdi>
                  <span><bdi>{formatDateTime(booking.starts_at)}</bdi><ArrowUpRight size={16} aria-hidden="true" /></span>
                </Link>
              </li>)}
            </ul> : <div className="sf-empty"><CalendarDays aria-hidden="true" size={25} /><p>{tr('workspace:no_upcoming')}</p></div>}
      </section>
      <div className="sf-dashboard-side">
        <section className="sf-surface">
          <h2><Wallet size={20} aria-hidden="true" />{tr('workspace:balance')}</h2>
          {walletError ? <p role="alert">{errorMessage(walletError.cause)}</p> : balance === undefined ? <p role="status">{tr('common:one_moment')}</p>
            : <p className="sf-amount"><bdi>{formatCount(BigInt(balance))}</bdi> <span>{tr('wallets:toman')}</span></p>}
          <Link to="/app/wallet">{tr('wallets:wallet')}</Link>
        </section>
        <section className="sf-surface">
          <h2><Building2 size={20} aria-hidden="true" />{tr('workspace:workspaces')}</h2>
          <p>{tr('workspace:workspace_description')}</p>
          <Link to="/app/businesses">{tr('workspace:business_switch')}</Link>
        </section>
      </div>
    </div>
  </>
}

export function AppPage({ profileComplete }: { profileComplete: boolean }) {
  useTranslation()
  const [query] = useSearchParams()
  const settings = query.get('section') === 'settings'

  return <main className="tenant-shell sf-dashboard">
    {settings ? <>
      <PageIntro title={tr('workspace:settings')}
        actions={<Link to="/app">{tr('workspace:back_to_overview')}</Link>} />
      <div className="sf-settings">
        <AccountSecurity />
        <PersonalLocation />
      </div>
    </> : <Dashboard profileComplete={profileComplete} />}
  </main>
}
