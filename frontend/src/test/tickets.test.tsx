import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { describe, expect, it, vi } from 'vitest'
import { AppRouter } from '../app/AppRouter'
import { applyLanguage } from '../i18n'
import { anonymous, apiError, authenticated, json } from './mockAuth'

const id = '12345678-0000-4000-8000-000000000001'
const root = '/api/v1/tickets/'
const content = 'Synthetic support report.\nSecond line.'
const ticket = { id, category: 'TECHNICAL', description: content, status: 'OPEN',
  created_at: '2026-12-03T08:00:00Z', updated_at: '2026-12-03T08:00:00Z', attachment: null }

function open(path = '/app/tickets') {
  return render(<MemoryRouter initialEntries={[path]}><AppRouter /></MemoryRouter>)
}

function mock({
  submit = async (init?: RequestInit) => {
    if (!init?.body) throw new Error('Missing submitted form')
    return json(201, ticket)
  },
  detail = async () => json(200, ticket),
  session = authenticated as typeof authenticated | typeof anonymous,
} = {}) {
  vi.stubGlobal('fetch', vi.fn(async (path: string, init?: RequestInit) => {
    if (path === '/api/v1/account/auth/session/') return json(200, session)
    if (path === '/api/v1/account/auth/csrf/') return json(200, { csrf_token: 'masked-token' })
    if (path === root && init?.method === 'POST') return submit(init)
    if (path.startsWith(root + 'me/')) return json(200, { results: [], next: null, previous: null })
    if (path === root + id + '/') return detail()
    throw new Error('Unexpected request')
  }))
}

describe('Support tickets', () => {
  it.each(['en', 'fa'] as const)('submits the four-category form in %s', async locale => {
    applyLanguage(locale)
    const fa = locale === 'fa'
    const submit = vi.fn(async (init?: RequestInit) => {
    if (!init?.body) throw new Error('Missing submitted form')
    return json(201, ticket)
  })
    mock({ submit })
    open()
    const combo = await screen.findByRole('combobox', { name: fa ? 'دسته‌بندی' : 'Category' })
    const labels = within(combo).getAllByRole('option').slice(1).map(option => option.textContent)
    expect(labels).toEqual(fa
      ? ['مشکلات فنی', 'مشکلات مربوط به پرداخت', 'مشکلات مربوط به کسب‌وکار', 'سایر موارد']
      : ['Technical issues', 'Payment issues', 'Business-related issues', 'Others'])
    expect(document.documentElement.dir).toBe(fa ? 'rtl' : 'ltr')
    fireEvent.change(combo, { target: { value: 'TECHNICAL' } })
    fireEvent.change(screen.getByRole('textbox'), { target: { value: content } })
    fireEvent.click(screen.getByRole('button', { name: fa ? 'ارسال درخواست' : 'Submit ticket' }))
    expect(await screen.findByText(fa ? 'درخواست پشتیبانی شما ثبت شد.' : 'Your support ticket was recorded.')).toBeInTheDocument()
    const body = submit.mock.calls[0][0]?.body as FormData
    expect(body.get('description')).toBe(content)
    expect(body.has('image')).toBe(false)
  })

  it('previews and removes a file, and revokes its object URL on removal and unmount', async () => {
    mock()
    const create = vi.fn().mockReturnValue('blob:synthetic')
    const revoke = vi.fn()
    const OriginalURL = URL
    vi.stubGlobal('URL', class extends OriginalURL {
      static createObjectURL = create
      static revokeObjectURL = revoke
    })
    const view = open()
    const file = new File(['placeholder'], 'test.png', { type: 'image/png' })
    fireEvent.change(await screen.findByLabelText(/^Image \(optional\)/), { target: { files: [file] } })
    expect(await screen.findByAltText('Selected image preview')).toHaveAttribute('src', 'blob:synthetic')
    fireEvent.click(screen.getByRole('button', { name: 'Remove image' }))
    expect(screen.queryByAltText('Selected image preview')).not.toBeInTheDocument()
    expect(revoke).toHaveBeenCalledOnce()
    fireEvent.change(screen.getByLabelText(/^Image \(optional\)/), { target: { files: [file] } })
    await screen.findByAltText('Selected image preview')
    view.unmount()
    expect(revoke).toHaveBeenCalledTimes(2)
  })

  it('rejects short text and replays unchanged requests after a transport failure', async () => {
    const pending = Promise.withResolvers<Response>()
    const attempt = vi.fn()
      .mockImplementationOnce(() => pending.promise)
      .mockResolvedValueOnce(json(201, ticket))
    mock({ submit: attempt })
    open()
    fireEvent.change(await screen.findByRole('combobox'), { target: { value: 'TECHNICAL' } })
    const input = screen.getByRole('textbox')
    const button = screen.getByRole('button', { name: 'Submit ticket' })
    fireEvent.change(input, { target: { value: 'short' } })
    fireEvent.click(button)
    expect(await screen.findByRole('alert')).toHaveTextContent('10 meaningful characters')
    expect(attempt).not.toHaveBeenCalled()
    fireEvent.change(input, { target: { value: content } })
    fireEvent.click(button)
    fireEvent.submit(button.closest('form')!)
    await waitFor(() => expect(attempt).toHaveBeenCalledOnce())
    expect(button).toBeDisabled()
    await act(async () => pending.reject(new Error('synthetic connectivity failure')))
    expect(await screen.findByRole('alert')).toHaveTextContent(/connect to ServiceFlow/i)
    fireEvent.click(button)
    await screen.findByText('Your support ticket was recorded.')
    const keys = attempt.mock.calls.map(([init]) => (init?.headers as Record<string, string>)['Idempotency-Key'])
    expect(keys[0]).toBeTruthy()
    expect(keys[0]).toBe(keys[1])
  })

  it('shows escaped detail text and a same-origin private image only', async () => {
    mock({ detail: async () => json(200, { ...ticket, description: '<script>never executed</script>',
      attachment: { url: 'https://unrelated.invalid/a', content_type: 'image/webp', byte_size: 10 } }) })
    open('/app/tickets/' + id)
    expect(await screen.findByText('<script>never executed</script>')).toBeInTheDocument()
    expect(screen.getByAltText('Image attached to the ticket')).toHaveAttribute('src', root + id + '/attachment/')
  })

  it('guards private routes and clears detail content when the session is lost', async () => {
    mock({ session: anonymous })
    const view = open('/app/tickets/' + id)
    expect(await screen.findByRole('heading', { name: 'Sign In' })).toBeInTheDocument()
    view.unmount()
    mock({ detail: async () => apiError(404, 'not_found') })
    open('/app/tickets/' + id)
    expect(await screen.findByRole('alert')).toHaveTextContent(/not found/i)
    expect(screen.queryByText(content)).not.toBeInTheDocument()
  })
})

