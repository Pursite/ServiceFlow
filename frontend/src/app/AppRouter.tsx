import { ErrorScreen, LocalizedApplication } from '../i18n/LocalizedApplication'
import { tr } from '../i18n'
import { useTranslation } from 'react-i18next'
import { lazy, Suspense, useEffect } from 'react'
import type { ReactNode } from 'react'
import { Navigate, Outlet, Route, Routes, useLocation } from 'react-router'
import { AuthLayout } from '../components/auth/AuthLayout'
import { Notice, PrimaryButton } from '../components/auth/controls'
import { FormHeader } from '../features/auth/components/content'
import { SessionProvider } from '../features/auth/hooks/SessionProvider'
import { useSession } from '../features/auth/hooks/session-context'
import { AppPage } from '../features/auth/pages/AppPage'
import { AuthPage } from '../features/auth/pages/AuthPage'
import { allowedDestination, authDestination, returnPath } from './return-path'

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

function SessionStatus() {
  useTranslation()
  const { sessionError, busy, refreshSession } = useSession()
  return (
    <div className="card-content app-content">
      <FormHeader title={sessionError ? tr('common:could_not_check_your_session') : tr('common:checking_your_session')} />
      {sessionError ? (
        <>
          <Notice>{sessionError}</Notice>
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

function ProtectedRoute({ children }: { children?: ReactNode }) {
  const { session } = useSession()
  const { pathname } = useLocation()
  if (!session) return <SessionStatus />
  if (session.state === 'anonymous') return <Navigate to={authDestination("/login", children ? allowedDestination(pathname) : undefined)} replace />
  return children ?? <AppPage profileComplete={session.profile_complete} />
}

function PageTitle({ title }: { title: string }) {
  useEffect(() => { document.title = title + ' | ServiceFlow' }, [title])
  return <Outlet />
}

export function AppRouter() {
  useTranslation()
  const { pathname } = useLocation()
  return (
    <LocalizedApplication workspaceLanguage={/^\/backoffice(?:\/|$)/.test(pathname)}><SessionProvider>
      <Suspense fallback={<p role="status">{tr('common:one_moment')}</p>}>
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
          <Route element={<PageTitle title={tr('common:your_account')} />}>
            <Route path="/app" element={<ProtectedRoute />} />
          </Route>
        </Route>
        <Route element={<PageTitle title={tr('tenants:your_businesses')} />}>
          <Route path="/app/payments/:paymentId" element={<ProtectedRoute><PaymentResult /></ProtectedRoute>} />
          <Route path="/app/wallet" element={<ProtectedRoute><PersonalWallet /></ProtectedRoute>} />
          <Route path="/app/appointments/:bookingId?" element={<ProtectedRoute><Appointments /></ProtectedRoute>} />
          <Route path="/app/businesses" element={<ProtectedRoute><BusinessList /></ProtectedRoute>} />
        </Route>
        <Route element={<PageTitle title={tr('tickets:title')} />}>
          <Route path="/app/tickets" element={<ProtectedRoute><TicketHome /></ProtectedRoute>} />
          <Route path="/app/tickets/:ticketId" element={<ProtectedRoute><TicketDetail /></ProtectedRoute>} />
        </Route>
        <Route element={<PageTitle title={tr('reports:title')} />}>
          <Route path="/app/reports/customer" element={<ProtectedRoute><Reports mode="customer" /></ProtectedRoute>} />
          <Route path="/app/reports/provider" element={<ProtectedRoute><Reports mode="provider" /></ProtectedRoute>} />
          <Route path="/app/businesses/:workspaceId/reports" element={<ProtectedRoute><Reports mode="tenant" /></ProtectedRoute>} />
        </Route>
        <Route element={<PageTitle title={tr('tenants:business_workspace')} />}>
          <Route path="/app/businesses/:workspaceId" element={<ProtectedRoute><BusinessWorkspace /></ProtectedRoute>} />
        </Route>
        <Route path="/businesses/:tenantId/services" element={<PageTitle title={tr('common:service_menu')} />}>
          <Route index element={<ProtectedRoute><PublicServiceMenu /></ProtectedRoute>} />
        </Route>
        <Route element={<PageTitle title={tr('tenants:business_invitations')} />}>
          <Route path="/app/invitations" element={<ProtectedRoute><InvitationInbox /></ProtectedRoute>} />
        </Route>
        <Route element={<PageTitle title={tr('landing:businesses')} />}>
          <Route path="/businesses" element={<ProtectedRoute><CustomerDirectory /></ProtectedRoute>} />
        </Route>
        <Route path="/backoffice/*" element={<Suspense fallback={<p role="status">{tr('common:one_moment')}</p>}><Backoffice /></Suspense>} />
        <Route path="*" element={<ErrorScreen />} />
      </Routes>
      </Suspense>
    </SessionProvider></LocalizedApplication>
  )
}
