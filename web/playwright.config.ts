import { defineConfig, devices } from '@playwright/test'

export default defineConfig({
  testDir: './tests',
  testMatch: '*.spec.ts',
  fullyParallel: false,
  workers: 1,
  retries: 0,
  timeout: 90_000,
  expect: { timeout: 15_000 },
  reporter: 'list',
  globalTeardown: './tests/teardown.ts',
  use: {
    ...devices['Desktop Chrome'],
    baseURL: process.env.SQLPLUS_WEB_URL ?? 'http://localhost:4173',
    headless: false,
    viewport: { width: 1440, height: 1000 },
    trace: 'off',
    screenshot: 'only-on-failure',
  },
  webServer: [
    {
      command: 'node scripts/e2e-api.mjs',
      url: 'http://127.0.0.1:8765/health/ready',
      timeout: 180_000,
      reuseExistingServer: false,
    },
    {
      command: 'npm run preview -- --host localhost --port 4173',
      url: 'http://localhost:4173',
      timeout: 60_000,
      reuseExistingServer: true,
    },
  ],
})
