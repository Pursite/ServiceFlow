import { tr } from '../../../i18n'
import { useTranslation } from 'react-i18next'
import { useState } from 'react'
import { Link } from 'react-router'
import { Notice, PrimaryButton } from '../../../components/auth/controls'
import { errorMessage } from '../api/errors'
import { AccountSecurity } from '../components/AccountSecurity'
import { FormHeader } from '../components/content'
import { PersonalLocation } from '../../locations/PersonalLocation'
import { useSession } from '../hooks/session-context'

export function AppPage({ profileComplete }: { profileComplete: boolean }) {
  useTranslation()
  const [error, setError] = useState<string>()
  const { busy, isBusy, mutate } = useSession()

  async function signOut() {
    if (isBusy()) return
    setError(undefined)
    try {
      await mutate((api) => api.logout(), 'anonymous')
    } catch (failure) {
      setError(errorMessage(failure))
    }
  }

  return (
    <div className="card-content app-content">
      <FormHeader title={profileComplete ? tr('auth:welcome_to_serviceflow') : tr('auth:complete_your_profile')}>
        {profileComplete
          ? tr('auth:you_re_signed_in')
          : tr('auth:you_re_signed_in_add_your_name_and')}
      </FormHeader>
      <nav aria-label={tr('auth:business_workspace')} className="tenant-nav">
        <Link to="/app/wallet">{tr('wallets:wallet')}</Link>
        <Link to="/app/tickets">{tr('tickets:title')}</Link>
        <Link to="/app/reports/customer">{tr("reports:customer_title")}</Link>
        <Link to="/app/reports/provider">{tr("reports:provider_title")}</Link>
        <Link to="/app/appointments">{tr('bookings:appointments')}</Link>
        <Link to="/app/businesses">{tr('auth:your_businesses')}</Link>
        <Link to="/app/invitations">{tr('auth:invitations')}</Link>
      </nav>
      <AccountSecurity />
      <PersonalLocation />
      {error && <Notice>{error}</Notice>}
      <PrimaryButton type="button" pending={busy} onClick={() => void signOut()}>
        {busy ? tr('auth:signing_out') : tr('auth:sign_out')}
      </PrimaryButton>
    </div>
  )
}
