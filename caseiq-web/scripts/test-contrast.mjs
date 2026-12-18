// FE-06: every piece of text drawn in --text-dim meets WCAG AA (4.5:1)
// against what is actually behind it, on every tab, an answered question,
// an open situation guide and the account form, at 360/768/1024/1366.
// The background is worked out from the element's ancestors, so a tinted
// card counts as tinted. Disabled controls are left out, as WCAG allows.
// Needs no backend: the answer is a saved one, and other calls just fail.
//
//   npm run dev                         (in another window)
//   node scripts/test-contrast.mjs [url]
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { chromium } from "playwright";
import { VIEWPORTS } from "./layout-checks.mjs";

const url = process.argv[2] ?? "http://localhost:5173";
const CORS = { "access-control-allow-origin": "*", "access-control-allow-headers": "*" };
const AA = 4.5;
const css = readFileSync(new URL("../src/index.css", import.meta.url), "utf8");
const DIM = css.match(/--text-dim:\s*(#[0-9a-f]{6})/i)[1];
const answer = JSON.parse(readFileSync(new URL("./fixtures/saved-answers.json", import.meta.url), "utf8")).answers["My husband beats me"];

/** In the page: every visible element with its own dim text, and its contrast. */
function measure(dimHex) {
  const parse = (c) => {
    const m = c.match(/rgba?\(([^)]+)\)/);
    if (!m) return null;
    const [r, g, b, a = 1] = m[1].split(/[ ,/]+/).filter(Boolean).map(Number);
    return { r, g, b, a };
  };
  const over = (top, under) => ({
    r: top.r * top.a + under.r * (1 - top.a),
    g: top.g * top.a + under.g * (1 - top.a),
    b: top.b * top.a + under.b * (1 - top.a),
    a: 1,
  });
  const lum = ({ r, g, b }) => {
    const f = (v) => ((v /= 255) <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4);
    return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b);
  };
  const ratio = (x, y) => {
    const [hi, lo] = [lum(x), lum(y)].sort((p, q) => q - p);
    return (hi + 0.05) / (lo + 0.05);
  };
  const dim = { r: parseInt(dimHex.slice(1, 3), 16), g: parseInt(dimHex.slice(3, 5), 16), b: parseInt(dimHex.slice(5, 7), 16) };
  const background = (el) => {
    const layers = [];
    for (let e = el; e; e = e.parentElement) {
      const s = getComputedStyle(e);
      if (s.backgroundImage !== "none") layers.push({ image: true });
      const c = parse(s.backgroundColor);
      if (c && c.a > 0) layers.push(c);
      if (c && c.a === 1) break;
    }
    let bg = { r: 255, g: 255, b: 255, a: 1 };
    let image = false;
    for (const layer of layers.reverse()) {
      if (layer.image) image = true;
      else bg = over(layer, bg);
    }
    return { bg, image };
  };
  const out = [];
  for (const el of document.querySelectorAll("body *")) {
    const own = [...el.childNodes].some((n) => n.nodeType === 3 && n.textContent.trim());
    if (!own) continue;
    const s = getComputedStyle(el);
    const fg = parse(s.color);
    if (!fg || Math.abs(fg.r - dim.r) + Math.abs(fg.g - dim.g) + Math.abs(fg.b - dim.b) > 3) continue;
    const box = el.getBoundingClientRect();
    if (!box.width || !box.height || s.visibility === "hidden" || el.closest("[aria-hidden='true']")) continue;
    if (el.closest(":disabled, [aria-disabled='true']")) continue;
    let opacity = 1;
    for (let e = el; e; e = e.parentElement) opacity *= Number(getComputedStyle(e).opacity);
    const { bg, image } = background(el);
    const shown = over({ ...fg, a: fg.a * opacity }, bg);
    out.push({ text: el.textContent.trim().slice(0, 40), cls: el.className, ratio: ratio(shown, bg), image });
  }
  return out;
}

const browser = await chromium.launch();
const failures = [];
let measured = 0;
let lowest = Infinity;

async function audit(page, label) {
  await page.waitForTimeout(250);
  const found = await page.evaluate(measure, DIM);
  measured += found.length;
  for (const f of found) {
    lowest = Math.min(lowest, f.ratio);
    if (f.ratio < AA) failures.push(`${label}: "${f.text}" (${f.cls}) ${f.ratio.toFixed(2)}:1`);
    if (f.image) failures.push(`${label}: "${f.text}" sits on a background image, check by eye`);
  }
  return found.length;
}

async function openTab(page, name) {
  const menu = page.getByRole("button", { name: "Open navigation menu" });
  if (await menu.isVisible()) await menu.click();
  await page.getByRole("button", { name, exact: true }).first().click();
}

const TABS = ["Ask", "Look up a section", "Browse by act", "Arrest & bail", "Your rights", "Situation guides", "File a complaint", "News", "Nearby stations"];

for (const [name, viewport] of Object.entries(VIEWPORTS)) {
  const context = await browser.newContext({ viewport });
  const page = await context.newPage();
  await page.route("**/api/v1/legal/query", (route) =>
    route.request().method() === "OPTIONS"
      ? route.fulfill({ status: 204, headers: CORS })
      : route.fulfill({ status: 200, json: answer, headers: CORS }),
  );
  await page.goto(url, { waitUntil: "load" });
  const counts = [];
  for (const tab of TABS) {
    await openTab(page, tab);
    counts.push(`${tab} ${await audit(page, `${name}, ${tab}`)}`);
  }
  // An answer, with its sources and "Also found" open.
  await openTab(page, "Ask");
  await page.fill("textarea", answer.original_query);
  await page.getByRole("button", { name: "Ask", exact: true }).last().click();
  await page.locator(`section[aria-label="Sources"]`).first().waitFor();
  const also = page.getByRole("button", { name: /^Also found/ });
  if (await also.count()) await also.first().click();
  counts.push(`answer ${await audit(page, `${name}, answer`)}`);
  // An open situation guide.
  await openTab(page, "Situation guides");
  await page.locator("main button, main a").filter({ hasText: /\w/ }).nth(1).click();
  counts.push(`guide ${await audit(page, `${name}, guide`)}`);
  // The account form.
  const guest = page.getByRole("button", { name: /Guest|Account/ }).first();
  const menu = page.getByRole("button", { name: "Open navigation menu" });
  if (await menu.isVisible()) await menu.click();
  await guest.click();
  counts.push(`account ${await audit(page, `${name}, account`)}`);
  console.log(`${name}: dim text measured on ${counts.join(", ")}`);
  await context.close();
}
await browser.close();

console.log(`--text-dim ${DIM}: ${measured} pieces of text measured, lowest ${lowest.toFixed(2)}:1`);
assert.ok(measured > 0, "no dim text found: the check measured nothing");
assert.deepEqual(failures, [], `dim text below ${AA}:1`);
console.log("Contrast: all checks passed");
