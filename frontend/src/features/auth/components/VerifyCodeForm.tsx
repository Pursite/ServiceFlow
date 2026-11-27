import { RotateCw } from 'lucide-react'
import { useId, useState } from 'react'
import type { FormEvent } from 'react'
import { Field, Notice, PrimaryButton } from '../../../components/auth/controls'
import { blankOtp, OtpInput } from '../../../components/auth/OtpInput'
import { AuthApiError } from '../api/client'
import { errorMessage, expiredCode, invalidCode } from '../api/errors'
import type { FlowReceipt, VerificationContact } from '../api/types'
import { useSession } from '../hooks/session-context'
import { countdownLabel, useCountdown } from '../hooks/useCountdown'
import { useFormFeedback } from '../hooks/useFormFeedback'
import { checkPasswords, maskPhone, passwordHint } from '../validation'
import { FormHeader, WaitingPeriod } from './content'

// Accounts enforces 60 seconds per destination and purpose. expires_in describes the code.
const resendCooldown = 60_000

export type Verification = {
  contact: VerificationContact
  receipt: FlowReceipt
  receivedAt: number
}

export function VerifyCodeForm({ verification, onRestart, onRecovered }: {
  verification: Verification
  onRestart: () => void
  onRecovered?: () => void
}) {
  const { contact } = verification
  const [receipt, setReceipt] = useState(verification.receipt)
  const [expiresAt, setExpiresAt] = useState(verification.receivedAt + receipt.expires_in * 1000)
  const [resendAt, setResendAt] = useState(verification.receivedAt + resendCooldown)
  const [digits, setDigits] = useState(blankOtp)
  const [focusRequest, setFocusRequest] = useState(0)
  const [codeError, setCodeError] = useState<string>()
  const [resendError, setResendError] = useState<string>()
  const [confirmation, setConfirmation] = useState<string>()
  const [mustRestart, setMustRestart] = useState(false)
  const [pending, setPending] = useState<'verify' | 'resend'>()
  const [password, setPassword] = useState('')
  const [confirmPassword, setConfirmPassword] = useState('')
  const otpMessageId = useId()
  const { busy, isBusy, mutate } = useSession()
  const feedback = useFormFeedback()
  const resendWait = useCountdown(resendAt)
  const remaining = useCountdown(expiresAt)

  const recovery = contact.kind === 'recovery'
  const phone = contact.kind === 'phone' || (recovery && contact.contact.channel === 'sms')
  const destination = contact.kind === 'phone'
    ? maskPhone(contact.phone_number)
    : contact.kind === 'registration'
      ? contact.email
      : contact.contact.channel === 'email' ? contact.contact.email : maskPhone(contact.contact.phone_number)
  const title = recovery ? 'Reset Your Password' : phone ? 'Verify Your Phone' : 'Verify Your Email'
  const verifyLabel = recovery ? 'Reset Password' : phone ? 'Verify Code' : 'Verify Email'
  const otpIssue = !remaining && !mustRestart ? expiredCode : codeError

  async function verify(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (isBusy() || mustRestart || !remaining || feedback.wait) return
    const form = event.currentTarget
    const code = digits.join('')
    if (code.length !== 6) {
      setCodeError('Enter the six-digit verification code.')
      setFocusRequest((value) => value + 1)
      return
    }
    if (contact.kind === 'recovery') {
      const errors = checkPasswords(password, confirmPassword, 'new_password')
      if (Object.keys(errors).length) {
        feedback.reject(form, errors)
        return
      }
    }

    feedback.reset()
    setCodeError(undefined)
    setResendError(undefined)
    setConfirmation(undefined)
    setPending('verify')
    try {
      if (contact.kind === 'recovery') {
        await mutate((api) => api.resetPassword(contact.contact, receipt, code, password, confirmPassword), 'anonymous')
        onRecovered?.()
      } else {
        await mutate((api) => api.verify(contact, receipt, code), 'authenticate')
      }
    } catch (error) {
      if (error instanceof AuthApiError && (error.code === 'invalid_otp' || error.fields.code)) {
        setCodeError(error.code === 'invalid_otp' ? invalidCode : 'Enter the six-digit verification code.')
        setFocusRequest((value) => value + 1)
      } else {
        feedback.fail(form, error, 'new_password')
        if (error instanceof AuthApiError && ['invalid_flow', 'invalid_challenge'].includes(error.code)) setMustRestart(true)
      }
    } finally {
      setPending(undefined)
    }
  }

  async function resend() {
    if (isBusy() || mustRestart || resendWait) return
    setResendError(undefined)
    setConfirmation(undefined)
    setPending('resend')
    try {
      const replaced = await mutate((api) => api.resend(contact, receipt))
      const now = Date.now()
      setReceipt(replaced)
      setExpiresAt(now + replaced.expires_in * 1000)
      setResendAt(now + resendCooldown)
      setDigits(blankOtp())
      setCodeError(undefined)
      feedback.reset()
      setFocusRequest((value) => value + 1)
      setConfirmation('A new code has been requested.')
    } catch (error) {
      setResendError(errorMessage(error))
      if (error instanceof AuthApiError) {
        if (error.status === 429 && error.retryAfter) setResendAt(Date.now() + error.retryAfter * 1000)
        if (['invalid_flow', 'invalid_challenge'].includes(error.code)) setMustRestart(true)
      }
    } finally {
      setPending(undefined)
    }
  }

  return (
    <>
      <FormHeader title={title}>
        Enter the six-digit code sent to <strong className="destination"><bdi>{destination}</bdi></strong>
        {recovery && <> and choose a new password.</>}
      </FormHeader>
      <form className={recovery ? 'auth-form verification-form recovery-form' : 'auth-form verification-form'} noValidate onSubmit={verify}>
        <OtpInput digits={digits} onChange={(next) => { setDigits(next); setCodeError(undefined) }}
          focusRequest={focusRequest} invalid={Boolean(otpIssue)} describedBy={otpIssue ? otpMessageId : undefined}
          readOnly={busy || mustRestart} />
        {otpIssue && <Notice id={otpMessageId}>{otpIssue}</Notice>}
        {recovery && (
          <div className="reset-password-fields">
            <Field label="New password" name="new_password" type="password" autoComplete="new-password" required
              value={password} hint={passwordHint} error={feedback.fields.new_password} readOnly={Boolean(pending)}
              onChange={(event) => { setPassword(event.currentTarget.value); feedback.clear('new_password'); feedback.clear('confirm_password') }} />
            <Field label="Confirm password" name="confirm_password" type="password" autoComplete="new-password" required
              value={confirmPassword} error={feedback.fields.confirm_password} readOnly={Boolean(pending)}
              onChange={(event) => { setConfirmPassword(event.currentTarget.value); feedback.clear('confirm_password') }} />
          </div>
        )}
        {feedback.notice && <Notice>{feedback.notice}</Notice>}
        <div className="form-actions">
          <PrimaryButton pending={pending === 'verify'} disabled={busy || mustRestart || !remaining || feedback.wait > 0}>
            {pending === 'verify' ? (recovery ? 'Resetting Password…' : 'Verifying…') : verifyLabel}
          </PrimaryButton>
          <WaitingPeriod seconds={feedback.wait} />
          <div className="verification-actions">
            <button className="resend-button" type="button" onClick={() => void resend()} disabled={busy || mustRestart || resendWait > 0}>
              <RotateCw size={17} aria-hidden="true" />
              {pending === 'resend' ? 'Requesting Code…' : resendWait ? 'Resend Code in ' + countdownLabel(resendWait) : 'Resend Code'}
            </button>
            <button type="button" className="text-button" onClick={onRestart} disabled={busy}>
              {mustRestart ? 'Start Again' : phone ? 'Change Phone Number' : 'Change Email Address'}
            </button>
          </div>
          {resendError && <Notice>{resendError}</Notice>}
          {confirmation && <Notice tone="neutral">{confirmation}</Notice>}
        </div>
      </form>
    </>
  )
}
