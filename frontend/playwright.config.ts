import path from 'node:path'
import { defineConfig, devices } from '@playwright/test'

const backend = path.resolve(import.meta.dirname, '../backend')
const python = `"${path.join(backend, '.venv', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python')}"`
const server = `"${path.join(backend, 'scripts', 'e2e_server.py')}"`

// Starts its own backend (fresh SQLite DB on :8001) and Vite (:5174), so E2E runs never touch dev data.
export default defineConfig({
  testDir: './e2e',
  timeout: 120_000,
  expect: { timeout: 30_000 },
  workers: 1,
  reporter: [['list']],
  use: { baseURL: 'http://localhost:5174', trace: 'retain-on-failure', ...devices['Desktop Chrome'], viewport: { width: 1600, height: 1000 } },
  webServer: [
    { command: `${python} ${server} 8001`, url: 'http://127.0.0.1:8001/api/health', reuseExistingServer: false, timeout: 120_000 },
    { command: 'npx vite --port 5174 --strictPort --bypass-lock', url: 'http://localhost:5174', reuseExistingServer: false, timeout: 120_000, env: { API_URL: 'http://127.0.0.1:8001' } },
  ],
})
