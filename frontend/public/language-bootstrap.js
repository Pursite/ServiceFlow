/* global document */
(() => {
  const parts = document.cookie.split(';')
  let language = 'fa'
  for (const part of parts) {
    if (part.trim().startsWith('serviceflow_language=')) {
      language = part.trim() === 'serviceflow_language=en' ? 'en' : 'fa'
    }
  }
  document.documentElement.lang = language
  document.documentElement.dir = language === 'fa' ? 'rtl' : 'ltr'
})()
