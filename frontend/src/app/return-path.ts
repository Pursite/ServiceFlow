const uuid = '[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}'
const allowed = new RegExp(`^/(?:backoffice/support/sign-in|businesses(?:/${uuid}/services)?|app/(?:invitations|reports/(?:customer|provider)|tickets(?:/${uuid})?|payments/${uuid}|appointments(?:/${uuid})?|businesses(?:/${uuid}(?:/reports)?)?))/?$`)

export function allowedDestination(value: string) {
  if (value.length > 512 || [...value].some((character) => character <= ' ' || character.charCodeAt(0) === 127)) return undefined
  return allowed.test(value) ? value.replace(/\/$/, '') : undefined
}

export function returnPath(search: string) {
  if (search.length > 1024) return undefined
  const values = new URLSearchParams(search).getAll('returnTo')
  return values.length === 1 ? allowedDestination(values[0]) : undefined
}

export function authDestination(route: string, destination?: string) {
  return destination ? route + '?' + new URLSearchParams({ returnTo: destination }) : route
}
