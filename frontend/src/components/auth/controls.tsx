import { CircleAlert, Eye, EyeOff, LockKeyhole, Mail, Phone } from 'lucide-react'
import { useEffect, useId, useState } from 'react'
import type { ButtonHTMLAttributes, InputHTMLAttributes, ReactNode } from 'react'
import { getCountries, getCountryCallingCode } from 'libphonenumber-js/min'
import type { CountryCode } from 'libphonenumber-js/min'

type InputProps = InputHTMLAttributes<HTMLInputElement> & { label: string; error?: string; hint?: string }

export function Notice({ children, tone = 'error', id }: { children: ReactNode; tone?: 'error' | 'neutral'; id?: string }) {
  return (
    <div className={'notice notice--' + tone} role={tone === 'error' ? 'alert' : 'status'} id={id}>
      {tone === 'error' && <CircleAlert size={17} aria-hidden="true" />}
      <span>{children}</span>
    </div>
  )
}

export function Field({ label, error, hint, type = 'text', ...props }: InputProps) {
  const id = useId()
  const [shown, setShown] = useState(false)
  const password = type === 'password'
  const Icon = password ? LockKeyhole : Mail

  return (
    <div className="field">
      <label htmlFor={id}>{label}</label>
      <div className="input-frame" data-invalid={Boolean(error)}>
        <Icon className="input-icon" size={18} aria-hidden="true" />
        <input
          {...props}
          id={id}
          type={password && shown ? 'text' : type}
          aria-invalid={error ? true : undefined}
          aria-describedby={error || hint ? id + '-description' : undefined}
        />
        {password && (
          <button
            type="button"
            className="icon-button"
            aria-label={(shown ? 'Hide ' : 'Show ') + label.toLowerCase()}
            aria-controls={id}
            onClick={() => setShown(!shown)}
          >
            {shown ? <EyeOff size={18} aria-hidden="true" /> : <Eye size={18} aria-hidden="true" />}
          </button>
        )}
      </div>
      {(error || hint) && (
        <span id={id + '-description'} className={error ? 'field-error' : 'field-hint'} role={error ? 'alert' : undefined}>
          {error && <CircleAlert size={14} aria-hidden="true" />}
          {error ?? hint}
        </span>
      )}
    </div>
  )
}

const regionNames = new Intl.DisplayNames('en', { type: 'region' })
const countries = getCountries().map((country) => ({
  country,
  label: regionNames.of(country) ?? country,
  callingCode: getCountryCallingCode(country),
})).sort((a, b) => a.label.localeCompare(b.label, 'en'))

export function PhoneField({ country, onCountryChange, error, ...input }: InputHTMLAttributes<HTMLInputElement> & {
  country: CountryCode
  onCountryChange: (country: CountryCode) => void
  error?: string
}) {
  const id = useId()
  return (
    <div className="field">
      <label htmlFor={id}>Phone number</label>
      <div className="input-frame phone-frame" data-invalid={Boolean(error)}>
        <div className="calling-code">
          <Phone size={17} aria-hidden="true" />
          <span aria-hidden="true">+{getCountryCallingCode(country)}</span>
          <select
            aria-label="Country calling code"
            value={country}
            disabled={input.readOnly}
            onChange={(event) => onCountryChange(event.currentTarget.value as CountryCode)}
          >
            {countries.map(({ country, label, callingCode }) => (
              <option key={country} value={country}>{label} (+{callingCode})</option>
            ))}
          </select>
        </div>
        <input
          {...input}
          id={id}
          name="phone_number"
          type="tel"
          inputMode="tel"
          autoComplete="tel-national"
          maxLength={64}
          required
          dir="ltr"
          aria-invalid={error ? true : undefined}
          aria-describedby={error ? id + '-error' : undefined}
        />
      </div>
      {error && (
        <span id={id + '-error'} className="field-error" role="alert">
          <CircleAlert size={14} aria-hidden="true" />
          {error}
        </span>
      )}
    </div>
  )
}

export function PrimaryButton({ pending, children, disabled, type = 'submit', ...props }:
  ButtonHTMLAttributes<HTMLButtonElement> & { pending?: boolean }) {
  return (
    <button {...props} type={type} className="primary-button" disabled={disabled || pending} aria-busy={pending || undefined}>
      {pending && <span className="spinner" aria-hidden="true" />}
      {children}
    </button>
  )
}

function UnavailableMethod({ label, message }: { label: string; message: string }) {
  const tooltipId = useId()
  const [hovered, setHovered] = useState(false)
  const [focused, setFocused] = useState(false)
  const [dismissed, setDismissed] = useState(false)
  const open = (hovered || focused) && !dismissed

  useEffect(() => {
    if (!open) return
    function dismissOnEscape(event: KeyboardEvent) {
      if (event.key === 'Escape') setDismissed(true)
    }
    window.addEventListener('keydown', dismissOnEscape)
    return () => window.removeEventListener('keydown', dismissOnEscape)
  }, [open])

  return (
    <div className="unavailable-method"
      onPointerEnter={(event) => {
        if (event.pointerType === 'touch') return
        setHovered(true)
        setDismissed(false)
      }}
      onPointerLeave={() => setHovered(false)}
    >
      <button type="button" aria-disabled="true" aria-pressed="false" aria-describedby={tooltipId}
        onFocus={() => { setFocused(true); setDismissed(false) }}
        onBlur={() => setFocused(false)}
        onClick={(event) => {
          event.preventDefault()
          event.currentTarget.focus({ preventScroll: true })
          setFocused(true)
          setDismissed(false)
        }}
      >
        <LockKeyhole size={14} aria-hidden="true" />
        {label}
      </button>
      <span id={tooltipId} role="tooltip" className="method-tooltip" data-open={open} aria-hidden={!open}>
        {message}
      </span>
    </div>
  )
}

export function MethodSelector<T extends string>({ label, active, options, onChange, disabled }: {
  label: string
  active: T
  options: readonly { value: T; label: string; unavailable?: string }[]
  onChange: (value: T) => void
  disabled?: boolean
}) {
  return (
    <div className="method-selector" role="group" aria-label={label}>
      {options.map((option) => option.unavailable ? (
        <UnavailableMethod key={option.value} label={option.label} message={option.unavailable} />
      ) : (
        <button
          type="button"
          key={option.value}
          aria-pressed={active === option.value}
          onClick={() => onChange(option.value)}
          disabled={disabled}
        >
          {option.label}
        </button>
      ))}
    </div>
  )
}
