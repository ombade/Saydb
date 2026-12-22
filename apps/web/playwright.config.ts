import { defineConfig, devices } from "@playwright/test";

// Runs against the compose stack: `DBSAY_API_TEST_LOGIN=true make up-full`, then `make e2e`.
export default defineConfig({
  testDir: "./e2e",
  fullyParallel: false,
  retries: 0,
  reporter: [["list"]],
  use: {
    baseURL: process.env.E2E_BASE_URL ?? "http://localhost:58080",
    trace: "retain-on-failure",
  },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
});
