import { ErrorScreen, LocalizedApplication } from '../i18n/LocalizedApplication'
import { FloatingLanguageSwitcher } from '../i18n/LanguageSwitcher'
import { errorMessage } from '../features/auth/api/errors'
import { tr } from '../i18n'
import { useTranslation } from 'react-i18next'
import { lazy, Suspense, useEffect } from 'react'
import { Navigate, Outlet, Route, Routes, useLocation } from 'react-router'
import { Notice, PrimaryButton } from '../components/auth/controls'
import { FormHeader } from '../features/auth/components/content'
import { SessionProvider } from '../features/auth/hooks/SessionProvider'
import { useSession } from '../features/auth/hooks/session-context'
import { ProductShell } from './ProductShell'
import { allowedDestination, authDestination, returnPath } from './return-path'

const AuthLayout = lazy(() => import('../components/auth/AuthLayout').then(module => ({ default: module.AuthLayout })))
const AppPage = lazy(() => import('../features/auth/pages/AppPage').then(module => ({ default: module.AppPage })))
const AuthPage = lazy(() => import('../features/auth/pages/AuthPage').then(module => ({ default: module.AuthPage })))
const Reports = lazy(() => import('../features/reports/Reports').then(module => ({ default: module.Reports })))
const TicketDetail = lazy(() => import('../features/tickets/Tickets').then(module => ({ default: module.TicketDetail })))
const TicketHome = lazy(() => import('../features/tickets/Tickets').then(module => ({ default: module.TicketHome })))
const PaymentResult = lazy(() => import('../features/payments/Payments').then(module => ({ default: module.PaymentResult })))
const PersonalWallet = lazy(() => import('../features/wallets/Wallet').then(module => ({ default: module.PersonalWallet })))
const Appointments = lazy(() => import('../features/bookings/Appointments').then(module => ({ default: module.Appointments })))
const BusinessList = lazy(() => import('../features/tenants/pages').then(module => ({ default: module.BusinessList })))
const BusinessWorkspace = lazy(() => import('../features/tenants/pages').then(module => ({ default: module.BusinessWorkspace })))
const InvitationInbox = lazy(() => import('../features/tenants/pages').then(module => ({ default: module.InvitationInbox })))
const CustomerDirectory = lazy(() => import('../features/tenants/services').then(module => ({ default: module.CustomerDirectory })))
const PublicServiceMenu = lazy(() => import('../features/tenants/services').then(module => ({ default: module.PublicServiceMenu })))
const Backoffice = lazy(() => import('../features/backoffice/Backoffice'))

function SessionStatus({ withLanguage = false }: { withLanguage?: boolean }) {
  useTranslation()
  const { sessionError, busy, refreshSession } = useSession()
  return (
    <div className="card-content app-content">
      {withLanguage && <FloatingLanguageSwitcher />}
      <FormHeader title={sessionError ? tr('common:could_not_check_your_session') : tr('common:checking_your_session')} />
      {sessionError ? (
        <>
          <Notice>{errorMessage(sessionError.cause)}</Notice>
          <PrimaryButton type="button" pending={busy} onClick={() => void refreshSession()}>{tr('common:try_again')}</PrimaryButton>
        </>
      ) : <p role="status" className="form-wait">{tr('common:one_moment')}</p>}
    </div>
  )
}

function LayoutRoute() {
  return <AuthLayout><Outlet /></AuthLayout>
}

function AnonymousRoutes() {
  const { session } = useSession()
  const { search } = useLocation()
  const appPath = returnPath(search) ?? '/app'
  if (!session) return <SessionStatus />
  return session.state === 'authenticated' ? <Navigate to={appPath} replace /> : <Outlet />
}

function ProtectedRoute() {
  const { session } = useSession()
  const { pathname, search } = useLocation()
  if (!session) return <SessionStatus withLanguage />
  if (session.state === 'anonymous') return <Navigate to={authDestination('/login', allowedDestination(pathname + search))} replace />
  return <ProductShell />
}

function CustomerHome() {
  const { session } = useSession()
  return <AppPage profileComplete={session?.state === 'authenticated' && session.profile_complete} />
}

function PageTitle({ title }: { title: string }) {
  useEffect(() => { document.title = title + ' | ServiceFlow' }, [title])
  return <Outlet />
}

export function AppRouter() {
  useTranslation()
  const { pathname } = useLocation()
  const workspace = /^\/(?:app|businesses|backoffice)(?:\/|$)/.test(pathname)
  return (
    <LocalizedApplication workspaceLanguage={workspace}><SessionProvider>
      <Suspense fallback={<p role="status" className="sf-route-loading">{tr('common:one_moment')}</p>}>
        <Routes>
          <Route element={<LayoutRoute />}>
            <Route element={<AnonymousRoutes />}>
              <Route element={<PageTitle title={tr('common:sign_in')} />}>
                <Route path="/login" element={<AuthPage key="login" route="login" />} />
              </Route>
              <Route element={<PageTitle title={tr('common:create_account')} />}>
                <Route path="/signup" element={<AuthPage key="signup" route="signup" />} />
              </Route>
              <Route element={<PageTitle title={tr('common:forgot_password')} />}>
                <Route path="/forgot-password" element={<AuthPage key="recovery" route="recovery" />} />
              </Route>
            </Route>
          </Route>
          <Route element={<ProtectedRoute />}>
            <Route element={<PageTitle title={tr('workspace:overview')} />}>
              <Route path="/app" element={<CustomerHome />} />
            </Route>
            <Route element={<PageTitle title={tr('payments:payment_details')} />}>
              <Route path="/app/payments/:paymentId" element={<PaymentResult />} />
            </Route>
            <Route element={<PageTitle title={tr('wallets:wallet')} />}>
              <Route path="/app/wallet" element={<PersonalWallet />} />
            </Route>
            <Route element={<PageTitle title={tr('bookings:appointments')} />}>
              <Route path="/app/appointments/:bookingId?" element={<Appointments />} />
            </Route>
            <Route element={<PageTitle title={tr('tenants:your_businesses')} />}>
              <Route path="/app/businesses" element={<BusinessList />} />
            </Route>
            <Route element={<PageTitle title={tr('tickets:title')} />}>
              <Route path="/app/tickets" element={<TicketHome />} />
              <Route path="/app/tickets/:ticketId" element={<TicketDetail />} />
            </Route>
            <Route element={<PageTitle title={tr('reports:title')} />}>
              <Route path="/app/reports/customer" element={<Reports mode="customer" />} />
              <Route path="/app/reports/provider" element={<Reports mode="provider" />} />
              <Route path="/app/businesses/:workspaceId/reports" element={<Reports mode="tenant" />} />
            </Route>
            <Route element={<PageTitle title={tr('tenants:business_workspace')} />}>
              <Route path="/app/businesses/:workspaceId" element={<BusinessWorkspace />} />
            </Route>
            <Route element={<PageTitle title={tr('common:service_menu')} />}>
              <Route path="/businesses/:tenantId/services" element={<PublicServiceMenu />} />
            </Route>
            <Route element={<PageTitle title={tr('tenants:business_invitations')} />}>
              <Route path="/app/invitations" element={<InvitationInbox />} />
            </Route>
            <Route element={<PageTitle title={tr('landing:businesses')} />}>
              <Route path="/businesses" element={<CustomerDirectory />} />
            </Route>
          </Route>
          <Route path="/backoffice/*" element={<Backoffice />} />
          <Route path="*" element={<ErrorScreen withLanguage={workspace} />} />
        </Routes>
      </Suspense>
    </SessionProvider></LocalizedApplication>
  )
}
