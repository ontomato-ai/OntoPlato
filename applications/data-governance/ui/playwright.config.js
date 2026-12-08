import { defineConfig } from '@playwright/test'

export default defineConfig({
  testDir: './tests/e2e',
  testMatch: '*.spec.js',
  timeout: 60000,
  use: {
    baseURL: 'http://localhost:3000',
    viewport: { width: 1920, height: 1080 },
    launchOptions: {
      headless: true,
      slowMo: 500
    }
  },
  reporter: [['list'], ['html', { open: 'never' }]]
})
