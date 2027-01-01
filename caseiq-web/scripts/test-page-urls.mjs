// FE-09: every page has its own address. An address opened directly shows its
// page, the browser's Back and Forward buttons move between pages, a page's
// own Back button returns to the page before it, and unsaved changes to a
// letter are not lost without asking. Also checks the rules in vercel.json:
// page addresses get index.html, /api and missing files never do. Needs no
// backend.
//
//   npm run test:pages -- test-page-urls.mjs
//
// The vercel.json checks need the page tests' own server (page-server.mjs).
import assert from "node:assert/strict";
import { chromium } from "playwright";
import { noSidewaysScroll, VIEWPORTS } from "./layout-checks.mjs";

const url = process.argv[2] ?? "http://127.0.0.1:4175";
const CORS = { "access-control-allow-origin": "*", "access-control-allow-headers": "*" };

// Address, main heading, browser title, and the menu entry marked as current.
const PAGES = [
  ["/", "Ask a legal question", "CaseIQ — Indian Law, Cited", "Ask"],
  ["/sections", "Look up a specific section", "Look up a section — CaseIQ", "Look up a section"],
  ["/browse", "All sections, by act", "Browse by act — CaseIQ", "Browse by act"],
  ["/arrest-and-bail", "Can I be arrested for this?", "Arrest & bail — CaseIQ", "Arrest & bail"],
  ["/rights", "Your rights on arrest", "Your rights on arrest — CaseIQ", "Your rights"],
  ["/guides", "What you're entitled to, step by step", "Situation guides — CaseIQ", "Situation guides"],
  ["/guides/fir-refused", null, /— CaseIQ$/, "Situation guides"],
  ["/file-complaint", "File a complaint", "File a complaint — CaseIQ", "File a complaint"],
  ["/my-complaints", "Your past complaints", "Your past complaints — CaseIQ", null],
  ["/news", "News", "News — CaseIQ", "News"],
  ["/stations", "Nearest police stations", "Nearby stations — CaseIQ", "Nearby stations"],
  ["/account", "Log in or create an account", "Account — CaseIQ", "Guest"],
  ["/privacy", "Privacy Policy", "Privacy Policy — CaseIQ", null],
  ["/terms", "Terms of Use", "Terms of Use — CaseIQ", null],
  ["/stations/", "Nearest police stations", "Nearby stations — CaseIQ", "Nearby stations"],
  ["/guides/no-such-guide", "Page not found", "Page not found — CaseIQ", "Situation guides"],
  ["/no-such-page", "Page not found", "Page not found — CaseIQ", null],
];

const browser = await chromium.launch();

/** A page that can reach only the site under test. */
async function newPage(viewport) {
  const page = await browser.newPage({ viewport });
  await page.route((u) => u.origin !== new URL(url).origin, (route) => route.abort());
  page.errors = [];
  page.on("pageerror", (e) => page.errors.push(String(e)));
  return page;
}
const heading = (page, text) => page.getByRole("main").getByRole("heading", { level: 1, name: text, exact: true });
const at = (page, path) => page.waitForFunction((p) => location.pathname === p, path);

// The rules in vercel.json.
{
  const html = await (await fetch(url)).text();
  for (const [path] of PAGES) {
    const res = await fetch(url + path);
    assert.equal(res.status, 200, `status of ${path}`);
    assert.equal(await res.text(), html, `${path} gets index.html`);
  }
  for (const path of ["/api", "/api/v1/health", "/api/v1/complaints/history", "/assets/old-build.js", "/assets/old-build", "/missing.js", "/robots.txt"]) {
    assert.equal((await fetch(url + path)).status, 404, `${path} must not get index.html`);
  }
  const assets = [...html.matchAll(/(?:src|href)="(\/[^"]+\.(?:js|css|svg))"/g)].map((m) => m[1]);
  assert.ok(assets.some((a) => a.startsWith("/assets/")), `no built files in index.html: ${assets}`);
  for (const path of assets) {
    const type = (await fetch(url + path)).headers.get("content-type");
    assert.doesNotMatch(type, /html/, `${path} is sent as the file it is`);
  }
  console.log(`vercel.json: ${PAGES.length} addresses get index.html; /api, missing files and ${assets.length} real files do not`);
}

// Opened directly, each address shows its own page.
await Promise.all(Object.entries(VIEWPORTS).map(async ([name, viewport]) => {
  const page = await newPage(viewport);
  for (const [path, h1, title, current] of PAGES) {
    const label = `${name}, ${path}`;
    await page.goto(url + path, { waitUntil: "load" });
    await (h1 ? heading(page, h1) : page.getByRole("link", { name: "← All situation guides" })).waitFor();
    assert.equal(await page.getByRole("main").count(), 1, `one main, ${label}`);
    if (typeof title === "string") assert.equal(await page.title(), title, `title, ${label}`);
    else assert.match(await page.title(), title, `title, ${label}`);
    // Read from the drawer at phone widths too, where it is hidden until opened.
    const marked = await page.locator("nav").last().locator("[aria-current=page]").evaluateAll((all) => all.map((a) => a.getAttribute("aria-label")));
    assert.deepEqual(marked, current ? [current] : [], `current menu entry, ${label}`);
    await noSidewaysScroll(page, label);
  }
  assert.deepEqual(page.errors, [], `errors on the page, ${name}`);
  await page.close();
}));
console.log(`${Object.keys(VIEWPORTS).join("/")}: ${PAGES.length} addresses opened directly, each with its page, title and menu entry`);

