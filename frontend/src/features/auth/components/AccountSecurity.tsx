import { useState } from 'react'
import type { FormEvent } from 'react'
import { Field, Notice, PrimaryButton } from '../../../components/auth/controls'
import { AuthApiError } from '../api/client'
import { errorMessage } from '../api/errors'
import type { AccountProfile, QueuedReceipt } from '../api/types'
import { useFormFeedback } from '../hooks/useFormFeedback'
import { useSession } from '../hooks/session-context'
import { checkEmail, maskPhone } from '../validation'
import { FormHeader, WaitingPeriod } from './content'
import { NewPasswordForm } from './NewPasswordForm'
import { VerifyCodeForm } from './VerifyCodeForm'

type Operation = 'email' | 'verify-email' | 'first-password' | 'change-password'
type Challenge = { receipt: QueuedReceipt; receivedAt: number }

export function AccountSecurity() {
  const { busy, isBusy, mutate } = useSession()
  const [profile, setProfile] = useState<AccountProfile>()
  const [operation, setOperation] = useState<Operation>()
  const [email, setEmail] = useState('')
  const [currentPassword, setCurrentPassword] = useState('')
  const [challenge, setChallenge] = useState<Challenge>()
  const [proof, setProof] = useState<string>()
  const [notice, setNotice] = useState<string>()
  const feedback = useFormFeedback()

  function choose(next?: Operation) {
    setOperation(next)
    setEmail(profile?.email ?? '')
    setCurrentPassword('')
    setChallenge(undefined)
    setProof(undefined)
    setNotice(undefined)
    feedback.reset()
  }

  async function open() {
    if (isBusy()) return
    setNotice(undefined)
    try {
      setProfile(await mutate((api) => api.profile()))
    } catch (error) {
      setNotice(errorMessage(error))
    }
  }

  async function submitEmail(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (isBusy() || feedback.wait) return
    const form = event.currentTarget
    const errors: Record<string, string> = {}
    const address = email.trim()
    const emailError = operation === 'email' ? checkEmail(address) : undefined
    if (emailError) errors.email = emailError
    if (!currentPassword) errors.current_password = 'Enter your current password.'
    if (Object.keys(errors).length) {
      feedback.reject(form, errors)
      return
    }
    feedback.reset()
    try {
      if (operation === 'email') {
        setProfile(await mutate((api) => api.changeEmail(address, currentPassword), 'authenticate'))
        choose()
        setNotice('Email saved.')
      } else {
        const receipt = await mutate((api) => api.startEmailOwnership(currentPassword))
        setCurrentPassword('')
        setChallenge({ receipt, receivedAt: Date.now() })
      }
    } catch (error) {
      if (error instanceof AuthApiError && error.code === 'invalid_credentials') {
        feedback.reject(form, { current_password: 'The current password is incorrect.' })
      } else {
        feedback.fail(form, error)
      }
    }
  }

  async function startFirstPassword() {
    if (isBusy()) return
    choose('first-password')
    try {
      const receipt = await mutate((api) => api.startFirstPassword())
      setChallenge({ receipt, receivedAt: Date.now() })
    } catch (error) {
      choose()
      setNotice(errorMessage(error))
    }
  }

  return (
    <section className="auth-form" aria-label="Account Security">
      {notice && <Notice tone="neutral">{notice}</Notice>}
      {!profile ? (
        <button type="button" className="text-button" disabled={busy} onClick={() => void open()}>Account Security</button>
      ) : challenge && operation === 'verify-email' ? (
        <VerifyCodeForm initialReceipt={challenge.receipt} receivedAt={challenge.receivedAt}
          title="Verify Your Email" destination={profile.email ?? ''} verifyLabel="Verify Email"
          onRestart={() => choose('verify-email')}
          onResend={({ challenge_id }) => mutate((api) => api.resendEmailOwnership(challenge_id))}
          onVerify={async ({ challenge_id }, code) => {
            setProfile(await mutate((api) => api.verifyEmailOwnership(challenge_id, code), 'authenticate'))
            choose()
            setNotice('Email verified for password recovery.')
          }} />
      ) : challenge && operation === 'first-password' && !proof ? (
        <VerifyCodeForm initialReceipt={challenge.receipt} receivedAt={challenge.receivedAt}
          title="Verify Your Phone" destination={maskPhone(profile.phone_number ?? '')}
          onRestart={() => choose()}
          onResend={({ challenge_id }) => mutate((api) => api.resendFirstPassword(challenge_id))}
          onVerify={async ({ challenge_id }, code) => {
            setProof((await mutate((api) => api.verifyFirstPassword(challenge_id, code))).proof)
          }} />
      ) : operation === 'change-password' || proof ? (
        <NewPasswordForm title={proof ? 'Set Your Password' : 'Change Password'}
          label={proof ? 'Set Password' : 'Change Password'} requireCurrentPassword={!proof}
          onRestart={proof ? () => choose() : undefined}
          onSave={async (password, confirmation, current) => {
            await mutate((api) => proof ? api.setPassword(proof, password, confirmation)
              : api.changePassword(current, password, confirmation), 'authenticate')
            setProfile({ ...profile, has_usable_password: true })
            choose()
            setNotice('Password saved.')
            try {
              setProfile(await mutate((api) => api.profile()))
            } catch {
              setNotice('Password saved. Refresh the page to check your account details.')
            }
          }} />
      ) : operation === 'email' || operation === 'verify-email' ? (
        <form className="auth-form" onSubmit={submitEmail} noValidate>
          <FormHeader title={operation === 'email' ? 'Edit Email' : 'Verify Email for Recovery'} />
          {operation === 'email' && <Field label="New email" name="email" type="email" autoComplete="email"
            value={email} required error={feedback.fields.email} readOnly={busy}
            onChange={(event) => { setEmail(event.currentTarget.value); feedback.clear('email') }} />}
          <Field label="Current password" name="current_password" type="password" autoComplete="current-password"
            value={currentPassword} required error={feedback.fields.current_password} readOnly={busy}
            onChange={(event) => { setCurrentPassword(event.currentTarget.value); feedback.clear('current_password') }} />
          {feedback.notice && <Notice>{feedback.notice}</Notice>}
          <PrimaryButton pending={busy} disabled={feedback.wait > 0}>
            {operation === 'email' ? 'Save Email' : 'Send Verification Code'}
          </PrimaryButton>
          <WaitingPeriod seconds={feedback.wait} />
        </form>
      ) : (
        <>
          <FormHeader title="Account Security" />
          {profile.email && <p>{profile.email} · {profile.has_verified_email ? 'Verified' : 'Unverified'}</p>}
          {!profile.has_verified_email && !profile.has_verified_phone &&
            <p>Without a verified email or phone, you cannot recover a forgotten password.</p>}
          {profile.has_usable_password ? (
            <>
              <button type="button" className="text-button" disabled={busy} onClick={() => choose('email')}>Edit Email</button>
              {profile.email && !profile.has_verified_email &&
                <button type="button" className="text-button" disabled={busy} onClick={() => choose('verify-email')}>Verify Email for Recovery</button>}
              <button type="button" className="text-button" disabled={busy} onClick={() => choose('change-password')}>Change Password</button>
            </>
          ) : (
            <>
              <p>Set a password using your verified phone before editing your email.</p>
              <button type="button" className="text-button" disabled={busy || !profile.has_verified_phone}
                onClick={() => void startFirstPassword()}>Set Password</button>
            </>
          )}
        </>
      )}
      {profile && operation && <button type="button" className="text-button" disabled={busy} onClick={() => choose()}>Back to Account Security</button>}
    </section>
  )
}
