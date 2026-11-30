import { authDestination, returnPath } from '../../../app/return-path'
import { tr } from '../../../i18n'
import { useTranslation } from 'react-i18next'
import type { ReactNode } from 'react'
import { Link, useLocation } from 'react-router'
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
  const destination = returnPath(useLocation().search)
  return (
    <footer className="account-navigation">
      {route === 'login' && <>{tr('auth:new_here')} <Link to={authDestination("/signup", destination)}>{tr('auth:create_an_account')}</Link></>}
      {route === 'signup' && <>{tr('auth:already_have_an_account')} <Link to={authDestination("/login", destination)}>{tr('auth:sign_in')}</Link></>}
      {route === 'recovery' && <Link to={authDestination("/login", destination)}>{tr('auth:back_to_sign_in')}</Link>}
    </footer>
  )
}

export function WaitingPeriod({ seconds }: { seconds: number }) {
  useTranslation()
  return seconds > 0 && <p className="form-wait">{tr('auth:retry_timer', { time: countdownLabel(seconds) })}</p>
}
