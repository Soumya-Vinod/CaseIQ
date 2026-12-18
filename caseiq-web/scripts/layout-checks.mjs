// Layout checks shared by test-query-page.mjs and test-complaint-page.mjs:
// the answer (or letter) first in reading order, sources beside it from
// 1024 px and after it below that, a sticky sources column that never
// reaches the pinned question box, and no sideways scrolling.
import assert from "node:assert/strict";

export const VIEWPORTS = {
  "360": { width: 360, height: 740 },
  "768": { width: 768, height: 1024 },
  "1024": { width: 1024, height: 768 },
  "1366": { width: 1366, height: 800 },
};

/** Two columns from 1024 px, as in utils/useWideLayout.ts. */
export const isWide = (viewport) => viewport.width >= 1024;

/** Sources shown before "+ N more sources". */
export const inlineCount = (viewport) => (isWide(viewport) ? 4 : 3);

export async function noSidewaysScroll(page, label) {
  const wide = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth);
  assert.ok(!wide, `sideways scrolling, ${label}`);
}

/** `first` (the answer's first heading) comes before every source card in the document. */
export async function answerFirst(first, panel, label) {
  const card = panel.locator("article").first();
  if (!(await card.count())) return;
  const before = await first.evaluate(
    (h, c) => Boolean(h.compareDocumentPosition(c) & Node.DOCUMENT_POSITION_FOLLOWING),
    await card.elementHandle(),
  );
  assert.ok(before, `a source card comes before the answer's first heading, ${label}`);
}

/** Sources beside the answer when wide, after the whole answer otherwise. */
export async function sourcesPlaced(answer, column, viewport, label) {
  const [a, s] = [await answer.boundingBox(), await column.boundingBox()];
  if (isWide(viewport)) {
    assert.ok(s.x >= a.x + a.width - 1, `sources not beside the answer: ${JSON.stringify({ a, s })}, ${label}`);
    assert.ok(s.y < a.y + a.height, `sources below the answer, ${label}`);
  } else {
    assert.ok(s.y >= a.y + a.height - 1, `sources before the end of the answer, ${label}`);
    assert.ok(Math.abs(s.x - a.x) < 2, `sources not in the answer's column, ${label}`);
  }
}

/**
 * Scrolls through the page. At every stop: the question box (when there is
 * one) is fully on screen and nothing covers it; the sources column, once it
 * sticks, ends above the question box (or the screen's bottom) and stays on
 * screen. Returns whether the column ever stuck.
 */
export async function scrollChecks(page, column, label, { form = null, stops = 8 } = {}) {
  const sticky = await column.evaluate((el) => getComputedStyle(el).position === "sticky");
  const stickyTop = sticky ? await column.evaluate((el) => parseFloat(getComputedStyle(el).top)) : 0;
  const max = await page.evaluate(() => document.documentElement.scrollHeight - window.innerHeight);
  const height = page.viewportSize().height;
  let stuck = false;
  for (let i = 0; i <= stops; i++) {
    await page.evaluate((y) => window.scrollTo(0, y), Math.round((max * i) / stops));
    await page.waitForTimeout(50);
    const where = `${label}, scrolled ${Math.round((100 * i) / stops)}%`;
    let limit = height;
    if (form) {
      const box = await form.boundingBox();
      assert.ok(box && box.y >= 0 && box.y + box.height <= height + 0.5, `question box off screen, ${where}`);
      limit = box.y;
      const covered = await form.evaluate((f) => {
        const t = f.querySelector("textarea").getBoundingClientRect();
        const points = [[0.5, 0.5], [0.05, 0.1], [0.95, 0.1], [0.05, 0.9], [0.95, 0.9]];
        return points.filter(([x, y]) => !f.contains(document.elementFromPoint(t.x + t.width * x, t.y + t.height * y)));
      });
      assert.equal(covered.length, 0, `question box covered at ${JSON.stringify(covered)}, ${where}`);
    }
    if (sticky) {
      const s = await column.boundingBox();
      if (Math.abs(s.y - stickyTop) < 1) {
        stuck = true;
        assert.ok(s.y + s.height <= limit + 0.5, `sticky sources reach ${Math.round(s.y + s.height)}px, past ${Math.round(limit)}px, ${where}`);
      }
    }
  }
  return stuck;
}
