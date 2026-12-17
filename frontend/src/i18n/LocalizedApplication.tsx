import { Component, useRef, useSyncExternalStore } from 'react'
import type { FormEvent, ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { tr } from './index'
import { FloatingLanguageSwitcher } from './LanguageSwitcher'

type Control = HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement

export function ErrorScreen({ crashed = false, withLanguage = false }: { crashed?: boolean; withLanguage?: boolean }) {
  useTranslation()
  return <main className="tenant-shell">
    {withLanguage && <FloatingLanguageSwitcher />}
    <h1>{tr(crashed ? 'common:render_failed' : 'common:page_not_found')}</h1>
    {!crashed && <p>{tr('common:page_not_found_help')}</p>}
    {crashed
      ? <button type="button" onClick={() => location.reload()}>{tr('common:retry_page')}</button>
      : <Link to="/login">{tr('common:return_home')}</Link>}
  </main>
}

class RenderBoundary extends Component<{ children: ReactNode; withLanguage: boolean }, { crashed: boolean }> {
  state = { crashed: false }

  static getDerivedStateFromError() {
    return { crashed: true }
  }

  render() {
    return this.state.crashed ? <ErrorScreen crashed withLanguage={this.props.withLanguage} /> : this.props.children
  }
}

function isControl(target: EventTarget): target is Control {
  return target instanceof HTMLInputElement || target instanceof HTMLSelectElement ||
    target instanceof HTMLTextAreaElement
}

function subscribeNetwork(change: () => void) {
  window.addEventListener('online', change)
  window.addEventListener('offline', change)
  return () => {
    window.removeEventListener('online', change)
    window.removeEventListener('offline', change)
  }
}

function OfflineNotice() {
  useTranslation()
  const offline = useSyncExternalStore(subscribeNetwork, () => !navigator.onLine)
  return offline && <p className="sf-offline" role="status">{tr('workspace:offline')}</p>
}

export function LocalizedApplication({ children, workspaceLanguage = false }: { children: ReactNode; workspaceLanguage?: boolean }) {
  const invalid = useRef(new WeakSet<Control>())

  function onInvalid(event: FormEvent<HTMLDivElement>) {
    const target = event.target
    if (isControl(target) && (!target.validity.customError || invalid.current.has(target))) {
      target.setCustomValidity(tr(target.validity.valueMissing ? 'common:required_field' : 'common:invalid_field'))
      invalid.current.add(target)
    }
  }

  function onInput(event: FormEvent<HTMLDivElement>) {
    if (isControl(event.target) && invalid.current.delete(event.target)) event.target.setCustomValidity('')
  }

  return <div onInvalidCapture={onInvalid} onInputCapture={onInput} onChangeCapture={onInput}>
    {!workspaceLanguage && <FloatingLanguageSwitcher />}
    <OfflineNotice />
    <RenderBoundary withLanguage={workspaceLanguage}>{children}</RenderBoundary>
  </div>
}
