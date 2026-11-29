import { tr } from '../../../i18n'
import { useTranslation } from 'react-i18next'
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
  useTranslation()
  return (
    <footer className="account-navigation">
      {route === 'login' && <>{tr('auth:new_here')} <Link to="/signup">{tr('auth:create_an_account')}</Link></>}
      {route === 'signup' && <>{tr('auth:already_have_an_account')} <Link to="/login">{tr('auth:sign_in')}</Link></>}
      {route === 'recovery' && <Link to="/login">{tr('auth:back_to_sign_in')}</Link>}
    </footer>
  )
}

export function WaitingPeriod({ seconds }: { seconds: number }) {
  useTranslation()
  return seconds > 0 && <p className="form-wait">{tr('auth:retry_timer', { time: countdownLabel(seconds) })}</p>
}
