import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { language, tr } from '../../i18n'
import { AuthClient } from '../auth/api/client'
import { errorMessage } from '../auth/api/errors'
import { useSession } from '../auth/hooks/session-context'
import { LocationPicker } from './LocationPicker'
import type { City, LocationSelection } from './LocationPicker'

const client = new AuthClient()
const endpoint = '/api/v1/locations/me/'

export function PersonalLocation() {
  useTranslation()
  const locale = language()
  const { mutate } = useSession()
  const [selection, setSelection] = useState<LocationSelection | null>(null)
  const [pending, setPending] = useState(false)
  const [error, setError] = useState('')
  const [reconfirm, setReconfirm] = useState(false)
  const [dirty, setDirty] = useState(false)
  useEffect(() => {
    if (dirty) return
    let current = true
    void client.tenantRequest<{ city: City | null; updated_at: string | null }>(endpoint + '?lang=' + locale).then((result) => {
      if (!current) return
      if (result.city) setSelection({ province: result.city.region, city: result.city })
      setReconfirm(Boolean(result.updated_at && !result.city))
    }).catch((failure) => { if (current) setError(errorMessage(failure)) })
    return () => { current = false }
  }, [locale, dirty])
  async function save() {
    if (!selection) return
    setPending(true)
    setError('')
    try {
      await mutate((api) => api.tenantRequest(endpoint, {
        method: 'PUT', body: { city_id: selection.city.id, region_id: selection.province.id },
      }))
      setDirty(false)
    } catch (failure) { setError(errorMessage(failure)) }
    finally { setPending(false) }
  }
  return <section><h2>{tr('locations:personal_location')}</h2>
    {reconfirm && <p>{tr('locations:reconfirm')}</p>}
    {error && <p role="alert">{error}</p>}
    <LocationPicker value={selection} onChange={(value) => { setDirty(true); setSelection(value) }} />
    {dirty && <button type="button" disabled={pending} onClick={() => void save()}>{tr('locations:save')}</button>}
  </section>
}
