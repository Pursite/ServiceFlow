const uuid = '[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}'
const allowed = new RegExp(`^/(?:backoffice/support/sign-in|businesses(?:/${uuid}/services)?|app(?:/(?:invitations|reports/(?:customer|provider)|tickets(?:/${uuid})?|payments/${uuid}|appointments(?:/${uuid})?|businesses(?:/${uuid}(?:/reports)?)?))?)/?$`)
const businessWorkspace = new RegExp(`^/app/businesses/${uuid}$`)
const businessSection = /^section=(?:details|team|my-services|provider-services|schedule|bookings|wallet|gallery)$/
const reportTenant = new RegExp(`^tenant=${uuid}$`)

export function allowedDestination(value: string) {
  if (value.length > 512 || [...value].some((character) => character <= ' ' || character.charCodeAt(0) === 127)) return undefined
  const [path, query, extra] = value.split('?')
  if (extra !== undefined || !allowed.test(path)) return undefined
  const destination = path.replace(/\/$/, '')
  if (query === undefined) return destination
  if (
    (destination === '/app' && query === 'section=settings') ||
    (businessWorkspace.test(destination) && businessSection.test(query)) ||
    (destination === '/app/reports/provider' && reportTenant.test(query))
  ) return destination + '?' + query
}

export function returnPath(search: string) {
  if (search.length > 1024) return undefined
  const encoded = /^\?returnTo=([^&]+)$/.exec(search)?.[1]
  if (!encoded) return undefined
  try {
    return allowedDestination(decodeURIComponent(encoded))
  } catch {
    return undefined
  }
}

export function authDestination(route: string, destination?: string) {
  return destination ? route + '?' + new URLSearchParams({ returnTo: destination }) : route
}
