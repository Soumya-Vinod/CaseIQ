// FE-10: the stations page, with its map library and list of stations, is
// loaded only when it is opened, and the first script stays under 500 kB. If
// its file cannot be loaded, the page says so and the rest of the site still
// works. Needs a build, not the dev server, and no backend.
//
//   npm run test:pages -- test-stations-on-demand.mjs
import assert from "node:assert/strict";
import { chromium } from "playwright";

const url = process.argv[2] ?? "http://127.0.0.1:4175";
const LIMIT = 500_000;
const STATIONS = /\/assets\/PoliceStationsPage-/;

const browser = await chromium.launch();
async function newPage() {
  const page = await browser.newPage();
  await page.route((u) => u.origin !== new URL(url).origin, (route) => route.abort());
  page.files = [];
  page.on("request", (r) => page.files.push(r.url()));
  return page;
}
const open = (page, entry) => page.getByRole("link", { name: entry, exact: true }).first().click();

{
  const page = await newPage();
  await page.goto(url, { waitUntil: "load" });
  for (const entry of ["File a complaint", "News", "Situation guides"]) await open(page, entry);
  assert.deepEqual(page.files.filter((f) => STATIONS.test(f)), [], "stations files loaded before the page was opened");
  const scripts = page.files.filter((f) => f.startsWith(url) && f.endsWith(".js"));
  assert.equal(scripts.length, 1, `one first script: ${scripts}`);
  const text = await (await fetch(scripts[0])).text();
  const size = Buffer.byteLength(text);
  assert.ok(size < LIMIT, `first script is ${size} bytes, limit ${LIMIT}`);
  assert.ok(!text.includes("leaflet-container"), "the map library is in the first script");

  await open(page, "Nearby stations");
  await page.locator(".leaflet-container").waitFor();
  const loaded = page.files.filter((f) => STATIONS.test(f)).map((f) => f.split(".").pop()).sort();
  assert.deepEqual(loaded, ["css", "js"], "the stations page's own files");
  console.log(`First script ${Math.round(size / 1000)} kB, without the map; the stations page brings its own files when opened`);
  await page.close();
}

// A tab left open since before a deploy asks for a file that is gone.
{
  const page = await newPage();
  await page.goto(url, { waitUntil: "load" });
  await page.route(STATIONS, (route) => route.fulfill({ status: 404, body: "Not found" }));
  await open(page, "Nearby stations");
  await page.getByRole("alert").filter({ hasText: "Couldn't load this page." }).waitFor();
  await open(page, "News");
  await page.getByRole("heading", { level: 1, name: "News" }).waitFor();
  assert.equal(await page.getByText("Couldn't load this page.").count(), 0, "message gone on another page");
  await open(page, "Nearby stations");
  await page.getByRole("alert").waitFor();
  await page.unroute(STATIONS);
  await page.getByRole("button", { name: "Reload" }).click();
  await page.locator(".leaflet-container").waitFor();
  console.log("Stations file missing: the page says so, other pages work, and Reload fixes it");
  await page.close();
}
await browser.close();
console.log("Stations on demand: all checks passed");
