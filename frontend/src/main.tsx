import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { BrowserRouter } from 'react-router'
import { AppRouter } from './app/AppRouter'
import '@fontsource-variable/dm-sans'
import "@fontsource-variable/vazirmatn"
import { applyLanguage } from "./i18n"
import { getPreference } from "./i18n/language"
import './styles/auth.css'

applyLanguage(getPreference())

const root = document.getElementById('root')
if (!root) throw new Error('Missing application root')

createRoot(root).render(
  <StrictMode>
    <BrowserRouter><AppRouter /></BrowserRouter>
  </StrictMode>,
)
