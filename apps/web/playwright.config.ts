import { defineConfig, devices } from '@playwright/test';

// Set to a deployed origin to smoke test it instead of a local development server.
const publicSite = process.env.PUBLIC_SITE_URL;

export default defineConfig({
  testDir: './e2e',
  testIgnore: publicSite ? [] : ['**/public-site.spec.ts'],
  outputDir: '../../.cache/playwright',
  fullyParallel: false,
  workers: 1,
  timeout: 60000,
  reporter: 'list',
  use: {
    baseURL: publicSite ?? 'http://127.0.0.1:5173',
    headless: true,
    channel: 'chromium',
    launchOptions: { args: ['--disable-gpu'] },
  },
  projects: [
    {
      name: 'desktop',
      use: { ...devices['Desktop Chrome'], viewport: { width: 1440, height: 1050 } },
    },
    {
      name: 'mobile',
      use: {
        ...devices['iPhone 13'],
        browserName: 'chromium',
        viewport: { width: 375, height: 812 },
      },
    },
  ],
  ...(publicSite
    ? {}
    : {
        webServer: {
          command: 'npm run dev',
          url: 'http://127.0.0.1:5173',
          reuseExistingServer: !process.env.CI,
        },
      }),
});
