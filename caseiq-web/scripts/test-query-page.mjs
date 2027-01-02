// Checks the Ask page against a fake API: the refusal card, error messages, keeping the question,
// Retry, the optional incident date, the old-law labels, the answer layout
// at 360 px and desktop widths with saved answers (scripts/fixtures), and the
// messages for a slow answer with the early /health call (FE-03). Any
// scripts/fixtures/production-*.json file, one response saved from the live
// site, is checked the same way. Needs no backend.
//
//   npm run dev                         (in another window)
//   node scripts/test-query-page.mjs [url] [screenshot folder]
import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import { chromium } from "playwright";
import { answerFirst, inlineCount, isWide, noSidewaysScroll, scrollChecks, sourcesPlaced, VIEWPORTS } from "./layout-checks.mjs";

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

const line = (name, number) => ({ name, number, when_to_use: "", source_url: "", verified_on: "2026-10-13" });
const TELE_MANAS = line("Tele-MANAS (mental health, 24x7)", "14416");
const LEGAL_QUESTION = "I was asking a legal question";
// The crisis card: the page's own text, whatever the API sends.
{
  const { page } = await askPage([[200, {
    ...ANSWER, safety_response: "crisis_support", structured_data: {}, legal_sections: [],
    conversational_summary: "Old text naming another helpline, free and confidential.",
    helplines: [TELE_MANAS, line("Immediate danger", "112")],
  }]]);
  const card = page.getByRole("alert").filter({ hasText: "Please talk to someone now" });
  await card.waitFor();
  const text = await card.innerText();
  assert.ok(text.includes("It is free and open 24 hours a day") && !/confidential|another helpline/.test(text), text);
  assert.equal(await page.getByText("If this is affecting you").count(), 0, "support line on the crisis card");
  // The patterns saw the risk, or an older API sent this: no way past the card.
  assert.equal(await page.getByRole("button", { name: LEGAL_QUESTION }).count(), 0, "button on a pattern match");
  await page.close();
}
// Only the model saw a risk: one tap goes on to the legal answer. A failed try keeps
// the card and can be retried, and adding a date does not bring the card back.
{
  const crisis = {
    ...ANSWER, safety_response: "crisis_support", can_ask_as_legal_question: true, structured_data: {},
    legal_sections: [], helplines: [TELE_MANAS, line("Immediate danger", "112")],
  };
  const dated = { ...ANSWER, conversational_summary: "Dated answer.", offer_incident_date: false };
  const { page, requests } = await askPage([
    [200, crisis], [503, error("x", "Busy.")], [200, { ...ANSWER, helplines: [TELE_MANAS] }], [200, dated]]);
  const card = page.getByRole("alert").filter({ hasText: "Please talk to someone now" });
  const button = card.getByRole("button", { name: LEGAL_QUESTION });
  await button.waitFor();
  const [b, call] = [await button.boundingBox(), await card.getByRole("link").first().boundingBox()];
  assert.ok(b.height >= 44 && b.y > call.y, "the button is easy to tap and below the helplines");
  await noSidewaysScroll(page, "crisis card with the button");
  if (shots) await page.screenshot({ path: `${shots}/crisis-button.png` });
  await button.click();
  await page.getByRole("button", { name: "Retry" }).waitFor();
  assert.ok(await card.isVisible(), "the card stays when the answer fails");
  await page.getByRole("button", { name: "Retry" }).click();
  await page.getByText("This is the answer.").waitFor();
  assert.equal(await card.count(), 0, "the answer replaces the card");
  assert.equal(await page.getByText("If this is affecting you").count(), 1, "support line with the answer");
  await page.locator("input[type=date]").fill("2024-01-01");
  await page.getByRole("button", { name: "Check with this date" }).click();
  await page.getByText("Dated answer.").waitFor();
  assert.deepEqual(requests.map((r) => r.asked_as_legal_question), [false, true, true, true]);
  assert.deepEqual(new Set(requests.map((r) => r.query)).size, 1);
  await page.close();
}
// A legal question about suicide: the answer, then one quiet line.
for (const others of [[], [line("Women's Helpline", "181")]]) {
  const { page } = await askPage([[200, { ...ANSWER, helplines: [TELE_MANAS, ...others] }]]);
  await page.getByText("This is the answer.").waitFor();
  const support = page.getByText("If this is affecting you or someone close to you, Tele-MANAS is free and open 24x7: 14416.");
  assert.equal(await support.count(), 1);
  assert.equal(await support.getByRole("link").getAttribute("href"), "tel:14416");
  assert.equal(await page.getByText("Need help now?").count(), others.length, "urgent numbers");
  await noSidewaysScroll(page, "support line");
  await page.close();
}
console.log("Crisis card and the support line with a legal answer: checked");

