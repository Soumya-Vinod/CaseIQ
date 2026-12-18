// FE-05: a failed login says what went wrong. Only a 401 means the details
// were wrong; a request that never reaches the server, or a 5xx, says so,
// and the form is ready to try again either way. Checked at 360/768/1024/1366
// against a fake API. Needs no backend.
//
//   npm run dev                         (in another window)
//   node scripts/test-login-page.mjs [url]
import assert from "node:assert/strict";
import { chromium } from "playwright";
import { noSidewaysScroll, VIEWPORTS } from "./layout-checks.mjs";

const url = process.argv[2] ?? "http://localhost:5173";
const CORS = { "access-control-allow-origin": "*", "access-control-allow-headers": "*" };
const WRONG = "Incorrect email or password.";
const UNREACHABLE = "Can't reach the server, try again.";
const envelope = (code, message) => ({ error: { code, message } });

// [what happens to the request, the message expected]
const CASES = [
  [[401, envelope("unauthorized", "Invalid credentials or inactive account.")], WRONG],
  [[500, envelope("internal_error", "Something went wrong.")], UNREACHABLE],
  [[502, "Bad Gateway"], UNREACHABLE],
  [[503, envelope("unavailable", "Service unavailable")], UNREACHABLE],
  ["network", UNREACHABLE],
  [[422, envelope("validation_error", "Invalid request.")], "Check the email address and password, then try again."],
  [[429, envelope("rate_limited", "Too many requests")], "Could not log in. Please try again in a moment."],
];

const browser = await chromium.launch();
for (const [name, viewport] of Object.entries(VIEWPORTS)) {
  const page = await browser.newPage({ viewport });
  let reply;
  await page.route("**/api/v1/auth/login", (route) => {
    if (route.request().method() === "OPTIONS") return route.fulfill({ status: 204, headers: CORS });
    if (reply === "network") return route.abort("connectionrefused");
    const [status, body] = reply;
    return typeof body === "string"
      ? route.fulfill({ status, body, contentType: "text/html", headers: CORS })
      : route.fulfill({ status, json: body, headers: CORS });
  });
  await page.goto(url, { waitUntil: "load" });
  const menu = page.getByRole("button", { name: "Open navigation menu" });
  if (await menu.isVisible()) await menu.click();
  await page.getByRole("button", { name: /Guest/ }).first().click();
  await page.getByText("Log in or create an account").waitFor();
  await page.locator('input[type="email"]').fill("person@example.com");
  await page.locator('input[type="password"]').fill("a-password-1");

  const submit = page.locator('button[type="submit"]', { hasText: /Log in|Please wait/ });
  for (const [what, expected] of CASES) {
    const label = `${name}, ${what === "network" ? "no connection" : what[0]}`;
    reply = what;
    await submit.click();
    const box = page.getByText(expected, { exact: true });
    await box.waitFor();
    for (const other of [WRONG, UNREACHABLE].filter((m) => m !== expected)) {
      assert.equal(await page.getByText(other, { exact: true }).count(), 0, `"${other}" shown, ${label}`);
    }
    assert.equal(await submit.innerText(), "Log in", `form ready to try again, ${label}`);
    assert.ok(await submit.isEnabled(), `log in button enabled, ${label}`);
    await noSidewaysScroll(page, label);
  }
  console.log(`${name}: 401 > "${WRONG}"; 500, 502, 503 and no connection > "${UNREACHABLE}"; 422 and 429 their own messages`);
  await page.close();
}
await browser.close();
console.log("Login page: all checks passed");
