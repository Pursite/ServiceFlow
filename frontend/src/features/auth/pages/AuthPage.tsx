import { useEffect, useState } from 'react'
import { useLocation, useNavigate } from 'react-router'
import { MethodSelector, Notice } from '../../../components/auth/controls'
import { AuthClient } from '../api/client'
import type { FlowReceipt, RecoveryOptions, VerificationContact } from '../api/types'
import { authAvailability, phoneOtpUnavailableMessage } from '../availability'
import { AccountNavigation, FormHeader } from '../components/content'
import { EmailForm } from '../components/EmailForm'
import { NewPasswordForm } from '../components/NewPasswordForm'
import { StartCodeForm } from '../components/StartCodeForm'
import { VerifyCodeForm } from '../components/VerifyCodeForm'
import { useSession } from '../hooks/session-context'
import { maskPhone } from '../validation'

type Method = 'email' | 'phone'
type Verification = { contact: VerificationContact; receipt: FlowReceipt; receivedAt: number }

export function AuthPage({ route }: { route: 'login' | 'signup' | 'recovery' }) {
  const [selectedMethod, setMethod] = useState<Method>()
  const [verification, setStep] = useState<Verification>()
  const [contactDraft, setContactDraft] = useState('')
  const [proof, setProof] = useState<string>()
  const [options, setOptions] = useState<RecoveryOptions>()
  const { busy, mutate } = useSession()
  const navigate = useNavigate()
  const location = useLocation()
  const recovery = route === 'recovery'
  const signup = route === 'signup'
  const emailEnabled = !recovery || options?.email_available === true
  const phoneEnabled = recovery ? options?.phone_available === true : authAvailability.phoneOtpPublicEnabled
  const method = selectedMethod && (selectedMethod === 'email' ? emailEnabled : phoneEnabled)
    ? selectedMethod : emailEnabled || !phoneEnabled ? 'email' : 'phone'
  const methodEnabled = method === 'email' ? emailEnabled : phoneEnabled
  const step = methodEnabled && (recovery || phoneEnabled) ? verification : undefined

  useEffect(() => {
    if (!recovery) return
    let active = true
    void new AuthClient().recoveryOptions().then(
      (value) => { if (active) setOptions(value) },
      () => { if (active) setOptions({ email_available: false, phone_available: false }) },
    )
    return () => { active = false }
  }, [recovery])

  function selectMethod(next: Method) {
    if (next === method || !(next === 'email' ? emailEnabled : phoneEnabled)) return
    setMethod(next)
    setStep(undefined)
    setProof(undefined)
    setContactDraft('')
  }

  function startVerification(contact: VerificationContact, receipt: FlowReceipt) {
    if (methodEnabled) setStep({ contact, receipt, receivedAt: Date.now() })
  }

  function restart() {
    const contact = step?.contact
    if (contact?.kind === 'phone') setContactDraft(contact.phone_number)
    if (contact?.kind === 'recovery') {
      setContactDraft(contact.contact.channel === 'email' ? contact.contact.email : contact.contact.phone_number)
    }
    setStep(undefined)
    setProof(undefined)
  }

  const contact = step?.contact
  const phone = contact?.kind === 'phone' || (contact?.kind === 'recovery' && contact.contact.channel === 'sms')
  const destination = contact?.kind === 'phone'
    ? maskPhone(contact.phone_number)
    : contact?.kind === 'recovery'
      ? contact.contact.channel === 'email' ? contact.contact.email : maskPhone(contact.contact.phone_number)
      : ''

  return (
    <>
      <MethodSelector<Method>
        label={recovery ? 'Recovery method' : signup ? 'Registration method' : 'Sign-in method'}
        active={method}
        options={[
          { value: 'email', label: recovery ? 'Recover with Email' : signup ? 'Email' : 'Email & Password',
            unavailable: emailEnabled ? undefined : phoneOtpUnavailableMessage },
          { value: 'phone', label: recovery ? 'Recover with Phone' : 'Phone OTP',
            unavailable: phoneEnabled ? undefined : phoneOtpUnavailableMessage },
        ]}
        onChange={selectMethod}
        disabled={busy}
      />
      <div className="card-content" data-step={step ? 'verify' : method === 'phone' || recovery ? 'start' : 'email'}>
        {!methodEnabled ? (
          <>
            <FormHeader title="Forgot Password?" />
            <Notice tone="neutral">{options ? 'Password recovery is currently unavailable.' : 'Checking recovery options…'}</Notice>
          </>
        ) : step && contact?.kind === 'recovery' && proof ? (
          <NewPasswordForm title="Reset Your Password" label="Reset Password" onRestart={restart}
            onSave={async (password, confirmation) => {
              await mutate((api) => api.resetPassword(contact.contact.channel, step.receipt.flow_id, proof, password, confirmation), 'anonymous')
              setProof(undefined)
              navigate('/login', { replace: true, state: { passwordUpdated: true } })
            }} />
        ) : step && contact ? (
          <VerifyCodeForm initialReceipt={step.receipt} receivedAt={step.receivedAt} destination={destination}
            title={recovery ? 'Verify Your Recovery Code' : 'Verify Your Phone'}
            restartLabel={phone ? 'Change Phone Number' : 'Change Email Address'} onRestart={restart}
            onResend={(receipt) => mutate((api) => api.resend(contact, receipt))}
            onVerify={async (receipt, code) => {
              if (contact.kind === 'recovery') {
                const verified = await mutate((api) => api.verifyRecovery(contact.contact, receipt, code))
                setProof(verified.proof)
              } else {
                await mutate((api) => api.verify(contact, receipt, code), 'authenticate')
              }
            }} />
        ) : !recovery && method === 'email' ? (
          <>
            {!signup && location.state?.passwordUpdated && <Notice tone="neutral">Your password has been reset. Sign in with your new password.</Notice>}
            <EmailForm signup={signup} />
          </>
        ) : (
          <StartCodeForm key={method}
            purpose={recovery ? (method === 'email' ? 'email-recovery' : 'sms-recovery') : signup ? 'phone-signup' : 'phone-login'}
            initialContact={contactDraft} onStarted={startVerification} />
        )}
      </div>
      <AccountNavigation route={route} />
    </>
  )
}