// The refusal card: one reason for each check that refused. The best match is
// left out when the reason already gives it. A check this page does not know,
// from an older or newer API, gets a general line.
for (const [signal, reason, showsMatch] of [
  [{ signal: "similarity_floor", value: 0.12, threshold: 0.2 }, "matched at only 12%, under the 20% minimum", false],
  [{ signal: "civil_scope" }, "reads as a civil-law matter", true],
  [{ signal: "relevance_verdict", detail: "no civil remedy" }, "Missing: no civil remedy.", true],
  [{ signal: "relevance_verdict" }, "they don't answer this question.", true],
  [{ signal: "domain_classifier", value: 0.3, threshold: 0.5 }, "Refused by the domain_classifier check.", true],
]) {
  const { page } = await askPage([[200, {
    ...ANSWER, abstained: true, conversational_summary: "CaseIQ covers criminal law only.",
    confidence_score: 0.43, structured_data: {}, legal_sections: [], offer_incident_date: false,
    abstention_signals: [{ value: null, threshold: null, detail: null, ...signal }],
    helplines: [line("Legal aid (NALSA)", "15100")],
  }]]);
  const card = page.getByRole("region", { name: "No confident answer" });
  await card.waitFor();
  const text = await card.innerText();
  assert.ok(text.includes("CaseIQ covers criminal law only.") && text.includes("15100"), text);
  assert.ok(text.includes(reason), `${signal.signal}: ${text}`);
  assert.equal(text.includes("Closest statutory match: 43%."), showsMatch, `${signal.signal}: best match`);
  await noSidewaysScroll(page, `refusal card, ${signal.signal}`);
  await page.close();
}
console.log("Refusal card: checked");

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
  // The two cited sources show at once, under the answer.
  assert.equal(await count("Replaced by BNS from 1 July 2024"), 3, "IPC law, punishment and source");
  assert.equal(await count("Replaced by BNSS from 1 July 2024"), 2, "CrPC law and source");
  if (shots) await page.screenshot({ path: `${shots}/answer.png`, fullPage: true });

  await page.locator("input[type=date]").fill("2024-01-01");
  await page.getByRole("button", { name: "Check with this date" }).click();
  await page.getByRole("button", { name: "Retry" }).click();
  await page.getByText("Dated answer.").waitFor();
  assert.deepEqual(requests.map((r) => r.incident_date), [null, "2024-01-01", "2024-01-01"]);
  assert.equal(await count("This is the answer."), 0, "the dated answer replaces the first one");
  await page.close();
}

