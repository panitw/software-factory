import { existsSync } from "node:fs";
import { join } from "node:path";
import { defineConfig, devices } from "@playwright/test";
import { proofTests } from "./support/proof-reporter";

// The End-to-End Suite of this Factory Workspace (software-factory templates/e2e).
//
// It runs against Apps that are already up: [e2e] start brings them up. The Quality Gate sets
// BASE_URL (the web UI) and API_BASE_URL (the API) from [e2e] env in .software-factory/factory.toml.
// This file must load with no environment at all: the editor's Playwright extension, and a plain
// `npx playwright test`, load it without [e2e] env. So both default to localhost and nothing throws.
// Change the defaults to the local stack's ports, never to a shared or production host.
const BASE_URL = process.env.BASE_URL ?? "http://localhost:3000";
const API_BASE_URL = process.env.API_BASE_URL ?? "http://localhost:8080";

// The ui project exists only when ui/ does: a workspace whose Apps have no web UI has no ui/.
const hasUi = existsSync(join(__dirname, "ui"));

// `factoryctl proof run` (software-factory v2.24) sets FACTORY_PROOF_DIR: run only the Intent's own tests, once each,
// with video, screenshot and trace on. Without it, nothing here changes.
const PROOF = !!process.env.FACTORY_PROOF_DIR;
const proof = proofTests();
const escaped = (text: string) => text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

// The factory's own runs (software-factory v2.28, ADR-0029) set FACTORY_NO_RETRIES, so a flaky test shows, and on the
// second run FACTORY_SUITE_FILES: a JSON list of the files the Intent changed, such as "tests/api/retry.spec.ts".
// A changed file that is no test, such as a helper, may be used by any of them: then nothing is narrowed.
const changed: string[] = JSON.parse(process.env.FACTORY_SUITE_FILES ?? "[]");
const again = changed.every((file) => /\.(spec|test)\.[cm]?[jt]sx?$/.test(file)) ? changed : [];

export default defineConfig({
  outputDir: "test-results",
  fullyParallel: true,
  forbidOnly: !!process.env.CI,
  retries: PROOF || process.env.FACTORY_NO_RETRIES ? 0 : process.env.CI ? 2 : 0,
  ...(PROOF && proof.length ? { grep: proof.map((t) => new RegExp(escaped(t.test))) } : {}),
  ...(again.length ? { testMatch: again.map((file) => new RegExp(`${escaped(file.replace(/^tests/, "")).replaceAll("/", "[\\\\/]")}$`)) } : {}),
  timeout: 60_000,
  expect: { timeout: 10_000 },
  reporter: [
    ["html", { outputFolder: "playwright-report", open: "never" }],
    ["junit", { outputFile: "test-results/results.xml" }],
    ["list"],
    ...(PROOF ? [["./support/proof-reporter.ts"] as [string]] : []),
  ],
  use: {
    actionTimeout: 15_000,
    navigationTimeout: 30_000,
    trace: PROOF ? "on" : "retain-on-failure",
    screenshot: PROOF ? "on" : "only-on-failure",
    video: PROOF ? "on" : "off",
  },
  projects: [
    {
      name: "api",
      testDir: "api",
      use: { baseURL: API_BASE_URL },
    },
    ...(hasUi
      ? [
          {
            name: "ui",
            testDir: "ui",
            use: { ...devices["Desktop Chrome"], baseURL: BASE_URL },
          },
        ]
      : []),
  ],
});
