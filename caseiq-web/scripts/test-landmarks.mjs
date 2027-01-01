// FE-08: the page has exactly one main landmark. The app shell draws <main>
// and each page sits inside it as a <section>. Checked on every tab, an
// open situation guide, and the account, privacy and terms pages, at
// 360/768/1024/1366; and in the source, so the complaint draft and other
// views reached only through the API cannot bring a second one back.
// Needs no backend.
//
//   npm run dev                         (in another window)
//   node scripts/test-landmarks.mjs [url]
import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import { chromium } from "playwright";
import { VIEWPORTS } from "./layout-checks.mjs";

const url = process.argv[2] ?? "http://localhost:5173";
const TABS = ["Ask", "Look up a section", "Browse by act", "Arrest & bail", "Your rights", "Situation guides", "File a complaint", "News", "Nearby stations"];

// Only App.tsx may draw <main>.
const src = new URL("../src/", import.meta.url);
const extra = readdirSync(src, { recursive: true })
  .filter((f) => /\.tsx$/.test(f) && !/^App\.tsx$/.test(f))
  .filter((f) => /<main[\s>]/.test(readFileSync(new URL(f.replaceAll("\\", "/"), src), "utf8")));
assert.deepEqual(extra, [], `<main> outside App.tsx: ${extra.join(", ")}`);

async function openMenu(page) {
  const menu = page.getByRole("button", { name: "Open navigation menu" });
  if (await menu.isVisible()) await menu.click();
}

async function oneMain(page, label) {
  const count = await page.getByRole("main").count();
  assert.equal(count, 1, `${count} main landmarks, ${label}`);
  assert.equal(await page.locator("main main").count(), 0, `nested main, ${label}`);
}

const browser = await chromium.launch();
for (const [name, viewport] of Object.entries(VIEWPORTS)) {
  const page = await browser.newPage({ viewport });
  await page.goto(url, { waitUntil: "load" });
  const seen = [];
  for (const tab of TABS) {
    await openMenu(page);
    await page.getByRole("link", { name: tab, exact: true }).first().click();
    await oneMain(page, `${name}, ${tab}`);
    seen.push(tab);
  }
  await openMenu(page);
  await page.getByRole("link", { name: "Situation guides", exact: true }).first().click();
  await page.locator("main li a").nth(1).click();
  await page.getByRole("link", { name: "← All situation guides" }).waitFor();
  await oneMain(page, `${name}, a situation guide`);
  seen.push("a guide");
  for (const link of ["Privacy Policy", "Terms of Use", "Log in"]) {
    await page.locator("footer").getByRole("link", { name: link, exact: true }).click();
    await oneMain(page, `${name}, ${link}`);
    seen.push(link);
  }
  console.log(`${name}: one main on ${seen.join(", ")}`);
  await page.close();
}
await browser.close();
console.log("Landmarks: all checks passed");
