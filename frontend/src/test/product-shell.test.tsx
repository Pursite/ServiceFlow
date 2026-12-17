import { fireEvent, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { expect, it, vi } from 'vitest'
import { AppRouter } from '../app/AppRouter'
import { applyLanguage } from '../i18n'
import { apiError, authenticated, json, mockAuth } from './mockAuth'

it('opens and closes workspace navigation with the keyboard and keeps settings addressable', async () => {
  const api = mockAuth()
  api.setSession(authenticated)
  render(<MemoryRouter initialEntries={['/app']}><AppRouter /></MemoryRouter>)

  const menu = await screen.findByRole('button', { name: 'Open navigation' })
  fireEvent.click(menu)
  expect(menu).toHaveAttribute('aria-expanded', 'true')
  fireEvent.keyDown(menu, { key: 'Escape' })
  expect(menu).toHaveAttribute('aria-expanded', 'false')
  expect(menu).toHaveFocus()

  const navigation = screen.getByRole('navigation', { name: 'Workspace navigation' })
  const user = userEvent.setup()
  await user.click(menu)
  const overview = within(navigation).getByRole('link', { name: 'Overview' })
  overview.focus()
  await user.keyboard('{Enter}')
  expect(menu).toHaveAttribute('aria-expanded', 'false')
  expect(menu).toHaveFocus()

  await user.click(menu)
  const settings = within(navigation).getByRole('link', { name: 'Settings' })
  expect(settings).toHaveAttribute('href', '/app?section=settings')
  settings.focus()
  await user.keyboard('{Enter}')
  expect(await screen.findByRole('heading', { name: 'Settings' })).toBeVisible()
  expect(await within(navigation).findByRole('link', { name: 'Settings' })).toHaveAttribute('aria-current', 'page')
  expect(menu).toHaveAttribute('aria-expanded', 'false')
  expect(document.getElementById('workspace-content')).toHaveFocus()
})

it.each([
  ['en', 'Your next appointment starts here.', 'Complete Your Profile', 'Appointments in the next 30 days',
    'You have no ongoing appointments or appointments starting in the next 30 days.', '4,321'],
  ['fa', 'نوبت بعدی شما از اینجا شروع می‌شود.', 'تکمیل نمایه', 'نوبت‌های ۳۰ روز آینده',
    'نوبتی در حال انجام ندارید و در ۳۰ روز آینده هم نوبتی آغاز نمی‌شود.', '۴٬۳۲۱'],
] as const)('shows the 30-day overview, wallet and profile prompt in %s', async (locale, title, prompt, upcoming, empty, amount) => {
  await applyLanguage(locale)
  vi.stubGlobal('fetch', vi.fn(async (path: string) => {
    if (path === '/api/v1/account/auth/session/') return json(200, authenticated)
    if (path === '/api/v1/bookings/me/customer/?view=upcoming') return json(200, { results: [], next: null })
    if (path === '/api/v1/wallets/me/') return json(200, { available_tomans: '4321' })
    throw new Error('Unexpected request: ' + path)
  }))
  render(<MemoryRouter initialEntries={['/app']}><AppRouter /></MemoryRouter>)

  expect(await screen.findByRole('heading', { name: title, level: 1 }, { timeout: 3000 })).toBeVisible()
  expect(screen.getByRole('heading', { name: prompt, level: 2 })).toBeVisible()
  expect(screen.getByRole('heading', { name: upcoming })).toBeVisible()
  expect(await screen.findByText(empty)).toBeVisible()
  expect(await screen.findByText(amount)).toBeVisible()
})

it('retranslates both dashboard errors and keeps session recovery and retry', async () => {
  let bookingReads = 0
  let walletReads = 0
  let sessionReads = 0
  vi.stubGlobal('fetch', vi.fn(async (path: string) => {
    if (path === '/api/v1/account/auth/session/') {
      sessionReads++
      return json(200, authenticated)
    }
    if (path === '/api/v1/bookings/me/customer/?view=upcoming') return ++bookingReads === 1
      ? apiError(403, 'forbidden') : json(200, { results: [], next: null })
    if (path === '/api/v1/wallets/me/') return ++walletReads === 1
      ? apiError(503, 'security_unavailable') : json(200, { available_tomans: '4321' })
    throw new Error('Unexpected request: ' + path)
  }))
  const user = userEvent.setup()
  render(<MemoryRouter initialEntries={['/app']}><AppRouter /></MemoryRouter>)

  expect(await screen.findByText('This action is unavailable in your current session.', { exact: false }, { timeout: 3000 })).toBeVisible()
  expect(await screen.findByText('Authentication is temporarily unavailable. Please try again shortly.')).toBeVisible()
  expect(sessionReads).toBe(2)
  await user.click(screen.getByText('English', { selector: 'summary span' }))
  await user.click(screen.getByRole('button', { name: 'فارسی' }))
  expect(await screen.findByText('در نشست فعلی امکان انجام این کار وجود ندارد.', { exact: false })).toBeVisible()
  expect(screen.getByText('ورود و تأیید هویت موقتاً در دسترس نیست. کمی دیگر دوباره تلاش کنید.')).toBeVisible()
  expect([bookingReads, walletReads]).toEqual([1, 1])
  await user.click(screen.getByRole('button', { name: 'تلاش دوباره' }))
  expect(await screen.findByText('۴٬۳۲۱')).toBeVisible()
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
})

it.each([
  ['/app', 'بررسی نشست شما امکان‌پذیر نبود', 'Could Not Check Your Session'],
  ['/app/missing/page', 'صفحه پیدا نشد', 'Page not found'],
  ['/backoffice/missing/page/extra', 'صفحه پیدا نشد', 'Page not found'],
])('switches the language on the fallback at %s', async (path, persian, english) => {
  await applyLanguage('fa')
  const api = mockAuth()
  api.reply('session', apiError(503, 'security_unavailable'))
  api.setSession(authenticated)
  const user = userEvent.setup()
  render(<MemoryRouter initialEntries={[path]}><AppRouter /></MemoryRouter>)

  expect(await screen.findByRole('heading', { name: persian })).toBeVisible()
  await user.click(screen.getByText('فارسی', { selector: 'summary span' }))
  await user.click(screen.getByRole('button', { name: 'English' }))
  expect(await screen.findByRole('heading', { name: english })).toBeVisible()
  expect(document.documentElement).toHaveAttribute('dir', 'ltr')
  if (path === '/app') {
    expect(screen.getByRole('alert')).toHaveTextContent('Authentication is temporarily unavailable. Please try again shortly.')
    await user.click(screen.getByRole('button', { name: 'Try Again' }))
    expect(await screen.findByRole('heading', { name: 'Your next appointment starts here.' })).toBeVisible()
    expect(screen.getAllByText('English', { selector: 'summary span' })).toHaveLength(1)
  }
})
