import { useEffect } from 'react'
import type { ReactNode } from 'react'
import { Navigate, Outlet, Route, Routes, useLocation } from 'react-router'
import { AuthLayout } from '../components/auth/AuthLayout'
import { Notice, PrimaryButton } from '../components/auth/controls'
import { FormHeader } from '../features/auth/components/content'
import { SessionProvider } from '../features/auth/hooks/SessionProvider'
import { useSession } from '../features/auth/hooks/session-context'
import { AppPage } from '../features/auth/pages/AppPage'
import { AuthPage } from '../features/auth/pages/AuthPage'
import { BusinessList, BusinessWorkspace, InvitationInbox } from '../features/tenants/pages'
import { PublicServiceMenu } from '../features/tenants/services'

function SessionStatus() {
  const { sessionError, busy, refreshSession } = useSession()
  return (
    <div className="card-content app-content">
      <FormHeader title={sessionError ? 'Could Not Check Your Session' : 'Checking Your Session'} />
      {sessionError ? (
        <>
          <Notice>{sessionError}</Notice>
          <PrimaryButton type="button" pending={busy} onClick={() => void refreshSession()}>Try Again</PrimaryButton>
        </>
      ) : <p role="status" className="form-wait">One moment…</p>}
    </div>
  )
}

function LayoutRoute() {
  return <AuthLayout><Outlet /></AuthLayout>
}

function AnonymousRoutes() {
  const { session } = useSession()
  const { state } = useLocation()
  const destination: unknown = state?.returnTo
  const appPath = typeof destination === 'string' && /^\/app\/(?:invitations|businesses(?:\/[0-9a-f-]{36})?)\/?$/.test(destination)
    ? destination
    : '/app'
  if (!session) return <SessionStatus />
  return session.state === 'authenticated' ? <Navigate to={appPath} replace /> : <Outlet />
}

function ProtectedRoute({ children }: { children?: ReactNode }) {
  const { session } = useSession()
  const { pathname } = useLocation()
  if (!session) return <SessionStatus />
  if (session.state === 'anonymous') return <Navigate to="/login" replace state={children ? { returnTo: pathname } : undefined} />
  return children ?? <AppPage profileComplete={session.profile_complete} />
}

function PageTitle({ title }: { title: string }) {
  useEffect(() => { document.title = title + ' | ServiceFlow' }, [title])
  return <Outlet />
}

export function AppRouter() {
  return (
    <SessionProvider>
      <Routes>
        <Route element={<LayoutRoute />}>
          <Route element={<AnonymousRoutes />}>
            <Route element={<PageTitle title="Sign In" />}>
              <Route path="/login" element={<AuthPage key="login" route="login" />} />
            </Route>
            <Route element={<PageTitle title="Create Account" />}>
              <Route path="/signup" element={<AuthPage key="signup" route="signup" />} />
            </Route>
            <Route element={<PageTitle title="Forgot Password" />}>
              <Route path="/forgot-password" element={<AuthPage key="recovery" route="recovery" />} />
            </Route>
          </Route>
          <Route element={<PageTitle title="Your Account" />}>
            <Route path="/app" element={<ProtectedRoute />} />
          </Route>
        </Route>
        <Route path="/app/businesses" element={<ProtectedRoute><BusinessList /></ProtectedRoute>} />
        <Route path="/app/businesses/:workspaceId" element={<ProtectedRoute><BusinessWorkspace /></ProtectedRoute>} />
        <Route path="/businesses/:tenantId/services" element={<PageTitle title="Service menu" />}>
          <Route index element={<PublicServiceMenu />} />
        </Route>
        <Route path="/app/invitations" element={<ProtectedRoute><InvitationInbox /></ProtectedRoute>} />
        <Route path="*" element={<Navigate to="/login" replace />} />
      </Routes>
    </SessionProvider>
  )
}
