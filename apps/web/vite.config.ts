import { fileURLToPath } from "node:url";

import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

// The browser calls the API on this origin under /api (ADR 0005), so the session cookie is
// first-party and no CORS is needed. The default target is the compose api (`make up-full`).
const apiTarget = process.env.DBSAY_API_TARGET ?? "http://127.0.0.1:58000";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: {
    alias: { "@": fileURLToPath(new URL("./src", import.meta.url)) },
  },
  server: {
    port: 5173,
    strictPort: true,
    proxy: {
      "/api": {
        target: apiTarget,
        rewrite: (path) => path.replace(/^\/api/, ""),
        // Server-sent events from /ask must reach the browser as they come.
        configure: (proxy) => {
          proxy.on("proxyRes", (response) => {
            response.headers["x-accel-buffering"] = "no";
          });
        },
      },
    },
  },
  build: {
    // Small files are inlined as data: URLs by default, and the content security policy refuses
    // data: fonts.
    assetsInlineLimit: (path) => (path.endsWith(".woff2") ? false : undefined),
  },
  test: {
    environment: "jsdom",
    // Playwright's specs in e2e/ run in a real browser, not here.
    include: ["src/**/*.test.{ts,tsx}"],
    globals: true,
    // One lookup may take 5 s on a busy machine (src/test/setup.ts), so a whole test needs more.
    testTimeout: 20_000,
    setupFiles: ["./src/test/setup.ts"],
    css: false,
  },
});
