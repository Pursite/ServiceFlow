import { useEffect, useId, useLayoutEffect, useMemo, useRef, useState } from 'react'
import type { KeyboardEvent, MouseEvent, RefObject } from 'react'
import { createPortal } from 'react-dom'
import { ArrowLeft, Check, ChevronDown, ChevronRight, MapPin, Search, X } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { AuthClient } from '../auth/api/client'
import { errorMessage } from '../auth/api/errors'
import { language, tr } from '../../i18n'
import './location-picker.css'

export type Province = { id: number; display_name: string }
export type City = { id: string; display_name: string; region: Province }
export type LocationSelection = { province: Province; city: City }

type CityPage = { results: City[]; next: string | null }
type Failure = { message: string; page?: string }
type Step = 'province' | 'city'

const api = new AuthClient()
const paths = '/api/v1/locations/'

function useDialogViewport(dialog: RefObject<HTMLDialogElement | null>, open: boolean) {
  useLayoutEffect(() => {
    const element = dialog.current
    if (!open || !element) return
    const scrollY = window.scrollY
    document.body.style.setProperty('--location-scroll-top', `${-scrollY}px`)
    document.body.classList.add('location-picker-open')

    const viewport = window.visualViewport
    const fit = () => {
      const height = viewport?.height ?? window.innerHeight
      const top = viewport?.offsetTop ?? 0
      const bottom = Math.max(0, window.innerHeight - height - top)
      element.style.setProperty('--location-visible-height', `${height}px`)
      element.style.setProperty('--location-viewport-top', `${top}px`)
      element.style.setProperty('--location-viewport-bottom', `${bottom}px`)
      element.toggleAttribute('data-compact', height < 420)
    }
    fit()
    viewport?.addEventListener('resize', fit)
    viewport?.addEventListener('scroll', fit)
    window.addEventListener('resize', fit)
    return () => {
      viewport?.removeEventListener('resize', fit)
      viewport?.removeEventListener('scroll', fit)
      window.removeEventListener('resize', fit)
      document.body.classList.remove('location-picker-open')
      document.body.style.removeProperty('--location-scroll-top')
      if (window.scrollY !== scrollY) window.scrollTo({ top: scrollY, behavior: 'instant' })
    }
  }, [dialog, open])
}

function duplicateCityIds(cities: City[]) {
  const seen = new Map<string, string>()
  const duplicates = new Set<string>()
  for (const { id, display_name } of cities) {
    const previous = seen.get(display_name)
    if (previous) {
      duplicates.add(previous)
      duplicates.add(id)
    } else seen.set(display_name, id)
  }
  return [...duplicates]
}

