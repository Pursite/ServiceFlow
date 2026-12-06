import { applyLanguage, preloadLanguage, translationsReady } from "../i18n"
import '@testing-library/jest-dom/vitest'
import { cleanup } from '@testing-library/react'
import { afterEach, beforeEach, vi } from 'vitest'

await translationsReady
await Promise.all([preloadLanguage('en'), preloadLanguage('fa')])

beforeEach(async () => {
  document.cookie = "serviceflow_language=; Path=/; Max-Age=0"
  await applyLanguage("en")
})

afterEach(() => {
  cleanup()
  vi.useRealTimers()
  vi.unstubAllGlobals()
})