// Back and Forward, and the pages' own Back buttons.
for (const name of ["360", "1366"]) {
  const page = await newPage(VIEWPORTS[name]);
  const menu = page.getByRole("button", { name: "Open navigation menu" });
  const open = async (entry) => {
    if (await menu.isVisible()) await menu.click();
    await page.getByRole("link", { name: entry, exact: true }).first().click();
  };
  await page.goto(url, { waitUntil: "load" });
  await open("Your rights");
  await at(page, "/rights");
  await open("Situation guides");
  await page.locator("main li a").first().click();
  await page.getByRole("link", { name: "← All situation guides" }).waitFor();
  const guide = await page.evaluate(() => location.pathname);
  assert.match(guide, /^\/guides\/.+/, "a guide has its own address");

  for (const [path, h1] of [["/guides", "What you're entitled to, step by step"], ["/rights", "Your rights on arrest"], ["/", "Ask a legal question"]]) {
    await page.goBack();
    await at(page, path);
    await heading(page, h1).waitFor();
  }
  await page.goForward();
  await heading(page, "Your rights on arrest").waitFor();
  await page.reload({ waitUntil: "load" });
  await heading(page, "Your rights on arrest").waitFor();

  // The same entry twice adds nothing to go back through.
  await open("Your rights");
  await page.locator("footer").getByRole("link", { name: "Privacy Policy" }).click();
  await heading(page, "Privacy Policy").waitFor();
  assert.equal(await page.evaluate(() => scrollY), 0, "a new page starts at the top");
  await page.getByRole("button", { name: "← Back" }).click();
  await heading(page, "Your rights on arrest").waitFor();

  // Back closes the phone menu along with the page under it.
  if (await menu.isVisible()) {
    await menu.click();
    await page.goBack();
    await heading(page, "Ask a legal question").waitFor();
    assert.equal(await menu.getAttribute("aria-expanded"), "false", "menu closed by Back");
  }

  // Someone who came straight to a page has no page before it here.
  const direct = await newPage(VIEWPORTS[name]);
  await direct.goto(`${url}/privacy`, { waitUntil: "load" });
  await direct.getByRole("button", { name: "← Back" }).click();
  await heading(direct, "Ask a legal question").waitFor();

  // A link opens in a new tab like any other.
  await direct.goto(`${url}/guides`, { waitUntil: "load" });
  const [tab] = await Promise.all([
    direct.context().waitForEvent("page"),
    direct.locator("main li a").first().click({ modifiers: ["ControlOrMeta"] }),
  ]);
  await tab.waitForURL(/\/guides\/.+/);
  assert.equal(new URL(direct.url()).pathname, "/guides", "the first tab stays where it was");
  assert.deepEqual([...page.errors, ...direct.errors], [], `errors on the page, ${name}`);
  await direct.close();
  await page.close();
  console.log(`${name}: Back, Forward, reload, the pages' own Back buttons and a new tab`);
}

// Unsaved changes to a letter: Back and links ask first, and "stay" keeps them.
{
  const page = await newPage(VIEWPORTS["1366"]);
  const complaint = {
    id: "fixture", complaint_type: "written_complaint", complainant_name: "Test Complainant", status: "generated",
    generated_draft: "To,\nThe Station House Officer,", pdf_available: true, download_url: "/api/v1/complaints/fixture/download?token=t",
    disclaimer: "Draft only.", grounded: false, legal_sections: [],
  };
  await page.route("**/api/v1/complaints", (route) =>
    route.request().method() === "OPTIONS"
      ? route.fulfill({ status: 204, headers: CORS })
      : route.fulfill({ status: 201, json: complaint, headers: CORS }));
  await page.goto(`${url}/rights`, { waitUntil: "load" });
  await page.getByRole("link", { name: "File a complaint" }).first().click();
  await page.locator("select").first().selectOption("written_complaint");
  await page.locator('input[type="date"]').fill("2026-08-15");
  await page.getByPlaceholder("e.g. Residence in Shivajinagar, Pune").fill("Pune");
  await page.getByRole("button", { name: "Next" }).click();
  await page.getByText("Your full name").locator("..").locator("input").fill("Test Complainant");
  await page.getByText("Your address").locator("..").locator("textarea").fill("Pune");
  await page.getByRole("button", { name: "Next" }).click();
  await page.getByPlaceholder("Describe the incident in your own words, as fully as you can.").fill("Two men took my purse.");
  await page.getByRole("button", { name: "Next" }).click();
  await page.getByRole("button", { name: "Generate draft" }).click();
  const letter = page.getByRole("textbox", { name: "Your letter" });
  await letter.fill("My own words");

  const asked = [];
  let answer = "dismiss";
  page.on("dialog", (d) => {
    asked.push(d.message());
    return d[answer]();
  });
  await page.evaluate(() => history.back());
  await page.waitForTimeout(300);
  await at(page, "/file-complaint");
  assert.equal(await letter.inputValue(), "My own words", "edit kept after staying");
  await page.getByRole("link", { name: "News" }).first().click();
  assert.equal(await letter.inputValue(), "My own words", "edit kept after staying, by link");
  assert.equal(asked.length, 2, `asked once each time: ${asked}`);
  assert.match(asked[0], /not saved/);
  answer = "accept";
  await page.evaluate(() => history.back());
  await heading(page, "Your rights on arrest").waitFor();
  assert.equal(asked.length, 3, "asked before leaving");
  await page.getByRole("link", { name: "News" }).first().click();
  await heading(page, "News").waitFor();
  assert.equal(asked.length, 3, "not asked with nothing to lose");
  assert.deepEqual(page.errors, [], "errors on the page, unsaved letter");
  await page.close();
  console.log("Unsaved letter: Back and links ask first; staying keeps the edit");
}

await browser.close();
console.log("Page addresses: all checks passed");
