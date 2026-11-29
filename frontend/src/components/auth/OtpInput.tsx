import { formatCount } from '../../i18n/format'
import { tr } from '../../i18n'
import { useTranslation } from 'react-i18next'
import { useEffect, useId, useRef } from 'react'
import type { ClipboardEvent, KeyboardEvent } from 'react'

export const blankOtp = () => Array<string>(6).fill('')

export function OtpInput({ digits, onChange, focusRequest, invalid, describedBy, readOnly }: {
  digits: string[]
  onChange: (digits: string[]) => void
  focusRequest: number
  invalid?: boolean
  describedBy?: string
  readOnly?: boolean
}) {
  useTranslation()
  const legend = useId()
  const inputs = useRef<(HTMLInputElement | null)[]>([])
  const focus = (index: number) => {
    inputs.current[index]?.focus()
    inputs.current[index]?.select()
  }

  useEffect(() => {
    inputs.current[0]?.focus()
  }, [focusRequest])

  function update(index: number, text: string) {
    const numbers = text.replace(/[^0-9]/g, '')
    if (!numbers && text) return
    const next = numbers.length >= 6 ? blankOtp() : [...digits]
    const start = numbers.length >= 6 ? 0 : index
    if (!numbers) next[index] = ''
    else numbers.slice(0, 6 - start).split('').forEach((digit, offset) => { next[start + offset] = digit })
    onChange(next)
    if (numbers) focus(Math.min(5, start + numbers.length))
  }

  function paste(event: ClipboardEvent<HTMLInputElement>, index: number) {
    event.preventDefault()
    if (!readOnly) update(index, event.clipboardData.getData('text'))
  }

  function navigate(event: KeyboardEvent<HTMLInputElement>, index: number) {
    const destinations: Record<string, number> = {
      ArrowLeft: Math.max(0, index - 1),
      ArrowRight: Math.min(5, index + 1),
      Home: 0,
      End: 5,
    }
    if (Object.hasOwn(destinations, event.key)) {
      event.preventDefault()
      focus(destinations[event.key])
    } else if (!readOnly && event.key === 'Backspace') {
      event.preventDefault()
      const target = digits[index] ? index : Math.max(0, index - 1)
      update(target, '')
      focus(target)
    }
  }

  return (
    <fieldset className="otp-group" aria-labelledby={legend} aria-describedby={describedBy} dir="ltr">
      <legend id={legend} className="sr-only">{tr('auth:six_digit_verification_code')}</legend>
      <div className="otp-digits">
        {digits.map((digit, index) => (
          <input
            key={index}
            ref={(element) => { inputs.current[index] = element }}
            type="text"
            inputMode="numeric"
            autoComplete={index === 0 ? 'one-time-code' : 'off'}
            aria-label={tr('auth:otp_digit', { position: formatCount(index + 1), total: formatCount(6) })}
            aria-invalid={invalid || undefined}
            aria-describedby={describedBy}
            value={digit}
            readOnly={readOnly}
            onChange={(event) => update(index, event.currentTarget.value)}
            onPaste={(event) => paste(event, index)}
            onKeyDown={(event) => navigate(event, index)}
            onFocus={(event) => event.currentTarget.select()}
          />
        ))}
      </div>
    </fieldset>
  )
}