// The answer layout, with saved answers, at 360, 768, 1024 and 1366 px.
// saved-answers.json holds hand-written answers over real corpus sections;
// any production-*.json file holds one response saved from the live site.
const FIXTURES = new URL("./fixtures/", import.meta.url);
// Keyed by name, not question: a production answer may share its question
// with a saved one.
const SAVED = Object.fromEntries(
  Object.values(JSON.parse(readFileSync(new URL("saved-answers.json", FIXTURES), "utf8")).answers)
    .map((a) => [a.query_id, a]),
);
for (const file of readdirSync(FIXTURES).filter((f) => /^production-(?!complaint-).*\.json$/.test(f))) {
  const id = file.replace(/\.json$/, "");
  SAVED[id] = { ...JSON.parse(readFileSync(new URL(file, FIXTURES), "utf8")), query_id: id };
}
// Many cited sections, some of them twice: every section of both saved
// answers is cited, and each also comes back as a second version, with the
// Act written as "IPC 1860" style. Only one card per section may show, and no
// more than the limit before "+ N more sources".
{
  const [a, b] = [SAVED["fixture-1"], SAVED["fixture-2"]];
  const rows = [...a.legal_sections, ...b.legal_sections];
  const repeats = rows.map((s, i) => ({ ...s, act: i % 2 ? `${s.act} 1860` : s.act, version_no: 2 }));
  SAVED["many-cited"] = {
    ...b, query_id: "many-cited",
    structured_data: { ...b.structured_data, laws_applicable: rows.map((s) => ({ act: s.act, section: s.section, title: s.title })) },
    legal_sections: [...rows, ...repeats],
  };
}

async function savedAnswerPage(answer, viewport) {
  const page = await browser.newPage({ viewport });
  await page.route("**/api/v1/legal/query", async (route) => {
    if (route.request().method() === "OPTIONS") return route.fulfill({ status: 204, headers: CORS });
    return route.fulfill({ status: 200, json: answer, headers: CORS });
  });
  await page.goto(url, { waitUntil: "load" });
  await page.fill("textarea", answer.original_query);
  await page.locator("form").getByRole("button", { name: "Ask" }).click();
  await page.getByText(answer.conversational_summary.slice(0, 60)).first().waitFor();
  await page.waitForTimeout(800); // the smooth scroll to the answer
  return page;
}

/** Lines a block of text takes, from its height and line height. */
async function lineCount(locator) {
  return locator.evaluate((el) => Math.round(el.getBoundingClientRect().height / parseFloat(getComputedStyle(el).lineHeight)));
}

const actOf = (c) => (c.act ?? "").split(" ")[0].toUpperCase();
const keyOf = (act, section) => `${actOf({ act })} ${String(section).trim()}`;

