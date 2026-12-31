// Checks the complaint page against a fake API: the type list, the incident
// date limit, the draft's sources at 360 px and desktop widths, and editing
// the letter: its placeholders, the count of details left, and that the
// download saves the edit first. The draft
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
// A letter as the server writes it with no model reply: the user's own
// words, and placeholders for what it still needs.
const SNATCHING = [
  "To,", "The Station House Officer,", "[fill in: police station name],", "Pune.", "",
  "Date: 18 December 2026", "",
  "Subject: Complaint regarding an incident on 10 December 2026 at Pune", "",
  "Respected Sir/Madam,", "",
  "I, Test Complainant, residing at 123 Test Street, Pune, wish to report the following.", "",
  "Two men on a motorcycle snatched my purse near the bus stand.",
  "[fill in: any other details, such as the time and what was taken or damaged, if any]", "",
  "This may amount to an offence under [fill in: BNS section, to be confirmed with the police or an advocate].", "",
  "I request you to register my complaint and take action as per law.", "",
  "Thanking you,", "Yours faithfully,", "Test Complainant", "[Signature]", "",
  "Address: 123 Test Street, Pune", "Enclosures: [fill in: documents attached, if any]",
].join("\n");
const snatching = { ...COMPLAINTS.written, id: "fixture-snatching", generated_draft: SNATCHING };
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

async function fillForm(page, then = "Your complaint draft") {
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
  await page.getByText(then).waitFor();
}

