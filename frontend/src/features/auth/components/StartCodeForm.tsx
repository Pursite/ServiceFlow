import { useState } from 'react'
import type { FormEvent } from 'react'
import type { CountryCode } from 'libphonenumber-js/min'
import { Field, Notice, PhoneField, PrimaryButton } from '../../../components/auth/controls'
import type { FlowReceipt, VerificationContact } from '../api/types'
import { useFormFeedback } from '../hooks/useFormFeedback'
import { useSession } from '../hooks/session-context'
import { checkEmail, internationalPhone } from '../validation'
import { FormHeader, WaitingPeriod } from './content'

type Purpose = 'phone-login' | 'phone-signup' | 'email-recovery' | 'sms-recovery'

export function StartCodeForm({ purpose, initialContact = '', onStarted }: {
  purpose: Purpose
  initialContact?: string
  onStarted: (contact: VerificationContact, receipt: FlowReceipt) => void
}) {
  const [contact, setContact] = useState(initialContact)
  const [country, setCountry] = useState<CountryCode>('US')
  const [pending, setPending] = useState(false)
  const feedback = useFormFeedback()
  const { busy, isBusy, mutate } = useSession()
  const email = purpose === 'email-recovery'
  const recovery = email || purpose === 'sms-recovery'
  const title = recovery ? 'Forgot Password?' : purpose === 'phone-signup' ? 'Create Account with Phone' : 'Sign In with Phone'

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (isBusy() || feedback.wait) return
    const form = event.currentTarget
    const value = contact.trim()
    const phone = email ? undefined : internationalPhone(value, country)
    const error = email ? checkEmail(value) : phone ? undefined : 'Enter a valid international phone number.'
    if (error) {
      feedback.reject(form, { [email ? 'email' : 'phone_number']: error })
      return
    }

    let target: VerificationContact
    if (email) target = { kind: 'recovery', contact: { channel: 'email', email: value } }
    else if (phone && recovery) target = { kind: 'recovery', contact: { channel: 'sms', phone_number: phone } }
    else if (phone) target = { kind: 'phone', phone_number: phone }
    else return

    feedback.reset()
    setPending(true)
    try {
      const receipt = await mutate((api) => target.kind === 'phone'
        ? api.startPhone(target.phone_number)
        : api.startRecovery(target.contact))
      onStarted(target, receipt)
    } catch (error) {
      feedback.fail(form, error)
    } finally {
      setPending(false)
    }
  }

  return (
    <>
      <FormHeader title={title}>
        {recovery
          ? (email ? 'Enter the verified email address associated with your account.' : 'Use your verified phone number if your account has no verified email.')
          : 'Enter your phone number to receive a verification code.'}
      </FormHeader>
      <form className="auth-form start-form" noValidate onSubmit={submit}>
        {email ? (
          <Field label="Email" name="email" type="email" autoComplete="email" autoCapitalize="none" spellCheck={false}
            required maxLength={254} placeholder="Enter your email address" value={contact} error={feedback.fields.email}
            readOnly={pending} onChange={(event) => { setContact(event.currentTarget.value); feedback.clear('email') }} />
        ) : (
          <PhoneField country={country} onCountryChange={(next) => { setCountry(next); feedback.clear('phone_number') }}
            placeholder={country === 'US' ? '(201) 555-0123' : 'Enter your phone number'}
            value={contact} error={feedback.fields.phone_number} readOnly={pending}
            onChange={(event) => { setContact(event.currentTarget.value); feedback.clear('phone_number') }} />
        )}
        {feedback.notice && <Notice>{feedback.notice}</Notice>}
        <div className="form-actions">
          <PrimaryButton pending={pending} disabled={busy || feedback.wait > 0}>
            {pending ? 'Requesting Code…' : 'Send Verification Code'}
          </PrimaryButton>
          <WaitingPeriod seconds={feedback.wait} />
        </div>
      </form>
    </>
  )
}
