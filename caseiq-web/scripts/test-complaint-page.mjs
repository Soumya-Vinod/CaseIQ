// Checks the complaint page against a fake API: the type list, the incident
// date limit, and the draft's sources at 360 px and desktop widths. The draft
// is written over real corpus sections from scripts/fixtures/saved-answers.json;
// any scripts/fixtures/production-complaint-*.json file, one response saved
// from the live site, is checked the same way. Needs no backend.
//
//   npm run dev                         (in another window)
//   node scripts/test-complaint-page.mjs [url] [screenshot folder]
import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import { chromium } from "playwright";

const url = process.argv[2] ?? "http://localhost:5173";
const shots = process.argv[3];
const CORS = { "access-control-allow-origin": "*", "access-control-allow-headers": "*" };
const FIXTURES = new URL("./fixtures/", import.meta.url);

const beats = JSON.parse(readFileSync(new URL("saved-answers.json", FIXTURES), "utf8")).answers["My husband beats me"];
const DRAFT = [
  "To,",
  "The Station House Officer,",
  "",
  "Subject: Complaint of cruelty and physical assault by my husband",
  "",
  "The acts described above amount to cruelty under Section 85 of the Bharatiya Nyaya",
  "Sanhita, 2023 (Section 498A of the Indian Penal Code, 1860 for acts before 1 July 2024),",
  "and voluntarily causing hurt, punishable under IPC Section 323.",
  "",
  "I request that my complaint be registered and that I be given a copy, free of cost.",
].join("\n");
const COMPLAINTS = {
  written: {
    id: "fixture-complaint", complaint_type: "written_complaint", complainant_name: "Test Complainant",
    status: "draft", generated_draft: DRAFT, pdf_available: true, download_url: "/api/v1/complaints/x/pdf",
    disclaimer: "This is a draft for reference, not legal advice.", grounded: true,
    legal_sections: beats.legal_sections,
    // What the draft cites, in display order, and how many others there are.
    expect: { sources: ["BNS 85", "IPC 498A", "IPC 323"], others: 4 },
  },
};
for (const file of readdirSync(FIXTURES).filter((f) => /^production-complaint-.*\.json$/.test(f))) {
  COMPLAINTS[file.replace(/\.json$/, "")] = JSON.parse(readFileSync(new URL(file, FIXTURES), "utf8"));
}
const VIEWPORTS = { "360": { width: 360, height: 740 }, desktop: { width: 1366, height: 800 } };

const browser = await chromium.launch();

