import { describe, expect, it } from 'vitest'
import { authDestination, returnPath } from '../app/return-path'

describe('customer authentication return destinations', () => {
  const menu = '/businesses/cf2c09f0-0bda-44a9-9d27-b95c21fd4528/services'
  const tenant = 'cf2c09f0-0bda-44a9-9d27-b95c21fd4528'
  const workspace = '/app/businesses/' + tenant
  it.each(['/businesses', menu, '/app/invitations', '/app/businesses/'])('accepts %s', (path) => {
    expect(returnPath(authDestination('', path))).toBe(path.replace(/\/$/, ''))
  })
  it.each(['//example.com', 'https://example.com', '/%2fbusinesses', '/login', '/app/../login',
    '/businesses/%252e/services', '/businesses?next=/login', '/businesses#this', menu + '\n',
    '/businesses\\', '/businesses/' + 'a-'.repeat(18) + '/services'])('rejects %s', (path) => {
    expect(returnPath(authDestination('', path))).toBeUndefined()
  })
  it.each(['details', 'team', 'my-services', 'provider-services', 'schedule', 'bookings', 'wallet', 'gallery'])(
    'preserves the %s section only on a business workspace', section => {
      expect(returnPath(authDestination('', workspace + '/?section=' + section))).toBe(workspace + '?section=' + section)
      expect(returnPath(authDestination('', '/app?section=' + section))).toBeUndefined()
    },
  )
  it.each(['/app?section=settings', '/app/reports/provider?tenant=' + tenant])('preserves %s', path => {
    expect(returnPath(authDestination('', path))).toBe(path)
  })
  it.each(['?section=', '?section=settings&section=settings', '?section=settings&next=//example.com',
    '?section=%73ettings', '?section=settings#fragment', '?section=settings?', '?section=settings&',
    '?tenant=' + tenant, '?section=SETTINGS', '?section'])('rejects invalid overview query %s', query => {
    expect(returnPath(authDestination('', '/app' + query))).toBeUndefined()
  })
  it.each([workspace + '/reports?section=wallet', workspace + '?section=settings', '/app/reports/provider?tenant=%',
    '/app/reports/provider?TENANT=' + tenant, '/app/reports/provider?tenant=' + tenant + '&tenant=' + tenant,
    '/businesses?section=settings'])(
    'rejects parameters on the wrong route or with an invalid value in %s', path => {
      expect(returnPath(authDestination('', path))).toBeUndefined()
    },
  )
  it('rejects duplicate query parameters', () => {
    expect(returnPath('?returnTo=%2Fbusinesses&returnTo=%2Fapp%2Finvitations')).toBeUndefined()
    expect(returnPath('?returnTo=%2Fapp%3Fsection%3Dsettings&unknown=1')).toBeUndefined()
    expect(returnPath('?returnTo=%2Fapp%3Fsection%3Dsettings%FF')).toBeUndefined()
  })
})
