// FE-11: the site does not build without a usable API address, and the error
// names the setting. Needs no backend and no browser.
//
//   node scripts/test-build-address.mjs
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { existsSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { resolveConfig } from "vite";

const NAME = "VITE_API_BASE_URL";
const root = fileURLToPath(new URL("..", import.meta.url));
// A mode with no .env file of its own, so only the variable set here counts.
const mode = "no-env-file";

const REFUSED = {
  "not set": undefined,
  empty: "",
  blank: "  ",
  "no https://": "api.caseiq.test",
  "a path after the host": "https://api.caseiq.test/api/v1",
  "a space at the end": "https://api.caseiq.test ",
  "not a web address": "ftp://api.caseiq.test",
};
const ACCEPTED = ["https://api.caseiq.test", "https://api.caseiq.test/", "http://127.0.0.1:8000"];

const before = process.env[NAME];
function set(value) {
  if (value === undefined) delete process.env[NAME];
  else process.env[NAME] = value;
}
const configure = () => resolveConfig({ root, mode, logLevel: "silent" }, "build");

for (const [what, value] of Object.entries(REFUSED)) {
  set(value);
  await assert.rejects(configure, (e) => {
    assert.match(e.message, new RegExp(NAME), `the error names the setting, ${what}`);
    if (value?.trim()) assert.ok(!e.message.includes(value.trim()), `the error repeats the value, ${what}`);
    return true;
  }, `built with an address that is ${what}`);
}
for (const value of ACCEPTED) {
  set(value);
  await configure();
}

// The real command, as Vercel runs it: it fails and writes nothing.
set(undefined);
const outDir = "node_modules/.no-address-build";
const run = spawnSync(process.execPath, ["node_modules/vite/bin/vite.js", "build", "--mode", mode, "--outDir", outDir], {
  cwd: root,
  encoding: "utf8",
});
assert.notEqual(run.status, 0, "vite build without an address must fail");
assert.match(run.stderr + run.stdout, new RegExp(`${NAME} is missing or empty`));
assert.ok(!existsSync(new URL(`../${outDir}`, import.meta.url)), "a failed build wrote files");
set(before);

console.log(`Build address: refused when ${Object.keys(REFUSED).join(", ")}; accepted ${ACCEPTED.length} good addresses`);
