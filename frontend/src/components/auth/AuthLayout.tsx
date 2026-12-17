import { tr } from '../../i18n'
import { useTranslation } from 'react-i18next'
import type { ReactNode } from 'react'
import { Brand } from '../ui/Brand'

export function AuthLayout({ children }: { children: ReactNode }) {
  useTranslation()
  return <main className="auth-page">
    <div className="auth-shell">
      <div className="marketing">
        <div className="marketing-content">
          <Brand />
          <div className="marketing-details">
            <p className="marketing-title">{tr('auth:marketing_heading')}</p>
            <p className="marketing-description">{tr('workspace:welcome_description')}</p>
          </div>
        </div>
        <div className="marketing-image" aria-hidden="true" />
      </div>
      <section className="auth-card" aria-labelledby="auth-heading">{children}</section>
    </div>
  </main>
}