function today() {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

async function complaintPage(viewport, reply) {
  const page = await browser.newPage({ viewport });
  await page.route("**/api/v1/complaints", async (route) => {
    if (route.request().method() === "OPTIONS") return route.fulfill({ status: 204, headers: CORS });
    return route.fulfill({ status: 201, json: reply, headers: CORS });
  });
  await page.goto(url, { waitUntil: "load" });
  const menu = page.getByRole("button", { name: "Open navigation menu" });
  if (await menu.isVisible()) await menu.click();
  await page.getByRole("button", { name: "File a complaint" }).first().click();
  await page.getByText("Type of complaint").waitFor();
  return page;
}

// The type list has no FIR, and the incident date cannot be in the future.
{
  const page = await complaintPage(VIEWPORTS["360"], COMPLAINTS.written);
  const types = await page.locator("select option").allInnerTexts();
  assert.ok(!types.some((t) => /FIR/.test(t)), `FIR offered: ${types}`);
  assert.ok(types.includes("Written Complaint"), `types: ${types}`);

  const date = page.locator('input[type="date"]');
  assert.equal(await date.getAttribute("max"), today(), "date picker max is today");
  await page.locator("select").first().selectOption("written_complaint");
  await page.getByPlaceholder("e.g. Residence in Shivajinagar, Pune").fill("Residence in Pune");
  await date.fill("2099-01-01");
  await page.getByText("The date can't be in the future").waitFor();
  assert.ok(await page.getByRole("button", { name: "Next" }).isDisabled(), "Next with a future date");
  await date.fill(today());
  assert.equal(await page.getByText("The date can't be in the future").count(), 0, "error after a valid date");
  assert.ok(await page.getByRole("button", { name: "Next" }).isEnabled(), "Next with today's date");
  await page.close();
}

async function fillForm(page) {
  await page.locator("select").first().selectOption("written_complaint");
  await page.locator('input[type="date"]').fill("2026-08-15");
  await page.getByPlaceholder("e.g. Residence in Shivajinagar, Pune").fill("Residence in Pune");
  await page.getByRole("button", { name: "Next" }).click();
  await page.getByText("Your full name").locator("..").locator("input").fill("Test Complainant");
  await page.getByText("Your address").locator("..").locator("textarea").fill("123 Test Street, Pune");
  await page.getByRole("button", { name: "Next" }).click();
  await page.getByPlaceholder("Describe the incident in your own words, as fully as you can.").fill("My husband beats me.");
  await page.getByRole("button", { name: "Next" }).click();
  await page.getByRole("button", { name: "Generate draft" }).click();
  await page.getByText("Your complaint draft").waitFor();
}

const keyOf = (s) => `${s.act.split(" ")[0]} ${s.section}`;
const isOld = (head) => /^(IPC|CrPC)/.test(head.trim());

// The draft's sources: only what it cites, current law first, the rest collapsed.
for (const [name, viewport] of Object.entries(VIEWPORTS)) {
  for (const [id, complaint] of Object.entries(COMPLAINTS)) {
    const label = `${name}, ${id}`;
    const page = await complaintPage(viewport, complaint);
    await fillForm(page);

    const wide = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth);
    assert.ok(!wide, `sideways scrolling, ${label}`);
    const panel = page.locator(`section[aria-label="Sources"]`);
    const rows = panel.locator("article");
    const heads = async () => (await rows.locator("header").allInnerTexts()).map((h) => h.replace(/\s*§\s*/, " ").split("\n")[0].trim());

    const expect = complaint.expect;
    const inline = await rows.count();
    if (expect) assert.equal(inline, Math.min(2, expect.sources.length), `inline sources, ${label}`);
    if (shots) {
      await panel.scrollIntoViewIfNeeded();
      await page.screenshot({ path: `${shots}/complaint-${name}-${id}.png` });
    }
    const more = panel.getByRole("button", { name: /^\+ \d+ more sources?$/ });
    if (await more.count()) await more.click();
    const sources = await heads();
    if (expect) assert.deepEqual(sources.map((h) => h.replace(/^(\w+)\s+/, "$1 ")), expect.sources, `sources, ${label}`);

    const also = panel.getByRole("button", { name: /^Also found \(\d+\)/ });
    if (expect?.others) {
      assert.equal(await also.innerText().then((t) => t.match(/\d+/)[0]), String(expect.others), `also found, ${label}`);
    }
    if (await also.count()) {
      assert.equal(await also.getAttribute("aria-expanded"), "false", `also found open, ${label}`);
      await also.click();
    }
    const all = await heads();
    assert.equal(all.length, complaint.legal_sections.length, `every section listed once, ${label}`);
    for (const group of [all.slice(0, sources.length), all.slice(sources.length)]) {
      const firstOld = group.findIndex(isOld);
      assert.ok(firstOld === -1 || group.slice(firstOld).every(isOld), `old law before new law: ${group}, ${label}`);
    }
    // Each section's text is at most two lines until "Show full text".
    for (let i = 0; i < all.length; i++) {
      const text = rows.nth(i).locator("p").last();
      const lines = await text.evaluate((el) => Math.round(el.getBoundingClientRect().height / parseFloat(getComputedStyle(el).lineHeight)));
      assert.ok(lines <= 2, `${lines} lines of text, ${label}`);
    }
    const showFull = panel.getByRole("button", { name: "Show full text" });
    await showFull.first().click();
    await rows.first().getByRole("button", { name: "View full details →" }).waitFor();
    assert.ok(!(await page.locator("main").first().innerText()).includes("equivalentReplaced"), `labels run together, ${label}`);
    assert.ok(complaint.legal_sections.every((s) => all.includes(keyOf(s).replace(/^(\w+)\s+/, "$1 "))), `missing section, ${label}`);
    if (shots) await page.screenshot({ path: `${shots}/complaint-${name}-${id}-full.png`, fullPage: true });
    await page.close();
  }
}

await browser.close();
console.log("Complaint page: all checks passed");