describe('Ticket conversations', () => {
  it.each(['en', 'fa'] as const)('renders real role labels and replies in %s', async (locale) => {
    applyLanguage(locale)
    const fa = locale === 'fa'
    const messages = root + id + '/messages/'
    const state = {
      status: 'IN_REVIEW', evaluated_at: '2026-12-03T08:00:00Z', last_support_reply_at: '2026-12-03T08:00:00Z',
      auto_close_at: '2026-12-03T11:00:00Z', closed_at: null, closure_reason: null, can_reply: true, timeout_hours: 3,
    }
    const fetchTickets = vi.fn(async (path: string, init?: RequestInit) => {
      if (path === '/api/v1/account/auth/session/') return json(200, authenticated)
      if (path === '/api/v1/account/auth/csrf/') return json(200, { csrf_token: 'masked-token' })
      if (path === messages && init?.method === 'POST') return json(201, {
        message: { id: 'm2', author_role: 'CUSTOMER', body: 'OK', created_at: '2026-12-03T08:10:00Z' },
        ticket_state: state,
      })
      if (path === messages) return json(200, { results: [
        { id: 'm1', author_role: 'SUPPORT', body: '<b>Reply</b>', created_at: '2026-12-03T08:00:00Z' },
      ], next: null })
      return json(200, { ...ticket, ...state })
    })
    vi.stubGlobal('fetch', fetchTickets)
    open('/app/tickets/' + id)
    expect(await screen.findByText('<b>Reply</b>')).toBeInTheDocument()
    expect(screen.getByText(fa ? 'پشتیبانی' : 'Support')).toBeInTheDocument()
    fireEvent.change(screen.getByRole('textbox'), { target: { value: 'OK' } })
    fireEvent.click(screen.getByRole('button', { name: fa ? 'ارسال پاسخ' : 'Send reply' }))
    expect(await screen.findByText('OK')).toBeInTheDocument()
    expect(fetchTickets).toHaveBeenCalledWith(messages, expect.objectContaining({ method: 'POST' }))
  })
})
