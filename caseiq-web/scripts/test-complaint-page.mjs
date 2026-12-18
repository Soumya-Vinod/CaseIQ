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
import { answerFirst, inlineCount, isWide, noSidewaysScroll, scrollChecks, sourcesPlaced, VIEWPORTS } from "./layout-checks.mjs";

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
// A long letter over the sections of the real production answer, citing five
// of its six: enough for "+ N more sources" at every width, and for the
// sources column to stick while the letter scrolls.
const breakIn = JSON.parse(readFileSync(new URL("production-break-in.json", FIXTURES), "utf8"));
const LONG_DRAFT = [
  "To,", "The Station House Officer,", "", "Subject: Complaint of house-breaking at my residence", "",
  ...Array.from({ length: 8 }, (_, i) => `${i + 1}. On the night of the incident, the accused entered my house by breaking the lock of the rear door and moved through the rooms while my family slept.`),
  "",
  "The acts described above amount to house-trespass and house-breaking under Section 330 of the Bharatiya Nyaya Sanhita, 2023,",
  "and house-trespass after preparation for hurt under BNS Section 333. For acts before 1 July 2024, the corresponding",
  "offences are house-breaking under Section 445 of the Indian Penal Code, 1860, lurking house-breaking by night under",
  "IPC Section 458, and house-breaking after preparation for hurt under IPC Section 455.",
  "",
  "I request that my complaint be registered and that I be given a copy, free of cost.",
].join("\n");
// Each section also comes back a second time (a second version, the Act
// written "IPC 1860" style); only one card per section may show.
const repeats = breakIn.legal_sections.map((s, i) => ({ ...s, act: i % 2 ? `${s.act} 1860` : s.act, version_no: 2 }));
COMPLAINTS.longLetter = {
  ...COMPLAINTS.written, id: "fixture-long-letter", generated_draft: LONG_DRAFT,
  legal_sections: [...breakIn.legal_sections, ...repeats],
  expect: { sources: ["BNS 330", "BNS 333", "IPC 445", "IPC 458", "IPC 455"], others: 1 },
};
for (const file of readdirSync(FIXTURES).filter((f) => /^production-complaint-.*\.json$/.test(f))) {
  COMPLAINTS[file.replace(/\.json$/, "")] = JSON.parse(readFileSync(new URL(file, FIXTURES), "utf8"));
}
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

    const panel = page.locator(`section[aria-label="Sources"]`);
    // The letter first; sources beside it from 1024 px, after it below that.
    const column = page.locator("aside", { has: panel });
    const letter = column.locator("xpath=preceding-sibling::*[1]");
    await answerFirst(letter.getByRole("heading", { name: "Preview" }), panel, label);
    await sourcesPlaced(letter, column, viewport, label);
    await noSidewaysScroll(page, label);
    const stuck = await scrollChecks(page, column, label);
    const letterTall = (await letter.boundingBox()).height > viewport.height;
    if (isWide(viewport) && letterTall) assert.ok(stuck, `sources never stuck while scrolling, ${label}`);
    await page.evaluate(() => window.scrollTo(0, 0));
    const rows = panel.locator("article");
    const heads = async () => (await rows.locator("header").allInnerTexts()).map((h) => h.replace(/\s*§\s*/, " ").split("\n")[0].trim());

    const expect = complaint.expect;
    const inline = await rows.count();
    assert.ok(inline <= inlineCount(viewport), `${inline} source cards before "+ N more sources", limit ${inlineCount(viewport)}, ${label}`);
    if (expect) assert.equal(inline, Math.min(inlineCount(viewport), expect.sources.length), `inline sources, ${label}`);
    if (shots) {
      await panel.scrollIntoViewIfNeeded();
      await page.screenshot({ path: `${shots}/complaint-${name}-${id}.png` });
    }
    const more = panel.getByRole("button", { name: /^\+ \d+ more sources?$/ });
    if (expect && expect.sources.length > inline) {
      const n = expect.sources.length - inline;
      assert.equal(await more.innerText(), `+ ${n} more source${n === 1 ? "" : "s"}`, `more button, ${label}`);
    }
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
    const distinct = new Set(complaint.legal_sections.map(keyOf));
    assert.equal(all.length, distinct.size, `every section listed once: ${all}, ${label}`);
    assert.equal(new Set(all).size, all.length, `a section shown twice: ${all}, ${label}`);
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
    // With everything open, the sticky column still fits the screen.
    await scrollChecks(page, column, `everything open, ${label}`);
    await noSidewaysScroll(page, `everything open, ${label}`);
    const placed = isWide(viewport) ? `beside the letter${stuck ? ", sticky" : ""}` : "after the letter";
    console.log(`${label}: ${sources.length} sources (${inline} shown, ${placed}), also found ${all.length - sources.length}, order ${all.join(", ")}`);
    if (shots) await page.screenshot({ path: `${shots}/complaint-${name}-${id}-full.png`, fullPage: true });
    await page.close();
  }
}

await browser.close();
console.log("Complaint page: all checks passed");
