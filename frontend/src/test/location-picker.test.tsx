import { fireEvent, render, screen } from '@testing-library/react'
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