for (const [name, viewport] of Object.entries(VIEWPORTS)) {
  for (const answer of Object.values(SAVED)) {
    const page = await savedAnswerPage(answer, viewport);
    const label = `${name}, ${answer.query_id}`;
    const sd = answer.structured_data ?? {};
    const text = () => page.locator("main").first().innerText();

    // The answer first; sources beside it from 1024 px, after it below that.
    const panel = page.locator(`section[aria-label="Sources"]`);
    const column = page.locator("aside", { has: panel });
    const answerColumn = column.locator("xpath=preceding-sibling::*[1]");
    await answerFirst(answerColumn.locator("h2, h3").first(), panel, label);
    await sourcesPlaced(answerColumn, column, viewport, label);
    if (!isWide(viewport)) {
      const related = answerColumn.getByText(answer.related_questions?.[0] ?? "\u0000").first();
      if (await related.count()) {
        const [r, c] = [await related.boundingBox(), await column.boundingBox()];
        assert.ok(c.y >= r.y + r.height, `sources before the follow-up questions, ${label}`);
      }
    }
    await noSidewaysScroll(page, label);

    // The question box stays on screen and uncovered, wherever the page is
    // scrolled; the sticky sources column ends above it.
    const form = page.locator("form").filter({ has: page.locator("textarea") });
    const stuck = await scrollChecks(page, column, label, { form });
    const answerTall = (await answerColumn.boundingBox()).height > page.viewportSize().height;
    if (isWide(viewport) && answerTall) assert.ok(stuck, `sources never stuck while scrolling, ${label}`);
    await page.evaluate(() => window.scrollTo(0, 0));

    // Current law first in "What applies"; the old codes carry two separate labels.
    const firstLaw = page.locator("ul li", { has: page.getByText("§") }).first();
    if (await firstLaw.count() && (sd.laws_applicable ?? []).some((l) => /^(BNS|BNSS|BSA)/.test(l.act ?? ""))) {
      assert.match(await firstLaw.innerText(), /BNS|BSA/, `first law is not current law, ${label}`);
    }
    const oldLabel = page.getByText("Old law equivalent", { exact: true }).first();
    if (await oldLabel.count()) {
      const replaced = oldLabel.locator("xpath=following-sibling::span[1]");
      const [a, b] = [await oldLabel.boundingBox(), await replaced.boundingBox()];
      assert.ok(b.x >= a.x + a.width || b.y >= a.y + a.height, `labels overlap, ${label}`);
      assert.ok(!(await text()).includes("equivalentReplaced"), `labels run together, ${label}`);
    }

    // No match strength and no deadlines, but steps, rights and do and don't stay.
    const briefing = await text();
    assert.ok(!briefing.includes("Match strength"), `match strength shown, ${label}`);
    for (const d of sd.critical_deadlines ?? []) {
      assert.ok(!(d.what && briefing.includes(d.what)), `deadline shown, ${label}`);
    }
    for (const shown of [sd.immediate_steps?.[0]?.action, sd.your_rights?.[0]?.right, sd.dos_and_donts?.dos?.[0]]) {
      if (shown) assert.ok(briefing.includes(shown), `missing "${shown}", ${label}`);
    }

    // The first 4 cited sources (3 on narrow screens), one line of text each.
    const inline = inlineCount(viewport);
    const cited = new Set([...(sd.laws_applicable ?? []), ...(sd.punishments ?? [])].map((c) => keyOf(c.act, c.section)));
    const found = [...new Set(answer.legal_sections.map((s) => keyOf(s.act, s.section)))];
    const sources = found.filter((s) => cited.has(s));
    const rows = panel.locator("article");
    const visible = await rows.count();
    assert.ok(visible <= inline, `${visible} source cards before "+ N more sources", limit ${inline}, ${label}`);
    assert.equal(visible, Math.min(inline, sources.length), `inline sources, ${label}`);
    for (let i = 0; i < await rows.count(); i++) {
      assert.equal(await lineCount(rows.nth(i).locator("p").last()), 1, `more than one line, ${label}`);
    }
    if (shots) {
      await answerColumn.scrollIntoViewIfNeeded();
      await page.screenshot({ path: `${shots}/${name}-${answer.query_id}-answer.png` });
    }

    // "+ N more sources" opens the rest, at most two lines each; "Also found" stays closed.
    if (sources.length > inline) {
      const more = sources.length - inline;
      const button = panel.getByRole("button", { name: /^\+ \d+ more sources?$/ });
      assert.equal(await button.innerText(), `+ ${more} more source${more === 1 ? "" : "s"}`, `more button, ${label}`);
      await button.click();
    }
    assert.equal(await rows.count(), sources.length, `only cited sections, ${label}`);
    const others = found.length - sources.length;
    if (others) {
      const also = panel.getByRole("button", { name: `Also found (${others})` });
      assert.equal(await also.getAttribute("aria-expanded"), "false", `also found open, ${label}`);
      await also.click();
    }
    assert.equal(await rows.count(), found.length, `also found, ${label}`);
    for (let i = inline; i < found.length; i++) {
      assert.ok(await lineCount(rows.nth(i).locator("p").last()) <= 2, `more than two lines, ${label}`);
    }

    // Current law first, among the sources and among the rest.
    const isOld = (head) => /^(IPC|CrPC)/.test(head.trim());
    const heads = await rows.locator("header").allInnerTexts();
    const shown = heads.map((h) => h.split("\n").slice(0, 2).join(" ").replace(/\s*§\s*/, " "));
    assert.equal(new Set(shown).size, shown.length, `a section shown twice: ${shown}, ${label}`);
    for (const group of [heads.slice(0, sources.length), heads.slice(sources.length)]) {
      const firstOld = group.findIndex(isOld);
      assert.ok(firstOld === -1 || group.slice(firstOld).every(isOld), `old law before new law: ${group}, ${label}`);
    }

    // "Show full text" opens each section's whole text and details.
    const first = rows.first();
    const before = (await first.innerText()).length;
    const showFull = panel.getByRole("button", { name: "Show full text" });
    while (await showFull.count()) await showFull.first().click();
    assert.ok((await first.innerText()).length > before, `full text not shown, ${label}`);

    // Current-law sections say 1 July 2024, never the stored document date.
    const dates = await text();
    if (answer.legal_sections.some((s) => /^(BNS|BNSS|BSA)$/.test(s.act))) {
      assert.ok(dates.includes("In force from 1 July 2024"), `no commencement date, ${label}`);
    }
    for (const s of answer.legal_sections.filter((s) => /^(BNS|BNSS|BSA)$/.test(s.act) && s.valid_from)) {
      assert.ok(!dates.includes(`In force from ${s.valid_from}`), `stored date shown, ${label}`);
    }

    // Short cognizable, bail and court values only; no schedule text.
    for (const attrs of answer.legal_sections.flatMap((s) => s.offence_attributes ?? [])) {
      for (const raw of [attrs.cognizable_raw, attrs.bailable_raw].filter((r) => r.length > 30)) {
        assert.ok(!dates.includes(raw.slice(0, 30)), `schedule text shown: ${raw.slice(0, 40)}, ${label}`);
      }
    }
    const pills = await page.locator("span", { hasText: /^(Cognizable|Bail): / }).allInnerTexts();
    for (const p of pills) assert.match(p, /^(Cognizable|Bail): (Yes|No|Conditional, see section)$/, label);

    // Open cards show no relevance figure and no version number, and each
    // still has "View full details".
    const cards = await panel.innerText();
    assert.doesNotMatch(cards, /Relevance|Version \d/, `relevance or version shown, ${label}`);
    assert.equal(
      await panel.getByRole("button", { name: /View full details/ }).count(),
      await panel.getByRole("button", { name: "Show less" }).count(),
      `a card lost View full details, ${label}`,
    );

    // FE-07: the question box has a real label element, hidden from sight.
    assert.equal(await page.getByLabel("Your question", { exact: true }).evaluate((e) => e.tagName), "TEXTAREA", label);
    const hiddenLabel = await page.locator("label[for=question]").boundingBox();
    assert.ok(hiddenLabel && hiddenLabel.width <= 1 && hiddenLabel.height <= 1, `label drawn on screen, ${label}`);

    // With every source and its full text open, the column still ends above
    // the question box, and nothing covers the box.
    await scrollChecks(page, column, `everything open, ${label}`, { form });
    await noSidewaysScroll(page, `everything open, ${label}`);
    const order = heads.map((h) => h.split("\n").slice(0, 2).join(" ").replace(/\s*§\s*/, " ")).join(", ");
    const placed = isWide(viewport) ? `beside the answer${stuck ? ", sticky" : ""}` : "after the answer";
    console.log(`${label}: ${sources.length} sources (${Math.min(inline, sources.length)} shown, ${placed}),`
      + ` also found ${others}, order ${order}; ${pills.length} pills: ${[...new Set(pills)].join(" | ")}`);
    if (shots) await page.screenshot({ path: `${shots}/${name}-${answer.query_id}-full.png`, fullPage: true });
    await page.close();
  }
}

