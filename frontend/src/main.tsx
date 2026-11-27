import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { BrowserRouter } from 'react-router'
import { AppRouter } from './app/AppRouter'
import '@fontsource-variable/dm-sans'
import './styles/auth.css'

const root = document.getElementById('root')
if (!root) throw new Error('Missing application root')

createRoot(root).render(
  <StrictMode>
    <BrowserRouter><AppRouter /></BrowserRouter>
  </StrictMode>,
)
