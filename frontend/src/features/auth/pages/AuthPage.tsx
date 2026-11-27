import { useState } from 'react'
import { MethodSelector, Notice } from '../../../components/auth/controls'
import type { FlowReceipt, VerificationContact } from '../api/types'
import { authAvailability, isPhoneOtpContact, phoneOtpUnavailableMessage } from '../availability'
import { AccountNavigation, FormHeader } from '../components/content'
import { EmailForm } from '../components/EmailForm'
import { StartCodeForm } from '../components/StartCodeForm'
import { VerifyCodeForm } from '../components/VerifyCodeForm'
import type { Verification } from '../components/VerifyCodeForm'
import { useSession } from '../hooks/session-context'

type Method = 'email' | 'phone'

const loginMethods = [
  { value: 'email', label: 'Email & Password' },
  { value: 'phone', label: 'Phone OTP' },
] as const

const signupMethods = [
  { value: 'email', label: 'Email' },
  { value: 'phone', label: 'Phone OTP' },
] as const

const recoveryMethods = [
  { value: 'email', label: 'Email' },
  { value: 'phone', label: 'Phone' },
] as const

export function AuthPage({ route }: { route: 'login' | 'signup' | 'recovery' }) {
  const [selectedMethod, setMethod] = useState<Method>('email')
  const [verification, setStep] = useState<Verification>()
  const [contactDraft, setContactDraft] = useState('')
  const [recovered, setRecovered] = useState(false)
  const { busy } = useSession()
  const recovery = route === 'recovery'
  const signup = route === 'signup'
  const { phoneOtpPublicEnabled } = authAvailability
  const method = phoneOtpPublicEnabled ? selectedMethod : 'email'
  const step = verification && (phoneOtpPublicEnabled || !isPhoneOtpContact(verification.contact)) ? verification : undefined
  const initialContact = selectedMethod === method ? contactDraft : ''
  const methods = recovery ? recoveryMethods : signup ? signupMethods : loginMethods

  function selectMethod(next: Method) {
    if (next === method || (next === 'phone' && !phoneOtpPublicEnabled)) return
    setMethod(next)
    setStep(undefined)
    setContactDraft('')
  }

  function startVerification(contact: VerificationContact, receipt: FlowReceipt) {
    if (!authAvailability.phoneOtpPublicEnabled && isPhoneOtpContact(contact)) return
    setStep({ contact, receipt, receivedAt: Date.now() })
  }

  function restart() {
    const contact = step?.contact
    if (contact?.kind === 'phone') setContactDraft(contact.phone_number)
    if (contact?.kind === 'registration') setContactDraft(contact.email)
    if (contact?.kind === 'recovery') {
      setContactDraft(contact.contact.channel === 'email' ? contact.contact.email : contact.contact.phone_number)
    }
    setStep(undefined)
  }

  return (
    <>
      {!recovered && (
        <MethodSelector<Method>
          label={recovery ? 'Recovery method' : signup ? 'Registration method' : 'Sign-in method'}
          active={method}
          options={methods.map((option) => ({
            ...option,
            unavailable: option.value === 'phone' && !phoneOtpPublicEnabled ? phoneOtpUnavailableMessage : undefined,
          }))}
          onChange={selectMethod}
          disabled={busy}
        />
      )}
      <div className="card-content" data-step={step ? 'verify' : method === 'phone' || recovery ? 'start' : 'email'}>
        {recovered ? (
          <>
            <FormHeader title="Password Updated" />
            <Notice tone="neutral">Your password has been reset. Sign in with your new password.</Notice>
          </>
        ) : step ? (
          <VerifyCodeForm verification={step} onRestart={restart} onRecovered={() => {
            setStep(undefined)
            setContactDraft('')
            setRecovered(true)
          }} />
        ) : !recovery && method === 'email' ? (
          <EmailForm signup={signup} initialEmail={initialContact}
            onRegistered={(email, receipt) => startVerification({ kind: 'registration', email }, receipt)} />
        ) : (
          <StartCodeForm
            key={method}
            purpose={recovery ? (method === 'email' ? 'email-recovery' : 'sms-recovery') : signup ? 'phone-signup' : 'phone-login'}
            initialContact={initialContact}
            onStarted={startVerification}
          />
        )}
      </div>
      <AccountNavigation route={route} />
    </>
  )
}
