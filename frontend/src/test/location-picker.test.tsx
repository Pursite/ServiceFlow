import { fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { LocationPicker } from '../features/locations/LocationPicker'
import { applyLanguage } from '../i18n'

const province = { id: 41, display_name: 'Test Province' }
const city = { id: 'synthetic-city', display_name: 'Test City', region: province }

describe('province and city picker', () => {
  beforeEach(() => {
    applyLanguage('en')
    Object.defineProperties(HTMLDialogElement.prototype, {
      showModal: { configurable: true, value(this: HTMLDialogElement) { this.setAttribute('open', '') } },
      close: { configurable: true, value(this: HTMLDialogElement) { this.removeAttribute('open') } },
    })
  })

  afterEach(() => {
    Reflect.deleteProperty(HTMLDialogElement.prototype, 'showModal')
    Reflect.deleteProperty(HTMLDialogElement.prototype, 'close')
    vi.unstubAllGlobals()
  })

  it('searches in the selected province and commits only after confirmation', async () => {
    const fetch = vi.fn(async (path: string) => new Response(JSON.stringify(path.includes('/cities/')
      ? { results: [city], next: null }
      : [province])))
    vi.stubGlobal('fetch', fetch)
    const onChange = vi.fn()
    render(<LocationPicker value={null} onChange={onChange} />)
    fireEvent.click(screen.getByRole('button', { name: 'Choose province and city' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Test Province' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Test City' }))
    expect(onChange).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: 'Confirm selection' }))
    expect(onChange).toHaveBeenCalledWith({ province, city })
    expect(fetch.mock.calls.some(([path]) => path.includes('region_id=41'))).toBeTruthy()
  })

  it('keeps the saved choice highlighted through reopening and back navigation', async () => {
    vi.stubGlobal('fetch', vi.fn(async (path: string) => new Response(JSON.stringify(
      path.includes('/cities/') ? { results: [city], next: null } : [province],
    ))))
    const onChange = vi.fn()
    const onSubmit = vi.fn()
    render(<form onSubmit={onSubmit}><LocationPicker value={{ province, city }} onChange={onChange} /></form>)
    const trigger = screen.getByRole('button', { name: /Test Province.*Test City/ })
    fireEvent.click(trigger)
    const search = screen.getByRole('searchbox', { name: 'Search provinces' })
    expect(search).toHaveFocus()
    fireEvent.keyDown(search, { key: 'Enter' })
    expect(onSubmit).not.toHaveBeenCalled()
    const provinceRow = await screen.findByRole('button', { name: 'Test Province' })
    expect(provinceRow).toHaveAttribute('aria-current', 'true')
    fireEvent.keyDown(search, { key: 'ArrowDown' })
    expect(provinceRow).toHaveFocus()
    fireEvent.click(provinceRow)
    expect(await screen.findByRole('button', { name: 'Test City' })).toHaveAttribute('aria-pressed', 'true')
    fireEvent.click(screen.getByRole('button', { name: 'Back to provinces' }))
    const back = await screen.findByRole('button', { name: 'Test Province' })
    expect(back).toHaveAttribute('aria-current', 'true')
    fireEvent.click(back)
    expect(await screen.findByRole('button', { name: 'Test City' })).toHaveAttribute('aria-pressed', 'true')
    fireEvent(screen.getByRole('dialog'), new Event('cancel', { cancelable: true }))
    expect(trigger).toHaveFocus()
    expect(document.body).not.toHaveClass('location-picker-open')
    expect(onChange).not.toHaveBeenCalled()
  })

  it('shows loading, retries an error, and shows an empty search result', async () => {
    const fetch = vi.fn()
      .mockResolvedValueOnce(new Response('unavailable', { status: 503 }))
      .mockResolvedValueOnce(new Response(JSON.stringify([province])))
      .mockResolvedValueOnce(new Response('[]'))
    vi.stubGlobal('fetch', fetch)
    render(<LocationPicker value={null} onChange={vi.fn()} />)
    fireEvent.click(screen.getByRole('button', { name: 'Choose province and city' }))
    const dialog = within(screen.getByRole('dialog'))
    expect(dialog.getByRole('status')).toHaveTextContent('Loading locations')
    fireEvent.click(within(await dialog.findByRole('alert')).getByRole('button', { name: 'Retry' }))
    expect(await dialog.findByRole('button', { name: 'Test Province' })).toBeVisible()
    fireEvent.change(dialog.getByRole('searchbox'), { target: { value: 'absent' } })
    expect(await dialog.findByText('No locations match your search.')).toBeVisible()
  })

  it('distinguishes duplicate Persian city names using existing English location details', async () => {
    applyLanguage('fa')
    const second = { ...city, id: 'alternate-city' }
    vi.stubGlobal('fetch', vi.fn(async (path: string) => {
      if (path.includes('/regions/')) return new Response(JSON.stringify([province]))
      if (path.includes('/synthetic-city/')) return new Response(JSON.stringify({ display_name: 'Test City (County A)' }))
      if (path.includes('/alternate-city/')) return new Response(JSON.stringify({ display_name: 'Test City (County B)' }))
      return new Response(JSON.stringify({ results: [city, second], next: null }))
    }))
    const onChange = vi.fn()
    render(<LocationPicker value={null} onChange={onChange} />)
    fireEvent.click(screen.getByRole('button', { name: 'انتخاب استان و شهر' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Test Province' }))
    fireEvent.click(await screen.findByRole('button', { name: /County B/ }))
    fireEvent.click(screen.getByRole('button', { name: 'تأیید انتخاب' }))
    expect(onChange).toHaveBeenCalledWith({ province, city: second })
  })

  it('cancels without changing the previous selection and returns focus', () => {
    const onChange = vi.fn()
    render(<LocationPicker value={{ province, city }} onChange={onChange} />)
    const trigger = screen.getByRole('button', { name: /Test Province.*Test City/ })
    fireEvent.click(trigger)
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(onChange).not.toHaveBeenCalled()
    expect(trigger).toHaveFocus()
  })
})
