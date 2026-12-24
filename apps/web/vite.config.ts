/// <reference types="vitest/config" />
import { existsSync, readFileSync } from "node:fs";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

const proxy = {
  "/api": { target: process.env.API_URL ?? "http://127.0.0.1:8000", changeOrigin: false },
};

/** The headers nginx sends in production, so that browser tests run under the same content policy. */
const policyFile = new URL("../../infrastructure/docker/security-headers.conf", import.meta.url);
const policy = existsSync(policyFile) ? readFileSync(policyFile, "utf8") : ""; // absent in the image build
const securityHeaders = Object.fromEntries(
  [...policy.matchAll(/^add_header (\S+) "?(.+?)"? always;$/gm)].map((m) => [m[1], m[2]]),
);

export default defineConfig({
  plugins: [react()],
  server: { port: 5173, proxy },
  // `vite preview` serves the production build; Playwright E2E runs against it.
  preview: {
    headers: securityHeaders,
    port: 4173,
    proxy,
  },
  build: { sourcemap: true },
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: ["./src/test/setup.ts"],
    include: ["src/**/*.test.{ts,tsx}"],
  },
});