export function LocationPicker({ value, onChange }: {
  value: LocationSelection | null
  onChange: (selection: LocationSelection) => void
}) {
  useTranslation()
  const locale = language()
  const titleId = useId()
  const dialog = useRef<HTMLDialogElement>(null)
  const title = useRef<HTMLHeadingElement>(null)
  const trigger = useRef<HTMLButtonElement>(null)
  const searchInput = useRef<HTMLInputElement>(null)
  const results = useRef<HTMLDivElement>(null)
  const pending = useRef(0)
  const [open, setOpen] = useState(false)
  const [step, setStep] = useState<Step>('province')
  const [province, setProvince] = useState<Province | null>(null)
  const [city, setCity] = useState<City | null>(null)
  const [search, setSearch] = useState('')
  const [retry, setRetry] = useState(0)
  const [provinces, setProvinces] = useState<Province[]>([])
  const [cities, setCities] = useState<City[]>([])
  const [next, setNext] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [failure, setFailure] = useState<Failure>()
  const [qualifiers, setQualifiers] = useState<Record<string, string>>({})
  const isCity = step === 'city'
  const regionId = isCity ? province?.id : undefined
  const searchLabel = tr(isCity ? 'locations:search_cities' : 'locations:search_provinces')
  const shownCities = useMemo(
    () => city && !search.trim() && !cities.some((entry) => entry.id === city.id) ? [city, ...cities] : cities,
    [cities, city, search],
  )
  const duplicateIds = useMemo(() => duplicateCityIds(shownCities), [shownCities])
  useDialogViewport(dialog, open)

  useEffect(() => {
    if (!open) return
    const current = ++pending.current
    let active = true
    const isCurrent = () => active && current === pending.current
    const timer = window.setTimeout(async () => {
      if (!isCurrent()) return
      setBusy(true)
      setFailure(undefined)
      const query = new URLSearchParams({ country: 'IR', lang: locale, search })
      try {
        if (regionId !== undefined) {
          query.set('region_id', String(regionId))
          const response = await api.tenantRequest<CityPage>(paths + 'cities/?' + query)
          if (!isCurrent()) return
          setCities(response.results)
          setNext(response.next)
        } else {
          const response = await api.tenantRequest<Province[]>(paths + 'regions/?' + query)
          if (isCurrent()) setProvinces(response)
        }
      } catch (error) {
        if (isCurrent()) setFailure({ message: errorMessage(error) })
      } finally {
        if (isCurrent()) setBusy(false)
      }
    }, 180)
    return () => { active = false; window.clearTimeout(timer) }
  }, [open, regionId, search, locale, retry])

  useEffect(() => {
    if (!open || !isCity || locale !== 'fa' || !duplicateIds.length) return
    let active = true
    void Promise.all(duplicateIds.map(async (id) => {
      try {
        const entry = await api.tenantRequest<City>(paths + 'cities/' + encodeURIComponent(id) + '/?lang=en')
        return [id, entry.display_name] as const
      } catch {
        return [id, ''] as const
      }
    })).then((labels) => { if (active) setQualifiers(Object.fromEntries(labels)) })
    return () => { active = false }
  }, [open, isCity, locale, duplicateIds])

  useLayoutEffect(() => {
    if (!open || busy || search) return
    const box = results.current
    const selected = box?.querySelector('[aria-current="true"], [aria-pressed="true"]')
    if (!box || !selected) return
    const visible = box.getBoundingClientRect()
    const row = selected.getBoundingClientRect()
    if (row.bottom > visible.bottom) box.scrollTop += row.bottom - visible.bottom
    if (row.top < visible.top) box.scrollTop -= visible.top - row.top
  }, [open, busy, isCity, search])

  function resetPane() {
    ++pending.current
    setSearch('')
    setProvinces([])
    setCities([])
    setNext(null)
    setFailure(undefined)
    setBusy(true)
    if (results.current) results.current.scrollTop = 0
  }

  function focusPane(event: MouseEvent<HTMLButtonElement>) {
    if (event.detail === 0 || !window.matchMedia?.('(pointer: coarse)').matches) {
      searchInput.current?.focus({ preventScroll: true })
    } else title.current?.focus({ preventScroll: true })
  }

  function show(event: MouseEvent<HTMLButtonElement>) {
    resetPane()
    setProvince(value?.province ?? null)
    setCity(value?.city ?? null)
    setStep('province')
    setOpen(true)
    dialog.current?.showModal()
    focusPane(event)
  }

  function chooseProvince(entry: Province, event: MouseEvent<HTMLButtonElement>) {
    resetPane()
    if (province?.id !== entry.id) setCity(null)
    setProvince(entry)
    setStep('city')
    focusPane(event)
  }

  function close() {
    ++pending.current
    setOpen(false)
    dialog.current?.close()
    trigger.current?.focus({ preventScroll: true })
  }

  async function more(url: string) {
    const current = ++pending.current
    setBusy(true)
    setFailure(undefined)
    try {
      const page = await api.tenantRequest<CityPage>(url)
      if (current !== pending.current) return
      setCities((previous) => [...previous, ...page.results])
      setNext(page.next)
    } catch (error) {
      if (current === pending.current) setFailure({ message: errorMessage(error), page: url })
    } finally {
      if (current === pending.current) setBusy(false)
    }
  }

  function moveFocus(event: KeyboardEvent<HTMLElement>) {
    const rows = Array.from(results.current?.querySelectorAll<HTMLButtonElement>('.location-result:not(:disabled)') ?? [])
    const focused = rows.indexOf(document.activeElement as HTMLButtonElement)
    let index: number
    switch (event.key) {
      case 'ArrowDown': index = Math.min(focused + 1, rows.length - 1); break
      case 'ArrowUp': index = focused < 0 ? rows.length - 1 : Math.max(focused - 1, 0); break
      case 'Home': index = 0; break
      case 'End': index = rows.length - 1; break
      default: return
    }
    if (rows[index]) {
      event.preventDefault()
      rows[index].focus()
    }
  }

  function cityQualifier(entry: City) {
    if (!duplicateIds.includes(entry.id)) return undefined
    const qualified = qualifiers[entry.id]
    if (locale === 'fa' && qualified && Object.values(qualifiers).filter((label) => label === qualified).length === 1) return qualified
    return tr('locations:city_reference', { reference: entry.id.slice(0, 8) })
  }

  const options = isCity ? shownCities : provinces

  return <>
    <button ref={trigger} className="location-picker-trigger" aria-haspopup="dialog" aria-expanded={open} type="button" onClick={show}>
      <MapPin size={18} aria-hidden="true" />
      <span>{value ? <><bdi>{value.province.display_name}</bdi> · <bdi>{value.city.display_name}</bdi></> : tr('locations:choose_location')}</span>
      <ChevronDown size={15} aria-hidden="true" />
    </button>
    {createPortal(<dialog ref={dialog} className="location-picker" aria-labelledby={titleId} onCancel={(event) => { event.preventDefault(); close() }}>
      <div className="location-picker-top">
        <header className="location-picker-heading">
          <div>
            <ol className="location-steps">
              <li aria-current={!isCity ? 'step' : undefined}><span aria-hidden="true">{isCity ? <Check size={13} /> : 1}</span>{tr('locations:province')}</li>
              <li aria-current={isCity ? 'step' : undefined}><span aria-hidden="true">2</span>{tr('locations:city')}</li>
            </ol>
            <h2 id={titleId} ref={title} tabIndex={-1}>{tr(isCity ? 'locations:choose_city' : 'locations:choose_province')}</h2>
          </div>
          <button className="location-close" type="button" aria-label={tr('locations:close')} onClick={close}><X size={20} aria-hidden="true" /></button>
        </header>
        {isCity && province && <div className="location-province">
          <button type="button" onClick={(event) => { resetPane(); setStep('province'); focusPane(event) }}>
            <ArrowLeft size={15} aria-hidden="true" />{tr('locations:back_to_provinces')}
          </button>
          <bdi>{province.display_name}</bdi>
        </div>}
        <label className="location-search">
          <Search size={18} aria-hidden="true" />
          <input ref={searchInput} aria-label={searchLabel} placeholder={searchLabel} type="search" dir="auto" value={search} maxLength={100}
            onKeyDown={(event) => {
              if (event.key === 'Enter') event.preventDefault()
              if (event.key === 'ArrowDown' || event.key === 'ArrowUp') moveFocus(event)
            }}
            onChange={(event) => {
              ++pending.current
              setSearch(event.target.value)
              if (isCity) setCities([])
              else setProvinces([])
              setFailure(undefined)
              setNext(null)
              setBusy(true)
              if (results.current) results.current.scrollTop = 0
            }} />
        </label>
      </div>
      <div className="location-picker-results" ref={results} onKeyDown={moveFocus}>
        {busy && <p className="location-picker-status" role="status">{tr('locations:loading')}</p>}
        {failure && <div className="location-picker-status" role="alert">
          <p>{failure.message}</p>
          <button className="location-secondary" type="button" onClick={() => {
            if (failure.page) void more(failure.page)
            else { setBusy(true); setFailure(undefined); setRetry((previous) => previous + 1) }
          }}>{tr('locations:retry')}</button>
        </div>}
        {!busy && !failure && !options.length && <p className="location-picker-status" role="status">{tr('locations:empty')}</p>}
        <ul aria-busy={busy}>
          {isCity ? shownCities.map((entry) => {
            const selected = city?.id === entry.id
            const qualifier = cityQualifier(entry)
            return <li key={entry.id}><button className="location-result" type="button" disabled={busy}
              aria-pressed={selected} onClick={() => setCity(entry)}>
              <span><bdi>{entry.display_name}</bdi>{qualifier && <small><bdi lang={locale === 'fa' && qualifier === qualifiers[entry.id] ? 'en' : undefined}>{qualifier}</bdi></small>}</span>
              {selected && <Check size={19} aria-hidden="true" />}
            </button></li>
          }) : provinces.map((entry) => <li key={entry.id}><button className="location-result" type="button" disabled={busy}
            aria-current={province?.id === entry.id || undefined} onClick={(event) => chooseProvince(entry, event)}>
            <bdi>{entry.display_name}</bdi>
            {province?.id === entry.id ? <Check size={19} aria-hidden="true" /> : <ChevronRight size={17} className="location-next" aria-hidden="true" />}
          </button></li>)}
        </ul>
        {next && !failure && <button className="location-secondary location-more" type="button" disabled={busy} onClick={() => void more(next)}>{tr('locations:more_cities')}</button>}
      </div>
      <footer className="location-picker-actions">
        <button className="location-secondary" type="button" onClick={close}>{tr('locations:cancel')}</button>
        <button className="location-confirm" type="button" disabled={!isCity || !province || !city}
          onClick={() => {
            if (!province || !city) return
            const currentCity = cities.find((entry) => entry.id === city.id) ?? city
            onChange({ province, city: currentCity })
            close()
          }}>{tr('locations:confirm')}</button>
      </footer>
    </dialog>, document.body)}
  </>
}
