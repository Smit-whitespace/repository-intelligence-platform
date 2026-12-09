import { defineConfig } from "@playwright/test";

// The rendered checks open rendered.html in the installed Chrome (no browser
// download) and read the drawn pixels. Vite serves the page on a fixed port;
// the production build holds only index.html, so the page never ships.
// If Chrome is missing, install Google Chrome itself. Do not run
// `playwright install`: this project uses the installed Chrome only.
const PORT = 4179;

export default defineConfig({
  testDir: "./rendered",
  testMatch: "*.rendered.ts",
  // Monaco and its worker load slowly on a busy machine.
  timeout: 120_000,
  expect: { timeout: 30_000 },
  workers: 1,
  // A cold Vite on CI may still hiccup once; locally a failure is a failure.
  retries: process.env.CI ? 1 : 0,
  reporter: "list",
  use: {
    channel: "chrome",
    baseURL: `http://127.0.0.1:${PORT}`,
    viewport: { width: 900, height: 800 },
    deviceScaleFactor: 1,
  },
  webServer: {
    command: `npx --no-install vite --port ${PORT} --strictPort --host 127.0.0.1`,
    url: `http://127.0.0.1:${PORT}/rendered.html`,
    reuseExistingServer: false,
    timeout: 120_000,
  },
});
