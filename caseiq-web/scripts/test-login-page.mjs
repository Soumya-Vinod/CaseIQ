// FE-05: a failed login or sign-up says what went wrong. For login only a 401
// means the details were wrong, and a 429 shows the server's message, which says
// how long to wait; for sign-up a 409 or 422 shows the server's own message. A request that never reaches the server, or a 5xx, says so,
// and the form is ready to try again either way. The message is announced
// (role="alert"). Checked at 360/768/1024/1366 against a fake API. Needs no
// backend.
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
const TAKEN = "Email already registered.";
const INVALID = "Password must be at least 8 characters.";
const BLOCKED = "Too many failed login attempts. Please try again in 7 minutes.";
const envelope = (code, message) => ({ error: { code, message } });
const SERVER_DOWN = [
  [[500, envelope("internal_error", "Something went wrong.")], UNREACHABLE],
  [[502, "Bad Gateway"], UNREACHABLE],
  [[503, envelope("unavailable", "Service unavailable")], UNREACHABLE],
  ["network", UNREACHABLE],
];

// For each form: its tab and button, and [what happens to the request, the message expected]
const FORMS = {
  login: {
    tab: "Log in",
    button: "Log in",
    cases: [
      [[401, envelope("unauthorized", "Invalid credentials or inactive account.")], WRONG],
      ...SERVER_DOWN,
      [[422, envelope("validation_error", INVALID)], "Check the email address and password, then try again."],
      [[429, envelope("too_many_logins", BLOCKED)], BLOCKED],
      [[429, "Too Many Requests"], "Could not log in. Please try again in a moment."],
    ],
  },
  register: {
    tab: "Create account",
    button: "Create account",
    cases: [
      [[409, envelope("email_taken", TAKEN)], TAKEN],
      [[422, envelope("validation_error", INVALID)], INVALID],
      ...SERVER_DOWN,
      [[429, "Too Many Requests"], "Could not create an account with those details."],
    ],
  },
};

const browser = await chromium.launch();
for (const [name, viewport] of Object.entries(VIEWPORTS)) {
  const page = await browser.newPage({ viewport });
  let reply;
  await page.route(/\/api\/v1\/auth\/(login|register)$/, (route) => {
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
  await page.getByRole("link", { name: /Guest/ }).first().click();
  await page.getByText("Log in or create an account").waitFor();

  for (const [form, { tab, button, cases }] of Object.entries(FORMS)) {
    const tabs = page.locator("form").locator("xpath=preceding-sibling::*[1]");
    await tabs.getByRole("button", { name: tab, exact: true }).click();
    if (form === "register") await page.getByText("Full name").locator("..").locator("input").fill("A Person");
    await page.locator('input[type="email"]').fill("person@example.com");
    await page.locator('input[type="password"]').fill("a-password-1");

    const submit = page.locator('button[type="submit"]');
    for (const [what, expected] of cases) {
      const label = `${name}, ${form}, ${what === "network" ? "no connection" : what[0]}`;
      reply = what;
      await submit.click();
      const alert = page.getByRole("alert").filter({ hasText: expected });
      await alert.waitFor();
      assert.equal(await alert.innerText(), expected, `message, ${label}`);
      for (const other of [WRONG, UNREACHABLE].filter((m) => m !== expected)) {
        assert.equal(await page.getByText(other, { exact: true }).count(), 0, `"${other}" shown, ${label}`);
      }
      assert.equal(await submit.innerText(), button, `form ready to try again, ${label}`);
      assert.ok(await submit.isEnabled(), `${button} button enabled, ${label}`);
      await noSidewaysScroll(page, label);
    }
  }
  console.log(
    `${name}: login 401 > "${WRONG}"; login 429, register 409 and 422 > the server's message; ` +
      `500, 502, 503 and no connection > "${UNREACHABLE}" on both; the form recovers each time`,
  );
  await page.close();
}

// A page opened while the server is down or restarting keeps the login, says
// so, and recovers. Only a 401 ends the login.
{
  const page = await browser.newPage({ viewport: VIEWPORTS["360"] });
  const user = { id: "u", email: "person@example.com", full_name: "A Person", preferred_language: "en", state: null, district: null, created_at: "2026-09-01T00:00:00Z" };
  let reply;
  await page.route("**/api/v1/**", (route) => {
    if (route.request().method() === "OPTIONS") return route.fulfill({ status: 204, headers: CORS });
    if (!route.request().url().endsWith("/auth/me")) return route.fulfill({ json: [], headers: CORS });
    if (reply === "network") return route.abort("connectionrefused");
    return route.fulfill({ status: reply, json: reply === 200 ? user : envelope("error", "No"), headers: CORS });
  });
  const token = () => page.evaluate(() => sessionStorage.getItem("caseiq_access_token"));
  const errors = [];
  page.on("pageerror", (e) => errors.push(String(e)));
  await page.goto(`${url}/account`, { waitUntil: "load" });
  await page.evaluate(() => sessionStorage.setItem("caseiq_access_token", "fixture"));
  for (const down of ["network", 503, 500]) {
    reply = down;
    await page.reload({ waitUntil: "load" });
    await page.getByRole("alert").filter({ hasText: "Couldn't check your login" }).waitFor();
    assert.equal(await page.locator('input[type="password"]').count(), 0, `login form shown, ${down}`);
    assert.equal(await token(), "fixture", `login kept, ${down}`);
    await noSidewaysScroll(page, `login unchecked, ${down}`);
    reply = 200;
    await page.getByRole("button", { name: "Try again" }).click();
    await page.getByText("person@example.com").waitFor();
    assert.equal(await page.getByText("Couldn't check your login").count(), 0, `note gone, ${down}`);
  }
  reply = 401;
  await page.reload({ waitUntil: "load" });
  await page.getByText("Log in or create an account").waitFor();
  assert.equal(await token(), null, "login over after a 401");
  assert.deepEqual(errors, [], "errors on the page");
  await page.close();
  console.log("Server down or restarting: the login is kept and checked again; a 401 ends it");
}
await browser.close();
console.log("Login and sign-up: all checks passed");
