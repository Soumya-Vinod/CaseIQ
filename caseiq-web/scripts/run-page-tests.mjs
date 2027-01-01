// Runs the page tests that use a fake API, and the mobile layout check,
// against a production build. Needs no backend.
//
//   npm run test:pages
//
// The build is separate from dist/ and points at a local address with nothing
// behind it. dist/ points at the live API, and these tests let the calls they
// do not fake fail, so against dist/ those calls would reach production.
import { spawn } from "node:child_process";
import { once } from "node:events";
import { rm } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import { build, preview } from "vite";

const root = fileURLToPath(new URL("..", import.meta.url));
const outDir = "node_modules/.page-tests";
const port = 4175;
const TESTS = [
  "test-build-address.mjs",
  "test-query-page.mjs",
  "test-complaint-page.mjs",
  "test-login-page.mjs",
  "test-landmarks.mjs",
  "test-contrast.mjs",
  "check-mobile-layout.mjs",
];

process.env.VITE_API_BASE_URL = "http://127.0.0.1:8000";
await build({ root, logLevel: "warn", build: { outDir, emptyOutDir: true } });
const server = await preview({
  root,
  logLevel: "warn",
  build: { outDir },
  preview: { host: "127.0.0.1", port, strictPort: true },
});

// Every test runs even after a failure, so one run shows all of them.
const failed = [];
for (const test of TESTS) {
  console.log(`\n=== ${test}`);
  const child = spawn(process.execPath, [`scripts/${test}`, `http://127.0.0.1:${port}`], { cwd: root, stdio: "inherit" });
  const [code] = await once(child, "exit");
  if (code !== 0) failed.push(test);
}
await server.close();
await rm(new URL(`../${outDir}`, import.meta.url), { recursive: true, force: true });

console.log(failed.length ? `\nPage tests FAILED: ${failed.join(", ")}` : `\nPage tests: all ${TESTS.length} passed`);
process.exit(failed.length ? 1 : 0);
