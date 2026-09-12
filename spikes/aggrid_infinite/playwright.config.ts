import path from 'node:path';

import { defineConfig } from '@playwright/test';

const appPort = process.env.SQLPLUS_AGGRID_APP_PORT ?? '4173';
const baseURL = `http://127.0.0.1:${appPort}`;
const viteCli = path.resolve('node_modules', 'vite', 'bin', 'vite.js');

export default defineConfig({
  testDir: './tests',
  timeout: 30_000,
  expect: { timeout: 10_000 },
  fullyParallel: false,
  workers: 1,
  reporter: 'line',
  use: {
    baseURL,
    browserName: 'chromium',
    headless: true,
    trace: 'retain-on-failure',
  },
  webServer: {
    command: `"${process.execPath}" "${viteCli}" --host 127.0.0.1 --port ${appPort} --strictPort`,
    url: baseURL,
    reuseExistingServer: false,
    timeout: 60_000,
  },
});
