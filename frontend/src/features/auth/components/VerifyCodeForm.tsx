import { tr } from '../../../i18n'
import { useTranslation } from 'react-i18next'
import { RotateCw } from 'lucide-react'
import { useId, useState } from 'react'
import type { FormEvent } from 'react'
import { Notice, PrimaryButton } from '../../../components/auth/controls'
import { blankOtp, OtpInput } from '../../../components/auth/OtpInput'
import { AuthApiError } from '../api/client'
import { errorMessage, expiredCode, invalidCode } from '../api/errors'
import type { QueuedReceipt } from '../api/types'
import { useSession } from '../hooks/session-context'
import { countdownLabel, useCountdown } from '../hooks/useCountdown'
import { useFormFeedback } from '../hooks/useFormFeedback'
import { FormHeader, WaitingPeriod } from './content'

// Accounts enforces 60 seconds per destination and purpose. expires_in describes the code.
const resendCooldown = 60_000

export function VerifyCodeForm<T extends QueuedReceipt>({
  initialReceipt, receivedAt, destination, title, verifyLabel = tr('auth:verify_code'),
  restartLabel = tr('auth:start_again'), onVerify, onResend, onRestart,
}: {
  initialReceipt: T
  receivedAt: number
  destination: string
  title: string
  verifyLabel?: string
  restartLabel?: string
  onVerify: (receipt: T, code: string) => Promise<void>
  onResend: (receipt: T) => Promise<T>
  onRestart: () => void
}) {
  useTranslation()
  const [receipt, setReceipt] = useState(initialReceipt)
  const [expiresAt, setExpiresAt] = useState(receivedAt + receipt.expires_in * 1000)
  const [resendAt, setResendAt] = useState(receivedAt + resendCooldown)
  const [digits, setDigits] = useState(blankOtp)
  const [focusRequest, setFocusRequest] = useState(0)
  const [codeError, setCodeError] = useState<string>()
  const [resendError, setResendError] = useState<string>()
  const [confirmation, setConfirmation] = useState<string>()
  const [mustRestart, setMustRestart] = useState(false)
  const [pending, setPending] = useState<'verify' | 'resend'>()
  const otpMessageId = useId()
  const { busy, isBusy } = useSession()
  const feedback = useFormFeedback()
  const resendWait = useCountdown(resendAt)
  const remaining = useCountdown(expiresAt)

  const otpIssue = !remaining && !mustRestart ? expiredCode() : codeError

  async function verify(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (isBusy() || mustRestart || !remaining || feedback.wait) return
    const form = event.currentTarget
    const code = digits.join('')
    if (code.length !== 6) {
      setCodeError(tr('auth:enter_the_six_digit_verification_code'))
      setFocusRequest((value) => value + 1)
      return
    }
    feedback.reset()
    setCodeError(undefined)
    setResendError(undefined)
    setConfirmation(undefined)
    setPending('verify')
    try {
      await onVerify(receipt, code)
    } catch (error) {
      if (error instanceof AuthApiError && (error.code === 'invalid_otp' || error.fields.code)) {
        setCodeError(error.code === 'invalid_otp' ? invalidCode() : tr('auth:enter_the_six_digit_verification_code'))
        setFocusRequest((value) => value + 1)
      } else {
        feedback.fail(form, error)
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
      const replaced = await onResend(receipt)
      const now = Date.now()
      setReceipt(replaced)
      setExpiresAt(now + replaced.expires_in * 1000)
      setResendAt(now + resendCooldown)
      setDigits(blankOtp())
      setCodeError(undefined)
      feedback.reset()
      setFocusRequest((value) => value + 1)
      setConfirmation(tr('auth:a_new_code_has_been_requested'))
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

  const [destinationPrefix, destinationSuffix] = tr('auth:code_destination', { destination: '\uFFFC' }).split('\uFFFC')

  return (
    <>
      <FormHeader title={title}>
        {destinationPrefix}<bdi dir="ltr" className="destination">{destination}</bdi>{destinationSuffix}
      </FormHeader>
      <form className="auth-form verification-form" noValidate onSubmit={verify}>
        <OtpInput digits={digits} onChange={(next) => { setDigits(next); setCodeError(undefined) }}
          focusRequest={focusRequest} invalid={Boolean(otpIssue)} describedBy={otpIssue ? otpMessageId : undefined}
          readOnly={busy || mustRestart} />
        {otpIssue && <Notice id={otpMessageId}>{otpIssue}</Notice>}
        {feedback.notice && <Notice>{feedback.notice}</Notice>}
        <div className="form-actions">
          <PrimaryButton pending={pending === 'verify'} disabled={busy || mustRestart || !remaining || feedback.wait > 0}>
            {pending === 'verify' ? tr('auth:verifying') : verifyLabel}
          </PrimaryButton>
          <WaitingPeriod seconds={feedback.wait} />
          <div className="verification-actions">
            <button className="resend-button" type="button" onClick={() => void resend()} disabled={busy || mustRestart || resendWait > 0}>
              <RotateCw size={17} aria-hidden="true" />
              {pending === 'resend' ? tr('auth:requesting_code') : resendWait ? tr('auth:resend_timer', { time: countdownLabel(resendWait) }) : tr('auth:resend_code')}
            </button>
            <button type="button" className="text-button" onClick={onRestart} disabled={busy}>
              {mustRestart ? tr('auth:start_again') : restartLabel}
            </button>
          </div>
          {resendError && <Notice>{resendError}</Notice>}
          {confirmation && <Notice tone="neutral">{confirmation}</Notice>}
        </div>
      </form>
    </>
  )
}
