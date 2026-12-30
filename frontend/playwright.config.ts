import { defineConfig, devices } from '@playwright/test'

/**
 * These tests drive real gateways with real SSH and VPN servers behind them; nothing is mocked.
 * `npm run e2e:lab` starts them on Linux. To use running ones, set NESTYX_GATE_LAB and
 * NESTYX_GATE_EMPTY_LAB to their lab.json and run `npm run e2e`.
 */
export default defineConfig({
  testDir: 'e2e',
  // All tests share the same two gateways.
  workers: 1,
  fullyParallel: false,
  forbidOnly: Boolean(process.env.CI),
  timeout: 90_000,
  expect: { timeout: 15_000 },
  reporter: process.env.CI ? [['list'], ['html', { open: 'never' }]] : 'list',
  use: {
    // The certificate comes from the gateway's own authority. The clients check it, see backend/tests.
    ignoreHTTPSErrors: true,
    locale: 'en-GB',
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
  },
  projects: [
    { name: 'desktop', use: { ...devices['Desktop Chrome'] } },
    { name: 'phone', testMatch: 'pages.spec.ts', use: { ...devices['Pixel 7'] } },
  ],
})
