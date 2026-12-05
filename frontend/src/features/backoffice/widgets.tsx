import { i18n, tr } from '../../i18n'
import { formatCount, formatDateTime } from '../../i18n/format'
import { t } from './api'
import type { Row } from './api'

export function SecretFields() {
  return <>
    <label>{t('password')}<input name="password" type="password" required autoComplete="current-password" maxLength={128} /></label>
    <label>{t('authenticator_code')}<input name="code" required inputMode="numeric" autoComplete="one-time-code" pattern="[0-9]{6}" maxLength={6} dir="ltr" /></label>
    <p>{t('code_hint')}</p>
  </>
}

export function fieldLabel(key: string) {
  for (const namespace of ['backoffice', 'tickets', 'reports', 'common']) {
    const candidate = namespace + ':' + key
    if (i18n.exists(candidate)) return tr(candidate)
  }
  return key.replaceAll('__', ' / ').replaceAll('_', ' ')
}

export function scalar(key: string, value: unknown) {
  if (value === null || value === undefined || value === '') return t('none')
  if (typeof value === 'boolean') return t(value ? 'yes' : 'no')
  if (typeof value === 'number') return formatCount(value)
  if (typeof value !== 'string') return ''
  if (key.endsWith('_tomans') && /^-?[0-9]+$/.test(value)) return formatCount(BigInt(value)) + ' ' + t('toman')
  if (/^\d{4}-\d{2}-\d{2}T/.test(value) && Number.isFinite(Date.parse(value))) return formatDateTime(value)
  for (const namespace of ['backoffice', 'tickets', 'reports', 'payments', 'tenants']) {
    if (i18n.exists(namespace + ':' + value)) return tr(namespace + ':' + value)
  }
  return value
}

const envelope = new Set(['evaluated_at', 'next', 'previous', 'acknowledgment', 'revision', 'user_id', 'uuid_id'])

export function RowFields({ row }: { row: Row }) {
  return <dl className="backoffice-values">
    {Object.entries(row).filter(([key]) => !envelope.has(key)).map(([key, value]) => <div key={key}>
      <dt>{fieldLabel(key)}</dt>
      <dd>{value && typeof value === 'object'
        ? Array.isArray(value) ? <RecordList rows={value} /> : <RowFields row={value as Row} />
        : <bdi>{scalar(key, value)}</bdi>}</dd>
    </div>)}
  </dl>
}

function RecordList({ rows }: { rows: unknown[] }) {
  if (!rows.length) return <p>{t('empty')}</p>
  return <ul className="backoffice-records">{rows.map((entry, index) => {
    const row = entry && typeof entry === 'object' && !Array.isArray(entry) ? entry as Row : null
    return <li key={String(row?.id ?? index)}>{row ? <RowFields row={row} /> : scalar('', entry)}</li>
  })}</ul>
}

export function Records({ data }: { data: Row }) {
  return Array.isArray(data.results) ? <RecordList rows={data.results} /> : <RowFields row={data} />
}
