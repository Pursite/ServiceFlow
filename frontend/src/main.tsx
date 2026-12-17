import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { BrowserRouter } from 'react-router'
import { AppRouter } from './app/AppRouter'
import '@fontsource-variable/dm-sans'
import "@fontsource-variable/vazirmatn"
import { applyLanguage, translationsReady } from "./i18n"
import { getPreference } from "./i18n/language"
import '../../backend/static/serviceflow/design-tokens.css'
import './styles/auth.css'
import './styles/product.css'
import './features/tenants/workspace.css'

const root = document.getElementById('root')
if (!root) throw new Error('Missing application root')

void translationsReady.then(() => applyLanguage(getPreference())).then(() => {
  createRoot(root).render(
    <StrictMode>
      <BrowserRouter><AppRouter /></BrowserRouter>
    </StrictMode>,
  )
}).catch(() => {
  const message = document.createElement('p')
  message.setAttribute('role', 'alert')
  message.className = 'sf-route-loading'
  message.textContent = getPreference() === 'fa'
    ? 'بارگیری صفحه ممکن نشد. صفحه را دوباره بارگیری کنید.'
    : 'This page could not load. Reload the page to try again.'
  root.replaceChildren(message)
})
