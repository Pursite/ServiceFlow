export type Language = 'fa' | 'en'

const cookie = 'serviceflow_language'

export function getPreference(): Language {
  const value = document.cookie.split(';').map((item) => item.trim())
    .findLast((item) => item.startsWith(cookie + '='))
  return value === cookie + '=en' ? 'en' : 'fa'
}

export function savePreference(language: Language) {
  const secure = location.protocol === 'https:' ? '; Secure' : ''
  document.cookie = `${cookie}=${language}; Path=/; Max-Age=31536000; SameSite=Lax${secure}`
  return document.cookie.split(';').map((item) => item.trim()).includes(cookie + '=' + language)
}

export function applyDirection(language: Language) {
  document.documentElement.lang = language
  document.documentElement.dir = language === 'fa' ? 'rtl' : 'ltr'
}
