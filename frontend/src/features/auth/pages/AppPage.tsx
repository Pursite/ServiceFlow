import { useState } from 'react'
import { Notice, PrimaryButton } from '../../../components/auth/controls'
import { errorMessage } from '../api/errors'
import { AccountSecurity } from '../components/AccountSecurity'
import { FormHeader } from '../components/content'
import { useSession } from '../hooks/session-context'

export function AppPage({ profileComplete }: { profileComplete: boolean }) {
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
      <FormHeader title={profileComplete ? 'Welcome to ServiceFlow' : 'Complete Your Profile'}>
        {profileComplete
          ? 'You’re signed in.'
          : 'You’re signed in. Add your name and a verified phone number to complete your profile.'}
      </FormHeader>
      <AccountSecurity />
      {error && <Notice>{error}</Notice>}
      <PrimaryButton type="button" pending={busy} onClick={() => void signOut()}>
        {busy ? 'Signing Out…' : 'Sign Out'}
      </PrimaryButton>
    </div>
  )
}
