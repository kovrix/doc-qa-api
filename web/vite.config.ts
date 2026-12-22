import react from '@vitejs/plugin-react'
import { defineConfig } from 'vitest/config'

// Куди dev-сервер і preview пересилають запити /api (бекенд doc-qa-api)
const API_TARGET = process.env.API_PROXY_TARGET ?? 'http://127.0.0.1:8000'

const proxy = {
  // Запити йдуть на той самий origin, тож CORS на бекенді не потрібен.
  // Проксі не буферизує відповідь, тож SSE доходить по мірі надходження.
  '/api': {
    target: API_TARGET,
    changeOrigin: true,
    rewrite: (path: string) => path.replace(/^\/api/, ''),
  },
}

// https://vite.dev/config/
export default defineConfig({
  plugins: [react()],
  server: { proxy },
  preview: { proxy },
  test: {
    // Тести лише на чисту логіку (SSE, стан запиту, повідомлення), без DOM
    environment: 'node',
    include: ['src/**/*.test.ts'],
    // fetch підміняємо через vi.stubGlobal: скидати підміну автоматично між тестами
    unstubGlobals: true,
  },
})
