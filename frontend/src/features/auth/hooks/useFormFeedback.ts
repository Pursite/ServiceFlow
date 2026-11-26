import { useState } from 'react'
import { AuthApiError } from '../api/client'
import { formErrors } from '../api/errors'
import type { FieldErrors } from '../api/types'
import { useCountdown } from './useCountdown'

export function useFormFeedback() {
  const [fields, setFields] = useState<FieldErrors>({})
  const [notice, setNotice] = useState<string>()
  const [retryAt, setRetryAt] = useState(0)
  const wait = useCountdown(retryAt)

  function clear(field: string) {
    setFields((previous) => ({ ...previous, [field]: '' }))
  }

  function reset() {
    setFields({})
    setNotice(undefined)
  }

  function reject(form: HTMLFormElement, errors: FieldErrors, message?: string) {
    setFields(errors)
    setNotice(message)
    for (const control of Array.from(form.elements)) {
      if (control instanceof HTMLInputElement && errors[control.name]) {
        control.focus()
        break
      }
    }
  }

  function fail(form: HTMLFormElement, error: unknown, passwordField?: 'password' | 'new_password') {
    const feedback = formErrors(error, passwordField)
    reject(form, feedback.fields, feedback.notice)
    if (error instanceof AuthApiError && error.status === 429 && error.retryAfter) {
      setRetryAt(Date.now() + error.retryAfter * 1000)
    }
  }

  return { fields, notice, wait, clear, reset, reject, fail }
}
