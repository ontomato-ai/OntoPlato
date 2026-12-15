import { defineConfig } from '@playwright/test'
export default defineConfig({
  testDir: './tests/e2e',
  testMatch: '_p542.spec.js',
  timeout: 900000,
  use: { baseURL: 'http://localhost:18182', viewport: { width: 1600, height: 1000 }, headless: true },
  reporter: [['list']],
})
