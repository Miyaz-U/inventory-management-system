import { existsSync } from 'node:fs'
import { defineConfig, devices } from '@playwright/test'

// Integration tests: real FastAPI backend (fresh seeded SQLite DB, see e2e/start-backend.mjs) + Vite dev server.
const API_PORT = 8001
const WEB_PORT = 5174
// Use a pre-installed Chromium when available (cloud dev environment); otherwise Playwright's own.
const chromium = process.env.PW_CHROMIUM_PATH || (existsSync('/opt/pw-browsers/chromium') ? '/opt/pw-browsers/chromium' : undefined)

export default defineConfig({
  testDir: './e2e',
  fullyParallel: false,
  workers: 1,
  retries: 0,
  reporter: [['list']],
  use: { baseURL: `http://127.0.0.1:${WEB_PORT}`, trace: 'off', launchOptions: { executablePath: chromium } },
  projects: [
    { name: 'desktop', use: { ...devices['Desktop Chrome'] }, grepInvert: /@mobile/ },
    { name: 'mobile', use: { ...devices['Pixel 7'] }, grep: /@mobile/ },
  ],
  webServer: [
    {
      command: 'node e2e/start-backend.mjs',
      env: { API_PORT: String(API_PORT) },
      url: `http://127.0.0.1:${API_PORT}/api/v1/health`,
      reuseExistingServer: false,
      timeout: 60_000,
    },
    {
      command: `npx vite --port ${WEB_PORT} --strictPort`,
      url: `http://127.0.0.1:${WEB_PORT}`,
      env: { VITE_BACKEND_URL: `http://127.0.0.1:${API_PORT}` },
      reuseExistingServer: false,
      timeout: 60_000,
    },
  ],
})
