// Checks the Ask page against a fake API: error messages, keeping the question,
// Retry, the optional incident date, the old-law labels, and the answer layout
// at 360 px and desktop widths with saved answers (scripts/fixtures). Needs no
// backend.
//
//   npm run dev                         (in another window)
//   node scripts/test-query-page.mjs [url] [screenshot folder]
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { chromium } from "playwright";

const url = process.argv[2] ?? "http://localhost:5173";
const shots = process.argv[3];
const QUESTION = "Someone broke into my house last week";
const CORS = { "access-control-allow-origin": "*", "access-control-allow-headers": "*" };

const section = (act, number) => ({
  act, section: number, title: "Title", snippet: "Text of the section.", similarity: 0.6,
  valid_from: "1860-01-01", version_no: 1, recently_amended: false, judicial_status: null,
});
const ANSWER = {
  query_id: "1", original_query: QUESTION, conversational_summary: "This is the answer.",
  structured_data: {
    laws_applicable: [{ act: "IPC 1860", section: "445" }, { act: "CrPC 1973", section: "154" },
      { act: "BNS 2023", section: "331" }],
    punishments: [{ act: "IPC 1860", section: "453", offence: "House-breaking", fine: "Yes" }],
  },
  confidence_score: 0.6, language: "en", related_questions: [], is_followup: false,
  legal_sections: [section("IPC", "445"), section("CrPC", "154"), section("BNSS", "173")],
  abstained: false, abstention_signals: [], offer_incident_date: true, safety_response: null,
  as_of: "2026-01-01", helplines: [], citations_grounded: true, sections_carried_forward: false,
  processing_time_ms: 1,
};
const error = (code, message) => ({ error: { code, message } });

const browser = await chromium.launch();

async function askPage(replies) {
  const page = await browser.newPage({ viewport: { width: 390, height: 844 } });
  const requests = [];
  await page.route("**/api/v1/legal/query", async (route) => {
    if (route.request().method() === "OPTIONS") return route.fulfill({ status: 204, headers: CORS });
    requests.push(route.request().postDataJSON());
    const [status, json] = replies.shift();
    if (status === 0) return route.abort();
    return route.fulfill({ status, json, headers: CORS });
  });
  await page.goto(url, { waitUntil: "load" });
  await page.fill("textarea", QUESTION);
  await page.getByRole("button", { name: "Ask", exact: true }).click();
  return { page, requests, box: page.locator("textarea") };
}

const BUSY = "CaseIQ is busy, please try again in a minute.";
const failures = [
  [503, error("llm_temporarily_unavailable", BUSY), "No answer yet", BUSY, true],
  [429, error("rate_limited", "Too many requests (40 per 1 hour)"), "You've reached the question limit",
    "Too many requests (40 per 1 hour)", true],
  [403, error("query_blocked", "This query was flagged."), "CaseIQ can't help with this question",
    "This query was flagged.", false],
  [500, error("internal_error", "Something went wrong."), "Something went wrong", "Something went wrong.", true],
  [0, null, "Could not reach the server", "Check your connection", true],
];
for (const [status, body, title, message, canRetry] of failures) {
  const { page, requests, box } = await askPage([[status, body], [200, ANSWER]]);
  const alert = page.getByRole("alert");
  await alert.waitFor();
  const text = await alert.innerText();
  assert.ok(text.includes(title) && text.includes(message), `${status}: ${text}`);
  assert.equal(await box.inputValue(), QUESTION, `${status}: question lost`);
  const retry = page.getByRole("button", { name: "Retry" });
  assert.equal(await retry.count(), canRetry ? 1 : 0, `${status}: Retry button`);
  if (shots) await page.screenshot({ path: `${shots}/error-${status}.png` });
  if (canRetry) {
    await retry.click();
    await page.getByText("This is the answer.").waitFor();
    assert.equal(requests[1].query, QUESTION);
    assert.equal(await box.inputValue(), "", `${status}: box not cleared after success`);
    assert.equal(await alert.count(), 0);
  }
  await page.close();
}

