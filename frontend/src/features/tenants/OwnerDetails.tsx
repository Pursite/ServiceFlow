import { useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { tr } from '../../i18n'
import { AuthClient } from '../auth/api/client'
import { errorMessage } from '../auth/api/errors'
import { useSession } from '../auth/hooks/session-context'

type Legal = { legal_type: string; license_number: string; legal_entity_id: string }
type Identity = {
  first_name: string; last_name: string; masked_national_id: string | null
  status: string; revision: number; decision_reason: string; collection_enabled: boolean
}

const client = new AuthClient()
const identityUrl = '/api/v1/account/me/owner-identity/'

export function OwnerDetails({ tenantId, revision, onSaved }: { tenantId: string; revision: number; onSaved: () => void }) {
  useTranslation()
  const { mutate } = useSession()
  const [legal, setLegal] = useState<Legal | null>()
  const [legalType, setLegalType] = useState('')
  const [identity, setIdentity] = useState<Identity>()
  const [error, setError] = useState('')
  const [pending, setPending] = useState(false)
  const [attempt, setAttempt] = useState(0)
  const legalUrl = '/api/v1/tenants/' + tenantId + '/legal-details/'

  useEffect(() => {
    let current = true
    void client.tenantRequest<Legal | null>(legalUrl).then((result) => {
      if (current) { setLegal(result); setLegalType(result?.legal_type ?? '') }
    }).catch((failure) => { if (current) setError(errorMessage(failure)) })
    void client.tenantRequest<Identity>(identityUrl).then((result) => {
      if (current) setIdentity(result)
    }).catch((failure) => { if (current) setError(errorMessage(failure)) })
    return () => { current = false }
  }, [legalUrl, attempt])

  async function saveLegal(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const data = new FormData(event.currentTarget)
    setPending(true)
    setError('')
    try {
      const result = await mutate((api) => api.tenantRequest<Legal>(legalUrl, {
        method: 'PUT', revision, body: {
          legal_type: legalType, license_number: data.get('license_number'),
          legal_entity_id: data.get('legal_entity_id') ?? '',
        },
      }))
      setLegal(result)
      onSaved()
    } catch (failure) { setError(errorMessage(failure)) }
    finally { setPending(false) }
  }

  async function saveIdentity(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!identity?.collection_enabled) return
    const element = event.currentTarget
    const data = new FormData(element)
    setPending(true)
    setError('')
    try {
      const result = await mutate((api) => api.tenantRequest<Identity>(identityUrl, {
        method: 'PUT', revision: identity.revision,
        body: { first_name: data.get('first_name'), last_name: data.get('last_name'), national_id: data.get('national_id') },
      }))
      const nationalId = element.elements.namedItem('national_id')
      if (nationalId instanceof HTMLInputElement) nationalId.value = ''
      setIdentity(result)
      onSaved()
    } catch (failure) { setError(errorMessage(failure)) }
    finally { setPending(false) }
  }

  return <section>
    {error && <p role="alert">{error} <button type="button" onClick={() => { setError(''); setAttempt((old) => old + 1) }}>{tr('locations:retry')}</button></p>}
    <h2>{tr('locations:legal_details')}</h2>
    {legal !== undefined && <form onSubmit={(event) => void saveLegal(event)}>
      <label>{tr('locations:legal_type')}<select value={legalType} required onChange={(event) => setLegalType(event.target.value)}>
        <option value="">{tr('locations:choose_legal_type')}</option>
        <option value="NATURAL_PERSON">{tr('locations:natural_person')}</option>
        <option value="LEGAL_ENTITY">{tr('locations:legal_entity')}</option>
      </select></label>
      <label>{tr('locations:license_number')}<input name="license_number" dir="auto" maxLength={80} defaultValue={legal?.license_number} /></label>
      {legalType === 'LEGAL_ENTITY' && <label>{tr('locations:legal_entity_id')}<input name="legal_entity_id" inputMode="numeric" dir="ltr" required maxLength={11} defaultValue={legal?.legal_entity_id} /></label>}
      <button disabled={pending}>{tr('locations:save')}</button>
    </form>}
    <h2>{tr('locations:owner_identity')}</h2>
    <p>{tr('locations:identity_private')}</p>
    {identity && <>
      <p>{tr('locations:identity_' + identity.status.toLowerCase())} {identity.masked_national_id && <bdi dir="ltr">{identity.masked_national_id}</bdi>}</p>
      {identity.decision_reason && identity.status === 'REJECTED' && <p>{tr('locations:reason_' + identity.decision_reason)}</p>}
      {!identity.collection_enabled ? <p>{tr('locations:identity_disabled')}</p> : <form onSubmit={(event) => void saveIdentity(event)}>
        <label>{tr('locations:first_name')}<input name="first_name" dir="auto" required maxLength={150} defaultValue={identity.first_name} /></label>
        <label>{tr('locations:last_name')}<input name="last_name" dir="auto" required maxLength={150} defaultValue={identity.last_name} /></label>
        <label>{tr('locations:national_id')}<input name="national_id" dir="ltr" required autoComplete="off" inputMode="numeric" maxLength={10} /></label>
        <button disabled={pending}>{tr('locations:submit_owner_identity')}</button>
      </form>}
    </>}
  </section>
}
