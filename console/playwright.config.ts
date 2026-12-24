import { existsSync } from 'node:fs'
import { defineConfig } from '@playwright/test'

const channel = process.env.PW_CHANNEL ?? (existsSync('/Applications/Google Chrome.app') ? 'chrome' : undefined)

export default defineConfig({
  testDir: './e2e',
  projects: [
    { name: 'chromium', use: { browserName: 'chromium', channel } },
    { name: 'webkit', use: { browserName: 'webkit' } },
  ],
  use: {
    baseURL: 'http://127.0.0.1:5189',
    screenshot: 'only-on-failure',
  },
  webServer: {
    command: 'npm run dev -- --host 127.0.0.1 --port 5189 --strictPort',
    url: 'http://127.0.0.1:5189/console/',
    env: { VITE_API_MODE: 'live' },
  },
})
