import { defineConfig } from '@playwright/test';

// Set RANKWISE_WEB_URL, for example to http://127.0.0.1:5480, to test a running stack instead of the
// local build with a mocked API.
const liveUrl = process.env.RANKWISE_WEB_URL;
// A trace holds every request with its body and headers, so there is none of a run with a real token.
const hasRealToken = liveUrl !== undefined || process.env.RANKWISE_ACCESS_TOKEN !== undefined;
const previewUrl = 'http://127.0.0.1:4173';

export default defineConfig({
  testDir: 'e2e',
  forbidOnly: !!process.env.CI,
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? [['list'], ['html', { open: 'never' }]] : 'list',
  use: {
    baseURL: liveUrl ?? previewUrl,
    browserName: 'chromium',
    headless: true,
    trace: hasRealToken ? 'off' : 'retain-on-failure',
    video: 'off',
    screenshot: 'off',
  },
  ...(liveUrl
    ? {}
    : {
        webServer: {
          command: 'npm run preview -- --host 127.0.0.1 --port 4173 --strictPort',
          url: previewUrl,
          reuseExistingServer: !process.env.CI,
        },
      }),
});