// Someone at risk still gets the letter, with the crisis card above it. If the
// letter fails, the support text is shown in place of the plain error.
{
  const TEXT = /call Tele-MANAS on 14416 \(or 1-800-891-4416\)\. It is free and open 24 hours a day/;
  const line = (name, number) => ({ name, number, when_to_use: "", source_url: "", verified_on: "2026-10-13" });
  const helplines = [line("Tele-MANAS (mental health, 24x7)", "14416"), line("Immediate danger", "112")];
  const page = await complaintPage(VIEWPORTS["360"], { ...COMPLAINTS.written, safety_response: "crisis_support", helplines });
  await fillForm(page);
  const card = page.getByRole("alert").filter({ hasText: "Please talk to someone now" });
  assert.match(await card.innerText(), TEXT);
  assert.deepEqual(await card.getByRole("link").evaluateAll((all) => all.map((a) => a.getAttribute("href"))), ["tel:14416", "tel:112"]);
  assert.ok((await card.boundingBox()).y < (await page.getByText("Your complaint draft").boundingBox()).y, "card above the letter");
  await noSidewaysScroll(page, "crisis card on a complaint");
  await page.close();

  const failing = await complaintPage(VIEWPORTS["360"], COMPLAINTS.written);
  await failing.route("**/api/v1/complaints", (route) =>
    route.request().method() === "OPTIONS"
      ? route.fulfill({ status: 204, headers: CORS })
      : route.fulfill({ status: 503, headers: CORS, json: { error: { code: "crisis_support", message: "Please call Tele-MANAS on 14416." } } }));
  await fillForm(failing, "Please call Tele-MANAS on 14416.");
  await failing.close();
  console.log("360: crisis card above the letter; support text when the letter fails");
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
    await answerFirst(letter.getByRole("heading", { name: "Your letter" }), panel, label);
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

// Editing the letter: the whole letter in a text area, each placeholder
// highlighted under its own words, a count of the details left, a note when
// the PDF will have blanks, and a download that saves the edit first.
for (const [name, viewport] of Object.entries(VIEWPORTS)) {
  const label = `${name}, edit`;
  const page = await complaintPage(viewport, snatching);
  const calls = [];
  await page.route("**/api/v1/complaints/*/draft", async (route) => {
    const req = route.request();
    if (req.method() === "OPTIONS") return route.fulfill({ status: 204, headers: CORS });
    const body = req.postDataJSON();
    calls.push({ method: req.method(), body });
    return route.fulfill({ json: { ...snatching, generated_draft: body.text }, headers: CORS });
  });
  await page.route("**/api/v1/complaints/x/pdf", (route) => {
    calls.push({ method: "GET" });
    return route.fulfill({ body: "%PDF-1.4\n", contentType: "application/pdf", headers: CORS });
  });
  await fillForm(page);

  const box = page.getByRole("textbox", { name: "Your letter" });
  const marks = page.getByTestId("letter-highlights").locator("mark");
  const count = page.locator("#letter-count");
  const blankNote = page.getByText("Some details are blank in the PDF, fill them in by hand before submitting.");
  const cards = page.locator(`section[aria-label="Sources"]`).locator("article, button");
  const cardsBefore = await cards.allInnerTexts();
  assert.equal(await box.inputValue(), SNATCHING, `prefilled with the letter, ${label}`);
  assert.deepEqual(await marks.allInnerTexts(), SNATCHING.match(/\[fill in:[^\]]*\]/g), `highlights, ${label}`);
  assert.equal(await count.innerText(), "4 details still to fill in", `count, ${label}`);
  assert.ok(await blankNote.isVisible(), `blank note with details missing, ${label}`);

  // The highlights sit under the text: the copy under the text area is laid
  // out the same way, and the text area shows all of its text.
  const layout = await page.evaluate(() => {
    const area = document.querySelector("textarea[aria-labelledby='letter-heading']");
    const under = document.querySelector("[data-testid='letter-highlights']");
    const keys = ["fontFamily", "fontSize", "lineHeight", "paddingTop", "paddingLeft", "paddingRight", "whiteSpace", "overflowWrap", "letterSpacing", "borderLeftWidth"];
    const style = (el) => Object.fromEntries(keys.map((k) => [k, getComputedStyle(el)[k]]));
    const a = area.getBoundingClientRect(), u = under.getBoundingClientRect();
    return { area: style(area), under: style(under), width: [a.width, u.width], height: [a.height, u.height], hidden: area.scrollHeight - area.clientHeight };
  });
  assert.deepEqual(layout.area, layout.under, `text area and highlights laid out alike, ${label}`);
  assert.ok(Math.abs(layout.width[0] - layout.width[1]) < 1 && Math.abs(layout.height[0] - layout.height[1]) < 1, `same box: ${JSON.stringify(layout)}, ${label}`);
  assert.ok(layout.hidden <= 1, `${layout.hidden}px of the letter hidden in the text area, ${label}`);
  // Each highlight's first line starts where its words start in the text.
  const first = await marks.first().boundingBox();
  const boxAt = await box.boundingBox();
  assert.ok(first.x >= boxAt.x && first.x + first.width <= boxAt.x + boxAt.width + 1, `highlight inside the box, ${label}`);
  await noSidewaysScroll(page, label);
  if (shots) {
    await box.scrollIntoViewIfNeeded();
    await page.screenshot({ path: `${shots}/complaint-${name}-edit.png` });
  }

  // Filling in the police station and the section leaves the optional two.
  let edited = SNATCHING.replace("[fill in: police station name]", "Shivajinagar Police Station");
  await box.fill(edited);
  assert.equal(await count.innerText(), "3 details still to fill in", `count after one, ${label}`);
  assert.equal(await marks.count(), 3, `highlights after one, ${label}`);
  edited = edited.replace(/\[fill in: BNS section[^\]]*\]/, "Section 304 of the Bharatiya Nyaya Sanhita, 2023");
  await box.fill(edited);
  assert.equal(await count.innerText(), "2 details still to fill in", `count with optional left, ${label}`);
  assert.equal(await blankNote.count(), 0, `blank note with only optional details left, ${label}`);

  if (shots) {
    await page.getByRole("button", { name: "Download PDF" }).scrollIntoViewIfNeeded();
    await page.screenshot({ path: `${shots}/complaint-${name}-edit-actions.png` });
  }
  // The download saves the edit, then fetches the PDF built from it.
  const download = page.waitForEvent("download");
  await page.getByRole("button", { name: "Download PDF" }).click();
  assert.match((await download).suggestedFilename(), /\.pdf$/, `download, ${label}`);
  assert.deepEqual(calls.map((c) => c.method), ["PUT", "GET"], `save before download, ${label}`);
  assert.equal(calls[0].body.text, edited, `saved text, ${label}`);
  assert.equal(await page.getByRole("button", { name: "Saved" }).isDisabled(), true, `saved, ${label}`);
  // Sources do not change while editing.
  assert.deepEqual(await cards.allInnerTexts(), cardsBefore, `sources after editing, ${label}`);

  // With no placeholder left, the count goes away.
  await box.fill(edited.replace(/\[fill in:[^\]]*\]/g, "").replace(/\n{3,}/g, "\n\n"));
  assert.equal(await count.innerText(), "", `count with nothing left, ${label}`);
  assert.equal(await marks.count(), 0, `highlights with nothing left, ${label}`);
  assert.ok(await page.getByRole("button", { name: "Save changes" }).isEnabled(), `save after an edit, ${label}`);
  console.log(`${label}: 4 placeholders highlighted, count 4 > 3 > 2 > none, blank note until the section is filled, saved before download`);
  await page.close();
}

await browser.close();
console.log("Complaint page: all checks passed");
