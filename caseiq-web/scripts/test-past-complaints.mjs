// FE-12: a logged-in user finds a past complaint and downloads it, also when
// the page has been open longer than its links last. While the server is down,
// starting or a version behind, the page says it couldn't load and recovers.
// Uses a fake API. Needs no backend.
//
//   npm run test:pages -- test-past-complaints.mjs
import assert from "node:assert/strict";
import { chromium } from "playwright";
import { noSidewaysScroll, VIEWPORTS } from "./layout-checks.mjs";

const url = process.argv[2] ?? "http://127.0.0.1:4175";
const CORS = { "access-control-allow-origin": "*", "access-control-allow-headers": "*" };
const COULD_NOT = "Couldn't load your complaints. Please try again in a few minutes.";
const USER = { id: "u", email: "person@example.com", full_name: "A Person", preferred_language: "en", state: null, district: null, created_at: "2026-09-01T00:00:00Z" };

const complaint = (id, type, subject, over = {}) => ({
  id, complaint_type: type, complainant_name: "A Person", status: "generated",
  generated_draft: subject ? `To,\nThe Station House Officer,\n\nSubject: ${subject}\n\nRespected Sir/Madam,` : "My own words",
  pdf_available: true, download_url: `/api/v1/complaints/${id}/download?token=first`,
  disclaimer: "Draft only.", legal_sections: [], grounded: false, ...over,
});
const LIST = [
  complaint("c3", "cyber_complaint", "Complaint regarding cheating at Pune"),
  complaint("c2", "fir", null),
  complaint("c1", "written_complaint", "Complaint regarding theft at Mumbai", { pdf_available: false, download_url: null }),
];
const linksAs = (token) => LIST.map((c) => ({ ...c, download_url: c.download_url?.replace("first", token) ?? null }));

const browser = await chromium.launch();

/** `api` holds the replies: a number is that status, "network" no reply, anything else a 200 with that body. */
async function open(path, api, { login = true, viewport = VIEWPORTS["360"] } = {}) {
  const page = await browser.newPage({ viewport });
  page.calls = [];
  page.errors = [];
  page.on("pageerror", (e) => page.errors.push(String(e)));
  await page.route((u) => u.origin !== new URL(url).origin, (route) => {
    const req = route.request();
    const { pathname, searchParams } = new URL(req.url());
    if (!pathname.startsWith("/api/")) return route.abort();
    if (req.method() === "OPTIONS") return route.fulfill({ status: 204, headers: CORS });
    const download = pathname.match(/\/complaints\/(.+)\/download$/);
    if (download) {
      page.calls.push(`pdf ${download[1]} ${searchParams.get("token")}`);
      return searchParams.get("token") === api.goodToken
        ? route.fulfill({ body: "%PDF-1.4\n", contentType: "application/pdf", headers: CORS })
        : route.fulfill({ status: api.badLink ?? 404, json: { error: {} }, headers: CORS });
    }
    let reply = [];
    if (pathname.endsWith("/auth/me")) reply = api.me ?? USER;
    if (pathname.endsWith("/complaints/history")) {
      page.calls.push("history");
      assert.match(req.headers().authorization ?? "", /^Bearer /, "the list is asked for with the login");
      reply = api.history;
    }
    if (reply === "network") return route.abort("connectionrefused");
    if (typeof reply === "number") return route.fulfill({ status: reply, json: { error: { message: "No" } }, headers: CORS });
    if (typeof reply === "string") return route.fulfill({ body: reply, contentType: "text/html", headers: CORS });
    return route.fulfill({ json: reply, headers: CORS });
  });
  if (login) await page.addInitScript(() => {
    if (sessionStorage.getItem("seeded")) return;
    sessionStorage.setItem("seeded", "1");
    sessionStorage.setItem("caseiq_access_token", "fixture");
  });
  await page.goto(url + path, { waitUntil: "load" });
  return page;
}
async function done(page, label) {
  assert.deepEqual(page.errors, [], `errors on the page, ${label}`);
  await noSidewaysScroll(page, label);
  await page.close();
}
const cards = (page) => page.getByRole("main").locator("li");

// The list, at every width, opened directly.
await Promise.all(Object.entries(VIEWPORTS).map(async ([name, viewport]) => {
  const page = await open("/my-complaints", { history: LIST, goodToken: "first" }, { viewport });
  await cards(page).first().waitFor();
  assert.deepEqual(await cards(page).evaluateAll((all) => all.map((li) => li.innerText.split(/\n+/))), [
    ["Cyber Complaint", "Complaint regarding cheating at Pune", "Download PDF"],
    ["First Information Report (FIR)", "Download PDF"],
    ["Written Complaint", "Complaint regarding theft at Mumbai", "No PDF was made for this complaint."],
  ], `list, ${name}`);
  assert.equal(await page.getByText("most recent complaints are shown").count(), 0, `limit note, ${name}`);
  const [file] = await Promise.all([
    page.waitForEvent("download"),
    page.getByRole("button", { name: "Download PDF: Complaint regarding cheating at Pune" }).click(),
  ]);
  assert.equal(file.suggestedFilename(), "CaseIQ_Complaint_c3.pdf");
  assert.deepEqual(page.calls.filter((c) => c !== "history"), ["pdf c3 first"], `calls, ${name}`);
  await done(page, name);
}));
console.log(`${Object.keys(VIEWPORTS).join("/")}: three complaints listed in order, and one downloaded`);

