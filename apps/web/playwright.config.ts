import { defineConfig, devices } from "@playwright/test";

// Runs against the compose stack: `DBSAY_API_TEST_LOGIN=true make up-full`, then `make e2e`.
// Demo mode needs its own stack (`make e2e-demo-up`), so its spec runs alone, with E2E_DEMO set.
const DEMO = process.env.E2E_DEMO === "1";

export default defineConfig({
  testDir: "./e2e",
  testMatch: DEMO ? "demo.spec.ts" : "*.spec.ts",
  testIgnore: DEMO ? [] : ["demo.spec.ts"],
  fullyParallel: false,
  // More browsers than this on one laptop slow the stack past the 5 s waits.
  workers: 2,
  retries: 0,
  reporter: [["list"]],
  use: {
    baseURL: process.env.E2E_BASE_URL ?? "http://localhost:58080",
    // A trace records what was typed, DSNs included, so CI keeps none.
    trace: process.env.CI ? "off" : "retain-on-failure",
  },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
});
