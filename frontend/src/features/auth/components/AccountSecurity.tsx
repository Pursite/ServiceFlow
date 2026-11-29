import { tr } from '../../../i18n'
import { useTranslation } from 'react-i18next'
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
  useTranslation()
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
    if (!currentPassword) errors.current_password = tr('auth:enter_your_current_password')
    if (Object.keys(errors).length) {
      feedback.reject(form, errors)
      return
    }
    feedback.reset()
    try {
      if (operation === 'email') {
        setProfile(await mutate((api) => api.changeEmail(address, currentPassword), 'authenticate'))
        choose()
        setNotice(tr('auth:email_saved'))
      } else {
        const receipt = await mutate((api) => api.startEmailOwnership(currentPassword))
        setCurrentPassword('')
        setChallenge({ receipt, receivedAt: Date.now() })
      }
    } catch (error) {
      if (error instanceof AuthApiError && error.code === 'invalid_credentials') {
        feedback.reject(form, { current_password: tr('auth:the_current_password_is_incorrect') })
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
    <section className="auth-form" aria-label={tr('auth:account_security')}>
      {notice && <Notice tone="neutral">{notice}</Notice>}
      {!profile ? (
        <button type="button" className="text-button" disabled={busy} onClick={() => void open()}>{tr('auth:account_security')}</button>
      ) : challenge && operation === 'verify-email' ? (
        <VerifyCodeForm initialReceipt={challenge.receipt} receivedAt={challenge.receivedAt}
          title={tr('auth:verify_your_email')} destination={profile.email ?? ''} verifyLabel={tr('auth:verify_email')}
          onRestart={() => choose('verify-email')}
          onResend={({ challenge_id }) => mutate((api) => api.resendEmailOwnership(challenge_id))}
          onVerify={async ({ challenge_id }, code) => {
            setProfile(await mutate((api) => api.verifyEmailOwnership(challenge_id, code), 'authenticate'))
            choose()
            setNotice(tr('auth:email_verified_for_password_recovery'))
          }} />
      ) : challenge && operation === 'first-password' && !proof ? (
        <VerifyCodeForm initialReceipt={challenge.receipt} receivedAt={challenge.receivedAt}
          title={tr('auth:verify_your_phone')} destination={maskPhone(profile.phone_number ?? '')}
          onRestart={() => choose()}
          onResend={({ challenge_id }) => mutate((api) => api.resendFirstPassword(challenge_id))}
          onVerify={async ({ challenge_id }, code) => {
            setProof((await mutate((api) => api.verifyFirstPassword(challenge_id, code))).proof)
          }} />
      ) : operation === 'change-password' || proof ? (
        <NewPasswordForm title={proof ? tr('auth:set_your_password') : tr('auth:change_password')}
          label={proof ? tr('auth:set_password') : tr('auth:change_password')} requireCurrentPassword={!proof}
          onRestart={proof ? () => choose() : undefined}
          onSave={async (password, confirmation, current) => {
            await mutate((api) => proof ? api.setPassword(proof, password, confirmation)
              : api.changePassword(current, password, confirmation), 'authenticate')
            setProfile({ ...profile, has_usable_password: true })
            choose()
            setNotice(tr('auth:password_saved'))
            try {
              setProfile(await mutate((api) => api.profile()))
            } catch {
              setNotice(tr('auth:password_saved_refresh_the_page_to_check_your'))
            }
          }} />
      ) : operation === 'email' || operation === 'verify-email' ? (
        <form className="auth-form" onSubmit={submitEmail} noValidate>
          <FormHeader title={operation === 'email' ? tr('auth:edit_email') : tr('auth:verify_email_for_recovery')} />
          {operation === 'email' && <Field label={tr('auth:new_email')} name="email" type="email" autoComplete="email"
            value={email} required error={feedback.fields.email} readOnly={busy}
            onChange={(event) => { setEmail(event.currentTarget.value); feedback.clear('email') }} />}
          <Field label={tr('auth:current_password')} name="current_password" type="password" autoComplete="current-password"
            value={currentPassword} required error={feedback.fields.current_password} readOnly={busy}
            onChange={(event) => { setCurrentPassword(event.currentTarget.value); feedback.clear('current_password') }} />
          {feedback.notice && <Notice>{feedback.notice}</Notice>}
          <PrimaryButton pending={busy} disabled={feedback.wait > 0}>
            {operation === 'email' ? tr('auth:save_email') : tr('auth:send_verification_code')}
          </PrimaryButton>
          <WaitingPeriod seconds={feedback.wait} />
        </form>
      ) : (
        <>
          <FormHeader title={tr('auth:account_security')} />
          {profile.email && <p><bdi dir="ltr">{profile.email}</bdi> · {profile.has_verified_email ? tr('auth:verified') : tr('auth:unverified')}</p>}
          {!profile.has_verified_email && !profile.has_verified_phone &&
            <p>{tr('auth:without_a_verified_email_or_phone_you_cannot')}</p>}
          {profile.has_usable_password ? (
            <>
              <button type="button" className="text-button" disabled={busy} onClick={() => choose('email')}>{tr('auth:edit_email')}</button>
              {profile.email && !profile.has_verified_email &&
                <button type="button" className="text-button" disabled={busy} onClick={() => choose('verify-email')}>{tr('auth:verify_email_for_recovery')}</button>}
              <button type="button" className="text-button" disabled={busy} onClick={() => choose('change-password')}>{tr('auth:change_password')}</button>
            </>
          ) : (
            <>
              <p>{tr('auth:set_a_password_using_your_verified_phone_before')}</p>
              <button type="button" className="text-button" disabled={busy || !profile.has_verified_phone}
                onClick={() => void startFirstPassword()}>{tr('auth:set_password')}</button>
            </>
          )}
        </>
      )}
      {profile && operation && <button type="button" className="text-button" disabled={busy} onClick={() => choose()}>{tr('auth:back_to_account_security')}</button>}
    </section>
  )
}
