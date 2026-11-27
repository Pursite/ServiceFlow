import type { ReactNode } from 'react'
import { Link } from 'react-router'
import { countdownLabel } from '../hooks/useCountdown'

export function FormHeader({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <header className="form-header">
      <h1 id="auth-heading">{title}</h1>
      {children && <p>{children}</p>}
    </header>
  )
}

export function AccountNavigation({ route }: { route: 'login' | 'signup' | 'recovery' }) {
  return (
    <footer className="account-navigation">
      {route === 'login' && <>New here? <Link to="/signup">Create an account</Link></>}
      {route === 'signup' && <>Already have an account? <Link to="/login">Sign In</Link></>}
      {route === 'recovery' && <Link to="/login">Back to Sign In</Link>}
    </footer>
  )
}

export function WaitingPeriod({ seconds }: { seconds: number }) {
  return seconds > 0 && <p className="form-wait">Try again in {countdownLabel(seconds)}.</p>
}