// FE-03: a slow answer says so at 5 s and 20 s, and the page asks /health
// as soon as it opens, once, so the server starts waking before the question.
// Real waits, the four widths side by side: about 25 s in all.
const WAIT = ["Searching the corpus…", "Still working…", "The server is waking up, this can take up to a minute."];
const sleep = (ms) => new Promise((done) => setTimeout(done, ms));

async function slowAnswer(name, viewport) {
  const label = `${name}, slow answer`;
  const page = await browser.newPage({ viewport });
  let pings = 0;
  await page.route("**/health", (route) => {
    if (route.request().method() === "OPTIONS") return route.fulfill({ status: 204, headers: CORS });
    pings += 1;
    return route.fulfill({ json: { status: "ok" }, headers: CORS });
  });
  let release;
  await page.route("**/api/v1/legal/query", async (route) => {
    if (route.request().method() === "OPTIONS") return route.fulfill({ status: 204, headers: CORS });
    await new Promise((done) => (release = done));
    return route.fulfill({ json: ANSWER, headers: CORS });
  });
  await page.goto(url, { waitUntil: "load" });
  for (let i = 0; i < 50 && pings === 0; i++) await sleep(100);
  assert.equal(pings, 1, `/health asked when the Ask page opens, ${label}`);

  const statusLines = () => page.evaluate(() =>
    [...document.querySelectorAll("[role=status]")].map((e) => e.textContent.trim()).filter(Boolean));
  const ask = async () => {
    await page.fill("textarea", QUESTION);
    await page.locator("form").getByRole("button", { name: "Ask", exact: true }).click();
    return Date.now();
  };
  // The status line at `ms` after the question was sent.
  const at = async (sent, ms) => {
    await sleep(Math.max(0, sent + ms - Date.now()));
    return statusLines();
  };
  const answered = async (round) => {
    release();
    let now = [];
    for (let i = 0; i < 100 && (now = await statusLines()).length; i++) await sleep(100);
    assert.deepEqual(now, [], `status line after the answer, round ${round}, ${label}`);
    assert.ok(await page.getByText("This is the answer.").last().isVisible(), `answer shown, round ${round}, ${label}`);
  };

  const sent = await ask();
  assert.deepEqual(await at(sent, 1_000), [WAIT[0]], `at 1 s, ${label}`);
  assert.deepEqual(await at(sent, 4_500), [WAIT[0]], `at 4.5 s, ${label}`);
  assert.deepEqual(await at(sent, 6_000), [WAIT[1]], `at 6 s, ${label}`);
  assert.deepEqual(await at(sent, 19_000), [WAIT[1]], `at 19 s, ${label}`);
  assert.deepEqual(await at(sent, 21_000), [WAIT[2]], `at 21 s, ${label}`);
  assert.ok(await page.getByText(WAIT[2]).isVisible(), `waking message on screen, ${label}`);
  await noSidewaysScroll(page, `waking message, ${label}`);
  if (shots) await page.screenshot({ path: `${shots}/${name}-waking.png` });
  await answered(1);
  // The next question starts from the first message again.
  const again = await ask();
  assert.deepEqual(await at(again, 1_000), [WAIT[0]], `second question at 1 s, ${label}`);
  await answered(2);
  // The empty status line takes no room.
  const room = await page.evaluate(() => {
    const p = [...document.querySelectorAll("p[role=status]")].find((e) => !e.textContent.trim());
    return p ? p.getBoundingClientRect().height + parseFloat(getComputedStyle(p).marginTop) : 0;
  });
  assert.equal(room, 0, `empty status line takes ${room}px, ${label}`);
  // Leaving the Ask page and coming back does not ask again.
  const menu = page.getByRole("button", { name: "Open navigation menu" });
  if (await menu.isVisible()) await menu.click();
  await page.getByRole("link", { name: "Your rights", exact: true }).first().click();
  if (await menu.isVisible()) await menu.click();
  await page.getByRole("link", { name: "Ask", exact: true }).first().click();
  await sleep(500);
  assert.equal(pings, 1, `/health asked again on returning, ${label}`);
  await page.close();
  return `${label}: "${WAIT[0]}" > at 5 s "${WAIT[1]}" > at 20 s "${WAIT[2]}"; reset for the next question; /health asked once`;
}
for (const line of await Promise.all(Object.entries(VIEWPORTS).map(([n, v]) => slowAnswer(n, v)))) console.log(line);

await browser.close();
console.log("Ask page: all checks passed");
