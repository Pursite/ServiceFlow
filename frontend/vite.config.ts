import react from '@vitejs/plugin-react'
import { defineConfig } from 'vitest/config'

const djangoPort = Number(process.env.SERVICEFLOW_DJANGO_PORT ?? 8001)
if (!Number.isInteger(djangoPort) || djangoPort < 1 || djangoPort > 65535) {
  throw new Error('SERVICEFLOW_DJANGO_PORT must be a valid TCP port')
}

export default defineConfig({
  plugins: [react()],
  server: {
    host: '127.0.0.1',
    port: 5173,
    strictPort: true,
    proxy: {
      '^/(?:$|\\?|(?:fa|en|language)/?(?:\\?|$)|(?:robots\\.txt|sitemap\\.xml)(?:\\?|$)|api(?:/|$)|static/serviceflow/)': {
        target: `http://127.0.0.1:${djangoPort}`,
        changeOrigin: false,
      },
    },
  },
  test: {
    environment: 'jsdom',
    setupFiles: ['./src/test/setup.ts'],
  },
})