// A question from an example button is kept too.
{
  const { page, box } = await askPage([[200, ANSWER], [503, error("x", BUSY)]]);
  await page.getByText("This is the answer.").waitFor();
  await page.getByRole("button", { name: "New conversation" }).click();
  await page.getByRole("button", { name: "What is the punishment for murder?" }).click();
  await page.getByRole("alert").waitFor();
  assert.equal(await box.inputValue(), "What is the punishment for murder?");
  await page.close();
}

// The answer comes first, with old-law labels; the date is an optional extra.
{
  const dated = { ...ANSWER, conversational_summary: "Dated answer.", offer_incident_date: false };
  const { page, requests } = await askPage([[200, ANSWER], [503, error("x", BUSY)], [200, dated]]);
  await page.getByText("This is the answer.").waitFor();
  assert.ok(await page.locator("textarea").isEnabled());
  const count = (text) => page.getByText(text).count();
  assert.equal(await count("Replaced by BNS from 1 July 2024"), 2, "IPC law and punishment");
  assert.equal(await count("Replaced by BNSS from 1 July 2024"), 1, "CrPC law");
  await page.getByRole("button", { name: "2 sources" }).click();
  assert.equal(await count("Replaced by BNS from 1 July 2024"), 3, "and the IPC source");
  assert.equal(await count("Replaced by BNSS from 1 July 2024"), 2, "and the CrPC source");
  if (shots) await page.screenshot({ path: `${shots}/answer.png`, fullPage: true });

  await page.locator("input[type=date]").fill("2024-01-01");
  await page.getByRole("button", { name: "Check with this date" }).click();
  await page.getByRole("button", { name: "Retry" }).click();
  await page.getByText("Dated answer.").waitFor();
  assert.deepEqual(requests.map((r) => r.incident_date), [null, "2024-01-01", "2024-01-01"]);
  assert.equal(await count("This is the answer."), 0, "the dated answer replaces the first one");
  await page.close();
}

// The answer layout, with saved answers, on a phone and a desktop screen.
const SAVED = JSON.parse(readFileSync(new URL("./fixtures/saved-answers.json", import.meta.url), "utf8")).answers;
const VIEWPORTS = { "360": { width: 360, height: 740 }, desktop: { width: 1366, height: 800 } };

async function savedAnswerPage(question, viewport) {
  const page = await browser.newPage({ viewport });
  await page.route("**/api/v1/legal/query", async (route) => {
    if (route.request().method() === "OPTIONS") return route.fulfill({ status: 204, headers: CORS });
    return route.fulfill({ status: 200, json: SAVED[route.request().postDataJSON().query], headers: CORS });
  });
  await page.goto(url, { waitUntil: "load" });
  await page.fill("textarea", question);
  await page.locator("form").getByRole("button", { name: "Ask" }).click();
  await page.getByText(SAVED[question].conversational_summary).waitFor();
  await page.waitForTimeout(800); // the smooth scroll to the answer
  return page;
}

async function boxIsOnScreen(page, where) {
  const box = await page.locator("textarea").boundingBox();
  const height = page.viewportSize().height;
  assert.ok(box && box.y >= 0 && box.y + box.height <= height, `question box off screen ${where}: ${JSON.stringify(box)}`);
}

