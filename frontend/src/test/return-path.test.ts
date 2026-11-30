import { describe, expect, it } from 'vitest'
import { authDestination, returnPath } from '../app/return-path'

describe('customer authentication return destinations', () => {
  const menu = '/businesses/cf2c09f0-0bda-44a9-9d27-b95c21fd4528/services'
  it.each(['/businesses', menu, '/app/invitations', '/app/businesses/'])('accepts %s', (path) => {
    expect(returnPath(authDestination('', path))).toBe(path.replace(/\/$/, ''))
  })
  it.each(['//example.com', 'https://example.com', '/%2fbusinesses', '/login', '/app/../login',
    '/businesses/%252e/services', '/businesses?next=/login', '/businesses#this', menu + '\n',
    '/businesses\\', '/businesses/' + 'a-'.repeat(18) + '/services'])('rejects %s', (path) => {
    expect(returnPath(authDestination('', path))).toBeUndefined()
  })
  it('rejects duplicate query parameters', () => {
    expect(returnPath('?returnTo=%2Fbusinesses&returnTo=%2Fapp%2Finvitations')).toBeUndefined()
  })
})
