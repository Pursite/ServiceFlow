import { useEffect, useId, useRef } from 'react'
import { useTranslation } from 'react-i18next'
import { tr } from '../../i18n'

export function ConfirmDialog({ title, message, dismiss, confirm }: {
  title: string; message: string; dismiss: () => void; confirm: () => void
}) {
  useTranslation()
  const ref = useRef<HTMLDialogElement>(null)
  const cancel = useRef<HTMLButtonElement>(null)
  const id = useId()
  useEffect(() => {
    const dialog = ref.current
    if (!dialog) return
    const trigger = document.activeElement
    if (typeof dialog.showModal === 'function') dialog.showModal()
    else dialog.setAttribute('open', '')
    cancel.current?.focus()
    return () => {
      if (dialog.open && typeof dialog.close === 'function') dialog.close()
      if (trigger instanceof HTMLElement && trigger.isConnected) trigger.focus()
    }
  }, [])

  return <dialog ref={ref} className="sf-dialog" aria-modal="true" aria-labelledby={id} aria-describedby={id + '-message'}
    onCancel={event => { event.preventDefault(); dismiss() }}>
    <h2 id={id}>{title}</h2>
    <p id={id + '-message'}>{message}</p>
    <div className="sf-dialog-actions">
      <button ref={cancel} type="button" className="sf-button" data-variant="outline" onClick={dismiss}>{tr('workspace:go_back')}</button>
      <button type="button" className="sf-button" data-variant="danger" onClick={confirm}>{tr('workspace:confirm_action')}</button>
    </div>
  </dialog>
}