for (const [name, viewport] of Object.entries(VIEWPORTS)) {
  for (const question of Object.keys(SAVED)) {
    const page = await savedAnswerPage(question, viewport);
    const label = `${name}, "${question}"`;
    const answer = SAVED[question];
    const sd = answer.structured_data;
    const text = () => page.locator("main").first().innerText();

    // The question box stays on screen, wherever the page is scrolled.
    await boxIsOnScreen(page, `after the answer, ${label}`);
    await page.evaluate(() => window.scrollTo(0, document.body.scrollHeight / 2));
    await boxIsOnScreen(page, `half way down, ${label}`);
    const wide = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth);
    assert.ok(!wide, `sideways scrolling, ${label}`);
    if (shots) await page.screenshot({ path: `${shots}/${name}-${answer.query_id}-answer.png` });

    // Current law first in "What applies"; the old codes are labelled.
    const firstLaw = page.locator("ul li", { has: page.getByText("§") }).first();
    assert.ok((await firstLaw.innerText()).includes("BNS"), `first law is not BNS, ${label}`);
    assert.ok(await page.getByText("Old law equivalent").count() >= 2, `no old-law label, ${label}`);
    const oldLabel = page.getByText("Old law equivalent", { exact: true }).first();
    const replaced = oldLabel.locator("xpath=following-sibling::span[1]");
    const [a, b] = [await oldLabel.boundingBox(), await replaced.boundingBox()];
    assert.ok(b.x >= a.x + a.width || b.y >= a.y + a.height, `labels overlap, ${label}`);
    assert.ok(!(await text()).includes("equivalentReplaced"), `labels run together, ${label}`);

    // No match strength and no deadlines, but steps, rights and do and don't stay.
    const briefing = await text();
    assert.ok(!briefing.includes("Match strength"), `match strength shown, ${label}`);
    const deadline = sd.critical_deadlines[0];
    assert.ok(!briefing.includes(deadline.what) && !briefing.includes(deadline.consequence), `deadline shown, ${label}`);
    for (const shown of [sd.immediate_steps[0].action, sd.your_rights[0].right, sd.dos_and_donts.dos[0]]) {
      assert.ok(briefing.includes(shown), `missing "${shown}", ${label}`);
    }

    // Sources collapsed to "N sources", only cited sections, the rest under "Also found".
    const cited = new Set([...sd.laws_applicable, ...sd.punishments].map((c) => `${c.act.split(" ")[0]} ${c.section}`));
    const found = answer.legal_sections.map((s) => `${s.act} ${s.section}`);
    const sources = found.filter((s) => cited.has(s));
    const cards = page.locator(`section[aria-label="Sources"] article`);
    const toggle = page.getByRole("button", { name: `${sources.length} sources` });
    assert.equal(await toggle.getAttribute("aria-expanded"), "false", `sources open by default, ${label}`);
    assert.equal(await cards.count(), 0, `cards shown, ${label}`);
    await toggle.click();
    assert.equal(await cards.count(), sources.length, `only cited sections, ${label}`);
    await page.getByRole("button", { name: `Also found (${found.length - sources.length})` }).click();
    assert.equal(await cards.count(), found.length, `also found, ${label}`);

    // Current law first, among the sources and among the rest.
    const isOld = (head) => /^(IPC|CrPC)/.test(head.trim());
    const heads = await cards.locator("header").allInnerTexts();
    for (const group of [heads.slice(0, sources.length), heads.slice(sources.length)]) {
      const firstOld = group.findIndex(isOld);
      assert.ok(firstOld === -1 || group.slice(firstOld).every(isOld), `old law before new law: ${group}, ${label}`);
    }

    // Long text is a preview with "Show full text".
    const more = page.getByRole("button", { name: "Show full text" }).first();
    if (await more.count()) {
      const card = cards.filter({ has: more }).first();
      const before = (await card.innerText()).length;
      await more.click();
      assert.ok((await card.innerText()).length > before, `full text not shown, ${label}`);
    }

    // Current-law cards say 1 July 2024, never the stored document date.
    const dates = await text();
    assert.ok(!dates.includes("2025-10-06"), `stored BNS date shown, ${label}`);
    assert.ok(dates.includes("In force from 1 July 2024"), `no commencement date, ${label}`);

    // Short cognizable, bail and court values only; no schedule text.
    const shown = await text();
    for (const attrs of answer.legal_sections.flatMap((s) => s.offence_attributes ?? [])) {
      for (const raw of [attrs.cognizable_raw, attrs.bailable_raw].filter((r) => r.length > 30)) {
        assert.ok(!shown.includes(raw.slice(0, 30)), `schedule text shown: ${raw.slice(0, 40)}, ${label}`);
      }
    }
    const pills = await page.locator("span", { hasText: /^(Cognizable|Bail): / }).allInnerTexts();
    assert.ok(pills.length > 0, `no cognizable or bail values, ${label}`);
    for (const p of pills) assert.match(p, /^(Cognizable|Bail): (Yes|No|Conditional, see section)$/, label);

    await boxIsOnScreen(page, `at the end, ${label}`);
    if (shots) await page.screenshot({ path: `${shots}/${name}-${answer.query_id}-full.png`, fullPage: true });
    await page.close();
  }
}

await browser.close();
console.log("Ask page: all checks passed");
