import { defineConfig } from 'vite'

const api = process.env.GATEWAY_URL || 'http://127.0.0.1:8000'
export default defineConfig({
  esbuild: { jsx: 'automatic' },
  server: { proxy: { '/api': api, '/v1': api, '/health': api, '/docs': api, '/openapi.json': api } },
})
