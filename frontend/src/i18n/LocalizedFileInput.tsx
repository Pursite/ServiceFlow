import { useState } from 'react'
import type { ComponentProps } from 'react'
import { useTranslation } from 'react-i18next'
import { tr } from './index'
import { formatList } from './format'

export function LocalizedFileInput({ onChange, ...props }: ComponentProps<'input'>) {
  useTranslation()
  const [files, setFiles] = useState<string[]>([])
  return <span className="file-picker">
    <input {...props} type="file" className="sr-only" onChange={(event) => {
      setFiles(Array.from(event.currentTarget.files ?? [], (file) => file.name))
      onChange?.(event)
    }} />
    <span aria-hidden="true">{tr('tenants:choose_file')} · </span>
    <span aria-live="polite">{files.length ? <bdi>{formatList(files)}</bdi> : tr('tenants:no_file')}</span>
  </span>
}
