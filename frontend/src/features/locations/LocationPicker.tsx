import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { AuthClient } from '../auth/api/client'
import { errorMessage } from '../auth/api/errors'
import { language, tr } from '../../i18n'

export type Province = { id: number; display_name: string }
export type City = { id: string; display_name: string; region: Province }
export type LocationSelection = { province: Province; city: City }

const api = new AuthClient()
const paths = '/api/v1/locations/'

export function LocationPicker({ value, onChange }: {
  value: LocationSelection | null
  onChange: (selection: LocationSelection) => void
}) {
  useTranslation()
  const locale = language()
  const dialog = useRef<HTMLDialogElement>(null)
  const trigger = useRef<HTMLButtonElement>(null)
  const searchInput = useRef<HTMLInputElement>(null)
  const pending = useRef(0)
  const [open, setOpen] = useState(false)
  const [province, setProvince] = useState<Province | null>(null)
  const [city, setCity] = useState<City | null>(null)
  const [search, setSearch] = useState('')
  const [retry, setRetry] = useState(0)
  const [provinces, setProvinces] = useState<Province[]>([])
  const [cities, setCities] = useState<City[]>([])
  const [next, setNext] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [failure, setFailure] = useState('')
  const titleId = useRef('location-picker-' + crypto.randomUUID()).current

  useEffect(() => {
    if (!open) return
    const current = ++pending.current
    let active = true
    const isCurrent = () => active && current === pending.current
    const timer = window.setTimeout(async () => {
      if (!isCurrent()) return
      setBusy(true)
      setFailure('')
      const query = new URLSearchParams({ country: 'IR', lang: locale, search })
      try {
        if (province) {
          query.set('region_id', String(province.id))
          const response = await api.tenantRequest<{ results: City[]; next: string | null }>(paths + 'cities/?' + query)
          if (!isCurrent()) return
          setCities(response.results)
          setNext(response.next)
        } else {
          const response = await api.tenantRequest<Province[]>(paths + 'regions/?' + query)
          if (isCurrent()) setProvinces(response)
        }
      } catch (error) {
        if (isCurrent()) setFailure(errorMessage(error))
      } finally {
        if (isCurrent()) setBusy(false)
      }
    }, 180)
    return () => { active = false; window.clearTimeout(timer) }
  }, [open, province, search, locale, retry])

  function moveTo(value: Province | null) {
    ++pending.current
    setProvince(value)
    setCity(null)
    setSearch('')
    setCities([])
    setNext(null)
    setFailure('')
    setBusy(true)
    searchInput.current?.focus()
  }

  function close() {
    ++pending.current
    setOpen(false)
    dialog.current?.close()
    trigger.current?.focus()
  }

  async function more() {
    if (!next) return
    const current = ++pending.current
    setBusy(true)
    setFailure('')
    try {
      const page = await api.tenantRequest<{ results: City[]; next: string | null }>(next)
      if (current !== pending.current) return
      setCities((previous) => [...previous, ...page.results])
      setNext(page.next)
    } catch (error) {
      if (current === pending.current) setFailure(errorMessage(error))
    } finally {
      if (current === pending.current) setBusy(false)
    }
  }

  return <>
    <button ref={trigger} type="button" onClick={() => {
      moveTo(null)
      setOpen(true)
      dialog.current?.showModal()
      searchInput.current?.focus()
    }}>
      {value ? <><bdi>{value.province.display_name}</bdi> · <bdi>{value.city.display_name}</bdi></> : tr('locations:choose_location')}
    </button>
    <dialog ref={dialog} className="location-picker" aria-labelledby={titleId} onCancel={(event) => { event.preventDefault(); close() }}>
      <header><h2 id={titleId}>{province ? tr('locations:choose_city') : tr('locations:choose_province')}</h2>
        <button type="button" aria-label={tr('locations:close')} onClick={close}>×</button>
      </header>
      {province && <button type="button" onClick={() => moveTo(null)}>{tr('locations:back_to_provinces')} · <bdi>{province.display_name}</bdi></button>}
      <label>{province ? tr('locations:search_cities') : tr('locations:search_provinces')}
        <input ref={searchInput} type="search" dir="auto" value={search} maxLength={100} onChange={(event) => {
          ++pending.current
          setSearch(event.target.value)
          setNext(null)
          setBusy(true)
        }} />
      </label>
      {busy && <p role="status">{tr('locations:loading')}</p>}
      {failure && <p role="alert">{failure} <button type="button" onClick={() => setRetry((previous) => previous + 1)}>{tr('locations:retry')}</button></p>}
      {!busy && !failure && (province ? !cities.length : !provinces.length) && <p>{tr('locations:empty')}</p>}
      <ul aria-busy={busy}>
        {province ? cities.map((entry) => <li key={entry.id}><button type="button" disabled={busy}
          aria-pressed={city?.id === entry.id} onClick={() => setCity(entry)}><bdi>{entry.display_name}</bdi></button></li>)
          : provinces.map((entry) => <li key={entry.id}><button type="button" disabled={busy}
            onClick={() => moveTo(entry)}><bdi>{entry.display_name}</bdi></button></li>)}
      </ul>
      {next && <button type="button" disabled={busy} onClick={() => void more()}>{tr('locations:more_cities')}</button>}
      <footer><button type="button" onClick={close}>{tr('locations:cancel')}</button>
        <button type="button" disabled={!province || !city}
          onClick={() => { if (province && city) { onChange({ province, city }); close() } }}>{tr('locations:confirm')}</button></footer>
    </dialog>
  </>
}
