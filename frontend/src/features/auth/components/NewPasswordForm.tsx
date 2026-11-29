import { tr } from '../../../i18n'
import { useTranslation } from 'react-i18next'
import { useState } from 'react'
import type { FormEvent } from 'react'
import { Field, Notice, PrimaryButton } from '../../../components/auth/controls'
import { AuthApiError } from '../api/client'
import { useFormFeedback } from '../hooks/useFormFeedback'
import { useSession } from '../hooks/session-context'
import { checkPasswords } from '../validation'
import { FormHeader, WaitingPeriod } from './content'

export function NewPasswordForm({ title, label, requireCurrentPassword = false, onSave, onRestart }: {
  title: string
  label: string
  requireCurrentPassword?: boolean
  onSave: (password: string, confirmation: string, currentPassword: string) => Promise<void>
  onRestart?: () => void
}) {
  useTranslation()
  const [currentPassword, setCurrentPassword] = useState('')
  const [password, setPassword] = useState('')
  const [confirmation, setConfirmation] = useState('')
  const [expired, setExpired] = useState(false)
  const { busy, isBusy } = useSession()
  const feedback = useFormFeedback()

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (isBusy() || feedback.wait || expired) return
    const form = event.currentTarget
    const errors = checkPasswords(password, confirmation, 'new_password')
    if (requireCurrentPassword && !currentPassword) errors.current_password = tr('auth:enter_your_current_password')
    if (Object.keys(errors).length) {
      feedback.reject(form, errors)
      return
    }
    feedback.reset()
    try {
      await onSave(password, confirmation, currentPassword)
      setCurrentPassword('')
      setPassword('')
      setConfirmation('')
    } catch (error) {
      if (requireCurrentPassword && error instanceof AuthApiError && error.code === 'invalid_credentials') {
        feedback.reject(form, { current_password: tr('auth:the_current_password_is_incorrect') })
      } else {
        feedback.fail(form, error, 'new_password')
      }
      if (error instanceof AuthApiError && error.code === 'invalid_proof') setExpired(true)
    }
  }

  return (
    <form className="auth-form recovery-form" onSubmit={submit} noValidate>
      <FormHeader title={title} />
      {requireCurrentPassword && (
        <Field label={tr('auth:current_password')} name="current_password" type="password" autoComplete="current-password" required
          value={currentPassword} error={feedback.fields.current_password} readOnly={busy}
          onChange={(event) => { setCurrentPassword(event.currentTarget.value); feedback.clear('current_password') }} />
      )}
      <div className="reset-password-fields">
        <Field label={tr('auth:new_password')} name="new_password" type="password" autoComplete="new-password" required
          value={password} hint={tr('auth:use_15_128_characters_avoid_common_or_entirely')} error={feedback.fields.new_password} readOnly={busy}
          onChange={(event) => { setPassword(event.currentTarget.value); feedback.clear('new_password'); feedback.clear('confirm_password') }} />
        <Field label={tr('auth:confirm_password')} name="confirm_password" type="password" autoComplete="new-password" required
          value={confirmation} error={feedback.fields.confirm_password} readOnly={busy}
          onChange={(event) => { setConfirmation(event.currentTarget.value); feedback.clear('confirm_password') }} />
      </div>
      {feedback.notice && <Notice>{feedback.notice}</Notice>}
      <PrimaryButton pending={busy} disabled={expired || feedback.wait > 0}>{label}</PrimaryButton>
      <WaitingPeriod seconds={feedback.wait} />
      {onRestart && <button type="button" className="text-button" disabled={busy} onClick={onRestart}>{tr('auth:start_again')}</button>}
    </form>
  )
}
