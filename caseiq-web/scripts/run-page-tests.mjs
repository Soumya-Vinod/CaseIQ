// Runs the page tests that use a fake API, and the mobile layout check,
// against a production build. Needs no backend.
//
//   npm run test:pages
//   npm run test:pages -- test-page-urls.mjs      (only the tests named)
//   npm run test:pages -- --jobs=3                (up to 3 tests at once)
//
// The build is served by page-server.mjs, which follows vercel.json the way
// Vercel does.
//
// The build is separate from dist/ and points at a local address with nothing
// behind it. dist/ points at the live API, and these tests let the calls they
// do not fake fail, so against dist/ those calls would reach production.
import { spawn } from "node:child_process";
import { once } from "node:events";
import { rm } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import { build } from "vite";
import { servePages } from "./page-server.mjs";

const root = fileURLToPath(new URL("..", import.meta.url));
const outDir = "node_modules/.page-tests";
const port = 4175;
const TESTS = [
  "test-build-address.mjs",
  "test-query-page.mjs",
  "test-complaint-page.mjs",
  "test-past-complaints.mjs",
  "test-login-page.mjs",
  "test-page-urls.mjs",
  "test-stations-on-demand.mjs",
  "test-landmarks.mjs",
  "test-contrast.mjs",
  "check-mobile-layout.mjs",
];

process.env.VITE_API_BASE_URL = "http://127.0.0.1:8000";
await build({ root, logLevel: "warn", build: { outDir, emptyOutDir: true } });
const server = await servePages(new URL(`../${outDir}/`, import.meta.url), port);

const args = process.argv.slice(2);
const jobs = Number(args.find((a) => a.startsWith("--jobs="))?.slice("--jobs=".length) ?? 1);
const only = args.filter((a) => !a.startsWith("--"));
const unknown = only.filter((t) => !TESTS.includes(t));
if (unknown.length) throw new Error(`no such page test: ${unknown.join(", ")}`);
const tests = only.length ? only : TESTS;

// Every test runs even after a failure, so one run shows all of them.
const failed = [];
const queue = [...tests];
async function runNext() {
  for (let test = queue.shift(); test; test = queue.shift()) {
    const child = spawn(process.execPath, [`scripts/${test}`, `http://127.0.0.1:${port}`], { cwd: root });
    let output = "";
    for (const stream of [child.stdout, child.stderr]) stream.setEncoding("utf8").on("data", (text) => (output += text));
    const [code] = await once(child, "close");
    console.log(`\n=== ${test}\n${output.trimEnd()}`);
    if (code !== 0) failed.push(test);
  }
}
await Promise.all(Array.from({ length: jobs }, runNext));
server.close();
await rm(new URL(`../${outDir}`, import.meta.url), { recursive: true, force: true });

console.log(failed.length ? `\nPage tests FAILED: ${failed.join(", ")}` : `\nPage tests: all ${tests.length} passed`);
process.exit(failed.length ? 1 : 0);