// Open for over an hour: the old link is refused, a new one is fetched and used.
{
  const api = { history: LIST, goodToken: "first" };
  const page = await open("/my-complaints", api);
  await cards(page).first().waitFor();
  Object.assign(api, { history: linksAs("second"), goodToken: "second" });
  page.calls.length = 0;
  const button = page.getByRole("button", { name: /^Download PDF: Complaint regarding cheating/ });
  await Promise.all([page.waitForEvent("download"), button.click()]);
  assert.deepEqual(page.calls, ["pdf c3 first", "history", "pdf c3 second"], "a new link after the old one expired");

  // And when it cannot be downloaded at all, it says so once and can be tried again.
  Object.assign(api, { goodToken: "none", badLink: 503 });
  await button.click();
  await page.getByRole("alert").filter({ hasText: "The PDF could not be downloaded." }).waitFor();
  assert.equal(await cards(page).count(), 3, "list kept after a failed download");
  Object.assign(api, { goodToken: "second" });
  await Promise.all([page.waitForEvent("download"), button.click()]);
  assert.equal(await page.getByRole("alert").count(), 0, "message gone after a download");
  await done(page, "expired link");
  console.log("Expired link: a new one is fetched and used; a failed download says so");
}

// The server down, starting, or answering something else; then Try again.
for (const down of ["network", 404, 500, 502, 503, "<html>Starting…</html>", { unexpected: true }]) {
  const label = `history answers ${JSON.stringify(down)}`;
  const api = { history: down, goodToken: "first" };
  const page = await open("/my-complaints", api);
  const alert = page.getByRole("alert");
  await alert.waitFor();
  assert.equal(await alert.locator("p").innerText(), COULD_NOT, label);
  assert.ok(await page.getByRole("heading", { name: "Your past complaints" }).isVisible(), `page kept, ${label}`);
  api.history = LIST;
  await page.getByRole("button", { name: "Try again" }).click();
  await cards(page).first().waitFor();
  assert.equal(await cards(page).count(), 3, `after trying again, ${label}`);
  await done(page, label);
}
// The same when it is the login that cannot be checked.
for (const me of ["network", 503]) {
  const api = { me, history: LIST };
  const page = await open("/my-complaints", api);
  await page.getByText(COULD_NOT).waitFor();
  api.me = USER;
  await page.getByRole("button", { name: "Try again" }).click();
  await cards(page).first().waitFor();
  await done(page, `login check answers ${me}`);
}
console.log("Server down, starting or answering oddly: the page says it couldn't load, and Try again works");

// A version behind: the list comes without links.
{
  const api = { history: LIST.map((c) => ({ ...c, download_url: null })), goodToken: "first" };
  const page = await open("/my-complaints", api);
  await page.getByText("Couldn't load the download links. Please try again in a few minutes.").waitFor();
  assert.equal(await cards(page).count(), 3, "complaints still listed");
  assert.equal(await page.getByRole("button", { name: /^Download PDF/ }).count(), 0, "no button without a link");
  api.history = LIST;
  await page.getByRole("button", { name: "Try again" }).click();
  await page.getByRole("button", { name: /^Download PDF/ }).first().waitFor();
  assert.equal(await page.getByRole("alert").count(), 0, "message gone with the links there");
  await done(page, "no links");
  console.log("Server a version behind: complaints listed, links said to be missing, Try again brings them");
}

// Nothing to list, no login, a login that is over, and the most the server sends.
{
  const empty = await open("/my-complaints", { history: [] });
  await empty.getByText("No complaints yet.").waitFor();
  await done(empty, "no complaints");

  const guest = await open("/my-complaints", { history: LIST }, { login: false });
  await guest.getByText("to see your past complaints").waitFor();
  assert.deepEqual(guest.calls, [], "nothing asked for without a login");
  await guest.getByRole("main").getByRole("link", { name: "Log in" }).first().click();
  await guest.getByText("Log in or create an account").waitFor();
  await done(guest, "logged out");

  const over = await open("/my-complaints", { history: 401 });
  await over.getByText("to see your past complaints").waitFor();
  await done(over, "login over");

  const full = await open("/my-complaints", { history: Array.from({ length: 20 }, (_, i) => complaint(`n${i}`, "written_complaint", `Complaint ${i}`)) });
  await full.getByText("Only your 20 most recent complaints are shown.").waitFor();
  await done(full, "twenty complaints");

  // The ways in.
  const account = await open("/account", { history: LIST });
  await account.getByRole("link", { name: "See your past complaints" }).click();
  await cards(account).first().waitFor();
  await account.goBack();
  await account.getByText("person@example.com").waitFor();
  await done(account, "from Account");
  const filing = await open("/file-complaint", { history: LIST });
  await filing.getByRole("link", { name: "See your past complaints" }).click();
  await cards(filing).first().waitFor();
  await done(filing, "from File a complaint");
  console.log("No complaints, no login, an ended login, 20 complaints, and the links from Account and File a complaint");
}

await browser.close();
console.log("Past complaints: all checks passed");
