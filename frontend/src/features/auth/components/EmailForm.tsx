import { useLocation } from 'react-router'
import { authDestination, returnPath } from '../../../app/return-path'
import { tr } from '../../../i18n'
import { useTranslation } from 'react-i18next'
import { useId, useState } from 'react'
import type { FormEvent } from 'react'
import { Link } from 'react-router'
import { Field, Notice, PrimaryButton } from '../../../components/auth/controls'
import { AnonymousSessionConflict } from '../api/errors'
import { useFormFeedback } from '../hooks/useFormFeedback'
import { useSession } from '../hooks/session-context'
import { checkEmail, checkPasswords } from '../validation'
import { FormHeader, WaitingPeriod } from './content'

export function EmailForm({ signup, initialEmail = '' }: {
  signup: boolean
  initialEmail?: string
}) {
  useTranslation()
  const destination = returnPath(useLocation().search)
  const [email, setEmail] = useState(initialEmail)
  const [password, setPassword] = useState('')
  const [confirmation, setConfirmation] = useState('')
  const [pending, setPending] = useState(false)
  const [freshSession, setFreshSession] = useState<'needed' | 'starting' | 'ready'>()
  const conflictNoticeId = useId()
  const feedback = useFormFeedback()
  const { busy, isBusy, mutate } = useSession()
  const needsFreshSession = freshSession === 'needed' || freshSession === 'starting'

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (needsFreshSession || isBusy() || feedback.wait) return

    const form = event.currentTarget
    const address = email.trim()
    const errors = signup ? checkPasswords(password, confirmation, 'password') : {}
    const emailError = checkEmail(address)
    if (emailError) errors.email = emailError
    if (!signup && !password) errors.password = tr('auth:enter_your_password')
    if (!signup && Array.from(password).length > 128) errors.password = tr('auth:password_must_be_at_most_128_characters')
    if (Object.keys(errors).length) {
      feedback.reject(form, errors)
      return
    }

    feedback.reset()
    setFreshSession(undefined)
    setPending(true)
    try {
      if (signup) {
        await mutate((api) => api.register(address, password, confirmation), 'authenticate')
      } else {
        await mutate((api) => api.login(address, password), 'authenticate')
      }
    } catch (error) {
      if (signup && error instanceof AnonymousSessionConflict) {
        setPassword('')
        setConfirmation('')
        setFreshSession('needed')
      } else {
        feedback.fail(form, error, signup ? 'password' : undefined)
      }
    } finally {
      setPending(false)
    }
  }

  async function startFreshSession(form: HTMLFormElement) {
    if (freshSession !== 'needed' || isBusy() || feedback.wait) return
    feedback.reset()
    setFreshSession('starting')
    try {
      await mutate((api) => api.logout(), 'fresh-anonymous')
      setFreshSession('ready')
    } catch (error) {
      feedback.fail(form, error)
      setFreshSession('needed')
    }
  }

  return (
    <>
      <FormHeader title={signup ? tr('auth:create_account') : tr('auth:sign_in')}>
        {signup ? tr('auth:join_serviceflow_and_book_trusted_professionals_around_you') : tr('auth:welcome_back_to_serviceflow')}
      </FormHeader>
      <form className="auth-form email-form" onSubmit={submit} noValidate>
        <Field label={tr('auth:email')} name="email" type="email" autoComplete={signup ? 'email' : 'username'} autoCapitalize="none" spellCheck={false}
          required maxLength={254} placeholder={tr('auth:enter_your_email_address')} value={email} error={feedback.fields.email}
          readOnly={pending || freshSession === 'starting'} onChange={(event) => { setEmail(event.currentTarget.value); feedback.clear('email') }} />
        <Field label={tr('auth:password')} name="password" type="password" autoComplete={signup ? 'new-password' : 'current-password'}
          required placeholder={signup ? tr('auth:create_a_password') : tr('auth:enter_your_password_2')} value={password} error={feedback.fields.password}
          hint={signup ? tr('auth:use_15_128_characters_avoid_common_or_entirely') : undefined} readOnly={pending || needsFreshSession}
          onChange={(event) => { setPassword(event.currentTarget.value); feedback.clear('password'); feedback.clear('confirm_password') }} />
        {signup && (
          <Field label={tr('auth:confirm_password')} name="confirm_password" type="password" autoComplete="new-password"
            required placeholder={tr('auth:re_enter_your_password')} value={confirmation} error={feedback.fields.confirm_password} readOnly={pending || needsFreshSession}
            onChange={(event) => { setConfirmation(event.currentTarget.value); feedback.clear('confirm_password') }} />
        )}
        {needsFreshSession && (
          <Notice id={conflictNoticeId}>
            {tr('auth:signup_session_conflict')}
          </Notice>
        )}
        {feedback.notice && <Notice>{feedback.notice}</Notice>}
        {freshSession === 'ready' && <Notice tone="neutral">{tr('auth:fresh_session_started_enter_your_password_and_submit')}</Notice>}
        <div className="form-actions">
          {needsFreshSession ? (
            <PrimaryButton type="button" pending={freshSession === 'starting'} disabled={busy || feedback.wait > 0}
              aria-describedby={conflictNoticeId}
              onClick={(event) => {
                const form = event.currentTarget.form
                if (form) void startFreshSession(form)
              }}
            >
              {freshSession === 'starting' ? tr('auth:starting_fresh_session') : tr('auth:start_fresh_session')}
            </PrimaryButton>
          ) : (
            <PrimaryButton pending={pending} disabled={busy || feedback.wait > 0}>
              {pending ? (signup ? tr('auth:creating_account') : tr('auth:signing_in')) : (signup ? tr('auth:create_account') : tr('auth:sign_in'))}
            </PrimaryButton>
          )}
          <WaitingPeriod seconds={feedback.wait} />
          {!signup && <Link className="forgot-link" to={authDestination("/forgot-password", destination)}>{tr('auth:forgot_password')}</Link>}
        </div>
      </form>
    </>
  )
}
