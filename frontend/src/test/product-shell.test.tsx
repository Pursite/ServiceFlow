import { fireEvent, render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { expect, it } from 'vitest'
import { AppRouter } from '../app/AppRouter'
import { authenticated, mockAuth } from './mockAuth'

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
  const settings = within(navigation).getByRole('link', { name: 'Settings' })
  expect(settings).toHaveAttribute('href', '/app?section=settings')
  fireEvent.click(settings)
  expect(await within(navigation).findByRole('link', { name: 'Settings' })).toHaveAttribute('aria-current', 'page')
})
