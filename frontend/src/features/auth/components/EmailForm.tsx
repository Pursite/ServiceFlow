import { useId, useState } from 'react'
import type { FormEvent } from 'react'
import { Link } from 'react-router'
import { Field, Notice, PrimaryButton } from '../../../components/auth/controls'
import { AnonymousSessionConflict } from '../api/errors'
import type { FlowReceipt } from '../api/types'
import { useFormFeedback } from '../hooks/useFormFeedback'
import { useSession } from '../hooks/session-context'
import { checkEmail, checkPasswords, passwordHint } from '../validation'
import { FormHeader, WaitingPeriod } from './content'

export function EmailForm({ signup, initialEmail = '', onRegistered }: {
  signup: boolean
  initialEmail?: string
  onRegistered: (email: string, receipt: FlowReceipt) => void
}) {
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
    if (!signup && !password) errors.password = 'Enter your password.'
    if (!signup && Array.from(password).length > 128) errors.password = 'Password must be at most 128 characters.'
    if (Object.keys(errors).length) {
      feedback.reject(form, errors)
      return
    }

    feedback.reset()
    setFreshSession(undefined)
    setPending(true)
    try {
      if (signup) {
        const receipt = await mutate((api) => api.register(address, password, confirmation))
        onRegistered(address, receipt)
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
      <FormHeader title={signup ? 'Create Account' : 'Sign In'}>
        {signup ? 'Join ServiceFlow and book trusted professionals around you.' : 'Welcome back to ServiceFlow.'}
      </FormHeader>
      <form className="auth-form email-form" onSubmit={submit} noValidate>
        <Field label="Email" name="email" type="email" autoComplete={signup ? 'email' : 'username'} autoCapitalize="none" spellCheck={false}
          required maxLength={254} placeholder="Enter your email address" value={email} error={feedback.fields.email}
          readOnly={pending || freshSession === 'starting'} onChange={(event) => { setEmail(event.currentTarget.value); feedback.clear('email') }} />
        <Field label="Password" name="password" type="password" autoComplete={signup ? 'new-password' : 'current-password'}
          required placeholder={signup ? 'Create a password' : 'Enter your password'} value={password} error={feedback.fields.password}
          hint={signup ? passwordHint : undefined} readOnly={pending || needsFreshSession}
          onChange={(event) => { setPassword(event.currentTarget.value); feedback.clear('password'); feedback.clear('confirm_password') }} />
        {signup && (
          <Field label="Confirm password" name="confirm_password" type="password" autoComplete="new-password"
            required placeholder="Re-enter your password" value={confirmation} error={feedback.fields.confirm_password} readOnly={pending || needsFreshSession}
            onChange={(event) => { setConfirmation(event.currentTarget.value); feedback.clear('confirm_password') }} />
        )}
        {needsFreshSession && (
          <Notice id={conflictNoticeId}>
            Your browser has another active session. Start a fresh session to create an account.
            This may sign you out of another ServiceFlow or Django session on this host.
          </Notice>
        )}
        {feedback.notice && <Notice>{feedback.notice}</Notice>}
        {freshSession === 'ready' && <Notice tone="neutral">Fresh session started. Enter your password and submit again.</Notice>}
        <div className="form-actions">
          {needsFreshSession ? (
            <PrimaryButton type="button" pending={freshSession === 'starting'} disabled={busy || feedback.wait > 0}
              aria-describedby={conflictNoticeId}
              onClick={(event) => {
                const form = event.currentTarget.form
                if (form) void startFreshSession(form)
              }}
            >
              {freshSession === 'starting' ? 'Starting Fresh Session…' : 'Start Fresh Session'}
            </PrimaryButton>
          ) : (
            <PrimaryButton pending={pending} disabled={busy || feedback.wait > 0}>
              {pending ? (signup ? 'Creating Account…' : 'Signing In…') : (signup ? 'Create Account' : 'Sign In')}
            </PrimaryButton>
          )}
          <WaitingPeriod seconds={feedback.wait} />
          {!signup && <Link className="forgot-link" to="/forgot-password">Forgot Password?</Link>}
        </div>
      </form>
    </>
  )
}
