import { applyLanguage } from "../i18n"
import '@testing-library/jest-dom/vitest'
import { cleanup } from '@testing-library/react'
import { afterEach, beforeEach, vi } from 'vitest'

beforeEach(() => {
  document.cookie = "serviceflow_language=; Path=/; Max-Age=0"
  applyLanguage("en")
})

afterEach(() => {
  cleanup()
  vi.useRealTimers()
  vi.unstubAllGlobals()
})
