// Desktop, 1440x900: saved links, on the Links page and on a person's
// page. Addresses are invented (.example); FeedVault never opens them, and
// neither does the test: it checks the anchors, it does not follow them.
import {
  test, expect, openPage, idle, stressData, fakeBioImport, openBioImport, openAddLink, openFilters,
  openMenu, menuItem, openLinkMenu, linkAct, openLinksAdd, selectLinks, openMoreWays,
} from "./fixtures.js";
import { STRESS_LINKS } from "./stress.js";

const H = { "X-FeedVault": "1" };

// The anchor of a saved link opens a new tab with no opener and no referrer.
async function expectSafeAnchor(row, url) {
  const a = row.locator("a.link-row-title");
  await expect(a).toHaveAttribute("href", url);
  await expect(a).toHaveAttribute("target", "_blank");
  const rel = (await a.getAttribute("rel")).split(/\s+/);
  expect(rel).toEqual(expect.arrayContaining(["noopener", "noreferrer"]));
}

test("Links page: add, edit and delete a link", async ({ page }) => {
  const url = `https://e2e.example/links-page-${Date.now()}`;
  await openPage(page, { name: "Links", path: "/links" });
  // One "+ Add link" in the page's head: the app's quick-add dialog (#236).
  const add = await openLinksAdd(page);
  await add.getByLabel("Address").fill(`  ${url}  `);
  await add.getByLabel("Title").fill("E2E link");
  await expect(add.getByRole("checkbox", { name: "Download" })).not.toBeChecked();
  await add.getByRole("button", { name: "Save to Unsorted" }).click();
  await expect(add).toBeHidden();
  const row = page.locator(".link-row", { hasText: "E2E link" });
  await expect(row).toHaveCount(1);
  // The site once: in the address under the title, short (the whole one is its title).
  await expect(row.locator(".link-url")).toHaveText(url.replace("https://", ""));
  await expect(row.locator(".link-url")).toHaveAttribute("title", url);
  await expect(row.locator(".link-kind")).toHaveText("Other");
  await expectSafeAnchor(row, url);
  // A row: Copy and one ⋯ menu, nothing else.
  await expect(row.locator(".link-row-actions button")).toHaveCount(2);
  await expect(row.getByRole("button", { name: "Copy the address of E2E link" })).toBeVisible();

  await linkAct(page, row, "Edit");
  const edit = page.locator(".link-row.is-editing");
  await edit.getByLabel("Title").fill("E2E link, edited");
  await edit.getByRole("button", { name: "Save" }).click();
  const edited = page.locator(".link-row", { hasText: "E2E link, edited" });
  await expect(edited).toHaveCount(1);
  await expectSafeAnchor(edited, url);

  await linkAct(page, edited, "Delete");
  const dialog = page.getByRole("alertdialog");
  await expect(dialog).toContainText(url);
  await dialog.getByRole("button", { name: "Delete link" }).click();
  await expect(dialog).toBeHidden();
  await expect(page.locator(".link-row", { hasText: "E2E link" })).toHaveCount(0);
  await idle(page);
});

test("a person's Links: add, reorder, edit and delete", async ({ page }) => {
  const stamp = Date.now();
  const made = await page.request.post("/api/people", { headers: H, data: { name: `E2E links ${stamp}` } });
  const pid = (await made.json()).person.id;
  try {
    await page.goto(`/people/${pid}`);
    const section = page.locator(".person-links-section");
    await expect(section.locator(".empty")).toBeVisible();
    // Folded until wanted; it stays open from one add to the next.
    const form = await openAddLink(page);
    for (const [path, title] of [["one", "First"], ["two", "Second"]]) {
      await form.getByLabel("Address").fill(`https://e2e-${stamp}.example/${path}`);
      await form.getByLabel("Title").fill(title);
      await form.getByRole("button", { name: "Add link" }).click();
      await expect(section.locator(".link-row", { hasText: title })).toHaveCount(1);
    }
    await form.getByLabel("Address").fill(`https://www.patreon.com/e2e${stamp}`);
    await form.getByRole("button", { name: "Add link" }).click();
    // Socials first, then the others in the order added.
    const titles = section.locator(".link-row .link-row-title");
    // No title: its site, as written (FeedVault does not sync patreon.com, linklabels.py; #295: no capital).
    await expect(titles).toHaveText(["patreon.com", "First", "Second"]);
    await expect(section.locator(".link-group-title")).toHaveText(["Socials", "Other"]);
    // The first of its group: no way up; the last: none down.
    const menu = await openLinkMenu(page, section.locator(".link-row", { hasText: "First" }));
    await expect(menu.getByRole("menuitem", { name: "Move up" })).toBeDisabled();
    await expect(menu.getByRole("menuitem", { name: "Move down" })).toBeEnabled();
    await page.keyboard.press("Escape");

    await linkAct(page, section.locator(".link-row", { hasText: "Second" }), "Move up");
    await expect(titles).toHaveText(["patreon.com", "Second", "First"]);
    await page.reload();
    await expect(titles).toHaveText(["patreon.com", "Second", "First"]);

    await linkAct(page, section.locator(".link-row", { hasText: "First" }), "Edit");
    const edit = section.locator(".link-row.is-editing");
    await edit.getByLabel("Title").fill("First, edited");
    await edit.getByRole("button", { name: "Save" }).click();
    await expect(titles).toHaveText(["patreon.com", "Second", "First, edited"]);
    await expectSafeAnchor(section.locator(".link-row", { hasText: "First, edited" }), `https://e2e-${stamp}.example/one`);

    await linkAct(page, section.locator(".link-row", { hasText: "Second" }), "Delete");
    await page.getByRole("alertdialog").getByRole("button", { name: "Delete link" }).click();
    await expect(titles).toHaveText(["patreon.com", "First, edited"]);
    await idle(page);
  } finally {
    // The person's links stay, tied to no one, once the person is gone: both cleared.
    const { links } = await (await page.request.get(`/api/links?person=${pid}`, { headers: H })).json();
    for (const l of links) await page.request.delete(`/api/links/${l.id}`, { headers: H });
    await page.request.delete(`/api/people/${pid}`, { headers: H });
  }
});

// A link-in-bio import keeps the page's links (faked, fixtures.js: nothing
// is fetched, and the fake saves them as the backend would): the person's
// Links show them at once, with no reload, a label from the page as plain
// text; importing again finds nothing new and changes nothing.
test("a link-in-bio import shows the links it saved in the person's Links", async ({ page }) => {
  const stamp = Date.now();
  const made = await page.request.post("/api/people", { headers: H, data: { name: `E2E bio links ${stamp}` } });
  const pid = (await made.json()).person.id;
  const found = [
    { url: `https://linktr.ee/e2e${stamp}`, title: "" },
    { url: `https://www.patreon.com/e2e-bio-${stamp}`, title: "My Patreon" },
    { url: `https://e2e-bio-${stamp}.example/shop`, title: "<img src=x onerror=alert(1)>" },
  ];
  try {
    await fakeBioImport(page, { found });
    await page.goto(`/people/${pid}`);
    const section = page.locator(".person-links-section");
    await expect(section.locator(".empty")).toBeVisible();
    const box = await openBioImport(page);
    await box.getByRole("textbox", { name: "Link-in-bio page" }).fill(`linktr.ee/e2e${stamp}`);
    await box.getByRole("button", { name: "Import" }).click();
    await expect(box.locator(".bio-import-kept")).toHaveText("3 links saved to their Links");

    const titles = section.locator(".link-row .link-row-title");
    await expect(titles).toHaveText(["linktr.ee", "My Patreon", "<img src=x onerror=alert(1)>"]);
    await expect(section.locator(".link-group-title:visible")).toHaveText(["Socials", "Other"]);
    expect(await section.locator("img").count(), "a label is text, never markup").toBe(0);
    for (const [i, link] of found.entries()) await expectSafeAnchor(section.locator(".link-row").nth(i), link.url);

    // Again, the page unchanged: nothing new, and what the user made of a link stays.
    await linkAct(page, section.locator(".link-row", { hasText: "My Patreon" }), "Edit");
    const edit = section.locator(".link-row.is-editing");
    await edit.getByLabel("Title").fill("Patreon, mine");
    await edit.getByRole("button", { name: "Save" }).click();
    await expect(titles).toHaveText(["linktr.ee", "Patreon, mine", "<img src=x onerror=alert(1)>"]);
    await box.getByRole("button", { name: "Import" }).click();
    await expect(box.locator(".bio-import-kept")).toHaveText("No new link to save · 3 links already there");
    await expect(titles).toHaveText(["linktr.ee", "Patreon, mine", "<img src=x onerror=alert(1)>"]);
    await page.reload();
    await expect(titles).toHaveText(["linktr.ee", "Patreon, mine", "<img src=x onerror=alert(1)>"]);
    await idle(page);
  } finally {
    const { links } = await (await page.request.get(`/api/links?person=${pid}`, { headers: H })).json();
    for (const l of links) await page.request.delete(`/api/links/${l.id}`, { headers: H });
    await page.request.delete(`/api/people/${pid}`, { headers: H });
  }
});

// Settings → Link labels: a rule names every untitled link of its site,
// at once and with no change to the links; a title still wins, a site given
// twice waits, and removing the rule gives the site's own name back.
test("Link labels: a rule names the untitled links of its site", async ({ page }) => {
  const stamp = Date.now();
  const made = [];
  for (const data of [{ url: `https://www.patreon.com/e2e-label-${stamp}` },
    { url: `https://patreon.com/e2e-label-${stamp}-titled`, title: `Titled ${stamp}` }]) {
    made.push((await (await page.request.post("/api/links", { headers: H, data })).json()).link.id);
  }
  const rows = page.locator(".link-row");
  const titles = rows.locator(".link-row-title");
  try {
    await page.goto(`/links?q=e2e-label-${stamp}`);
    await expect(titles).toHaveText([`Titled ${stamp}`, "patreon.com"]);   // no rule, a site FeedVault does not sync

    await page.goto("/settings#link-labels");
    const card = page.locator("#link-labels");
    await card.getByRole("button", { name: "Add a label" }).click();
    await card.getByRole("textbox", { name: "Site", exact: true }).fill("https://www.patreon.com/someone");
    await expect(card.locator(".link-label-hint")).toHaveText("Saved as patreon.com · Give it a label");
    await expect(card.getByRole("button", { name: "Save" })).toBeDisabled();
    await card.getByRole("textbox", { name: "Label for patreon.com" }).fill(`  Patreon   ${stamp} `);
    await expect(card.locator(".link-label-hint")).toHaveText("Saved as patreon.com");
    // The same site again: said, and Save waits.
    await card.getByRole("button", { name: "Add a label" }).click();
    await card.getByRole("textbox", { name: "Site", exact: true }).nth(1).fill("patreon.com");
    await expect(card.locator(".link-label-hint.is-err").first()).toHaveText("patreon.com has another rule above or below");
    await expect(card.getByRole("button", { name: "Save" })).toBeDisabled();
    await card.getByRole("button", { name: "Remove patreon.com" }).click();
    await card.getByRole("button", { name: "Save" }).click();
    await expect(card.locator(".msg.ok")).toBeVisible();
    await expect(card.getByRole("textbox", { name: "Site", exact: true })).toHaveValue("patreon.com");
    await expect(card.getByRole("textbox", { name: "Label for patreon.com" })).toHaveValue(`Patreon ${stamp}`);

    await page.goto(`/links?q=e2e-label-${stamp}`);
    await expect(titles).toHaveText([`Titled ${stamp}`, `Patreon ${stamp}`]);
    const named = rows.filter({ hasText: `Patreon ${stamp}` });
    await expect(named.locator(".link-url")).toHaveText(`patreon.com/e2e-label-${stamp}`);
    await expect(named.locator(".link-url")).toHaveAttribute("title", `https://www.patreon.com/e2e-label-${stamp}`);
    await expect(named.getByRole("button", { name: `More for www.patreon.com/e2e-label-${stamp}` })).toBeVisible();
    // A search finds it by the label it shows.
    await page.goto(`/links?q=${encodeURIComponent(`patreon ${stamp}`)}`);
    await expect(titles).toHaveText([`Patreon ${stamp}`]);
    const stored = await (await page.request.get(`/api/links?q=e2e-label-${stamp}`, { headers: H })).json();
    expect(stored.links.map(l => l.title).sort()).toEqual(["", `Titled ${stamp}`]);   // never written into a link

    await page.goto("/settings#link-labels");
    await card.getByRole("button", { name: "Remove patreon.com" }).click();
    await card.getByRole("button", { name: "Save" }).click();
    await expect(card.getByRole("textbox", { name: "Site", exact: true })).toHaveCount(0);
    await page.goto(`/links?q=e2e-label-${stamp}`);
    await expect(titles).toHaveText([`Titled ${stamp}`, "patreon.com"]);
    await idle(page);
  } finally {
    await page.request.post("/api/config", { headers: H, data: { link_labels: {} } });
    for (const id of made) await page.request.delete(`/api/links/${id}`, { headers: H });
  }
});

// Editing the stress link with notes over several lines: the field opens
// with all of them in view (it grows with its text), not one line of them.
// Escape closes it unchanged.
test("editing a link shows its whole notes", async ({ page }) => {
  const stress = STRESS_LINKS.find(l => l.notes);
  await openPage(page, { name: "Links", path: "/links" });
  const row = page.locator(".link-row", { has: page.locator(`a[href="${stress.url}"]`) });
  await linkAct(page, row, "Edit");
  const notes = page.locator(".link-row.is-editing").getByLabel("Notes");
  await expect(notes).toHaveValue(stress.notes);
  const m = await notes.evaluate(t => ({ client: t.clientHeight, scroll: t.scrollHeight }));
  expect(m.scroll, "the notes need no scrolling").toBeLessThanOrEqual(m.client + 1);
  expect(m.client, "taller than one line").toBeGreaterThan(60);
  await notes.press("Escape");
  await expect(page.locator(".link-row.is-editing")).toHaveCount(0);
  await idle(page);
});

// A person's page, by Tab: out of Add an account (under "More ways to add":
// a picker whose open list of every account scrolls) on to the folded
// link-in-bio import's button,
// not to <body>: the open list was a Tab stop (Chromium's focusable
// scrollers) that went as the field lost focus.
test("Tab goes on from a person's Add an account picker", async ({ page }) => {
  await page.goto(`/people/${stressData().person}`);
  await expect(page.locator(".page-head .action-menu-btn")).toBeVisible();
  await idle(page);
  await openMoreWays(page);
  const picker = page.getByRole("combobox", { name: "Add an account" });
  await picker.focus();
  await expect(page.locator(".person-add .picker-list")).toBeVisible();
  expect(await page.locator(".person-add .picker-list").evaluate(ul => ul.scrollHeight > ul.clientHeight), "the open list scrolls").toBe(true);
  await page.keyboard.press("Tab");
  await expect(page.getByRole("button", { name: "Import from link-in-bio…" })).toBeFocused();
  await idle(page);
});

// A person's page opens with its link-in-bio import and its Add a link form
// folded, each behind a button (the import's among the other ways to add a
// profile, behind "More ways to add"). A click opens it in place, focus in its
// first field (the import's link to Settings while the import is off, as
// in this instance; its notice only shows then). Escape folds an empty
// one, focus back on its button. A typed link asks before Cancel or Escape
// drops it: Keep editing keeps it, Discard empties and folds the form.
test("a person's page folds its link-in-bio import and Add a link", async ({ page }) => {
  await page.goto(`/people/${stressData().person}`);
  await expect(page.locator(".page-head .action-menu-btn")).toBeVisible();
  await idle(page);
  const importButton = page.getByRole("button", { name: "Import from link-in-bio…" });
  const addButton = page.locator(".person-link-add").getByRole("button", { name: "Add link…" });
  await expect(importButton).toBeHidden();
  await openMoreWays(page);
  await expect(importButton).toBeVisible();
  await expect(addButton).toBeVisible();
  await expect(page.locator(".bio-import")).toHaveCount(0);
  await expect(page.getByText("Off: FeedVault fetches no page unless you allow it.")).toHaveCount(0);
  await expect(page.locator(".person-link-add .link-form")).toHaveCount(0);

  // The import: opened, its notice and its link to Settings, focused; Escape folds it.
  const box = await openBioImport(page);
  await expect(box.getByText("Off: FeedVault fetches no page unless you allow it.")).toBeVisible();
  await expect(box.getByRole("link", { name: "Turn it on in Settings" })).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(box).toHaveCount(0);
  await expect(importButton).toBeFocused();
  await openBioImport(page);
  await page.locator(".bio-import").getByRole("button", { name: "Cancel" }).click();
  await expect(page.locator(".bio-import")).toHaveCount(0);
  await expect(importButton).toBeFocused();

  // Add a link: focus in Address; empty, Escape folds it.
  const form = await openAddLink(page);
  const address = form.getByLabel("Address");
  await expect(address).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(form).toHaveCount(0);
  await expect(addButton).toBeFocused();

  // Typed: Escape asks; Keep editing keeps it, Cancel asks again, Discard folds it empty.
  await openAddLink(page);
  await address.fill("https://e2e-fold.example/not-saved");
  await page.keyboard.press("Escape");
  const dialog = page.getByRole("alertdialog");
  await expect(dialog).toContainText("The new link is not saved.");
  await dialog.getByRole("button", { name: "Keep editing" }).click();
  await expect(dialog).toHaveCount(0);
  await expect(address).toHaveValue("https://e2e-fold.example/not-saved");
  await form.getByRole("button", { name: "Cancel" }).click();
  await expect(dialog).toContainText("The new link is not saved.");
  await dialog.getByRole("button", { name: "Discard" }).click();
  await expect(form).toHaveCount(0);
  await expect(addButton).toBeFocused();
  await openAddLink(page);
  await expect(address).toHaveValue("");
  await idle(page);
});

async function makeLinks(request, urls) {
  const ids = [];
  for (const url of urls) {
    const r = await request.post("/api/links", { headers: H, data: { url, title: url.replace(/^https:\/\//, "") } });
    ids.push((await r.json()).link.id);
  }
  return ids;
}

// The head counts every link, whatever the filters and the tab (#261); the
// filters are in the address, so a reload and Back keep them.
test("Links: the count is every link; the filters, which a reload and Back keep", async ({ page, request }) => {
  const host = `e2e-filters-${Date.now()}.example`;
  const ids = await makeLinks(request, [`https://${host}/a`, `https://${host}/b`]);
  try {
    await openPage(page, { name: "Links", path: "/links" });
    const count = page.locator(".page-head .page-count");
    await expect(count).toHaveText(/^[\d,]+ links?$/);
    const total = await count.textContent();
    const filters = page.locator(".links-filters");
    const rows = page.locator(".link-list > li");

    // Kind, Site and Person fold behind Filters, which counts the ones on.
    await expect(filters.getByLabel("Site")).toBeHidden();
    await openFilters(page);
    await filters.getByLabel("Site").selectOption(host);
    await expect(filters.locator(".filters-toggle .chip")).toHaveText("1");
    await expect(page).toHaveURL(`/links?site=${host}`);
    await expect(rows).toHaveCount(2);
    await expect(count).toHaveText(total);

    await page.reload();
    await expect(filters.getByLabel("Site")).toHaveValue(host);
    await expect(rows).toHaveCount(2);
    await expect(count).toHaveText(total);

    const search = page.getByRole("textbox", { name: "Search links" });
    await search.fill(`${host}/b`);
    await expect(page).toHaveURL(`/links?site=${host}&q=${encodeURIComponent(`${host}/b`)}`);
    await expect(count).toHaveText(total);

    await page.locator('#main-nav a.side-link[href="/tags"]').click();
    await expect(page).toHaveURL(/\/tags$/);
    await page.goBack();
    await expect(search).toHaveValue(`${host}/b`);
    await expect(filters.getByLabel("Site")).toHaveValue(host);
    await expect(rows).toHaveCount(1);
    await expect(count).toHaveText(total);

    await filters.getByRole("button", { name: "Clear filters" }).click();
    await expect(page).toHaveURL(/\/links$/);
    await expect(search).toHaveValue("");
    await expect(count).toHaveText(total);
    await idle(page);
  } finally {
    for (const id of ids) await request.delete(`/api/links/${id}`, { headers: H });
  }
});

// A filter change while a link has unsaved edits asks first (it may hide
// the link); Clear filters hides none, and goes on.
test("Links: a filter change asks before dropping a link's unsaved edits", async ({ page, request }) => {
  const host = `e2e-guard-${Date.now()}.example`;
  const ids = await makeLinks(request, [`https://${host}/a`]);
  try {
    await page.goto(`/links?q=${host}`);
    const rows = page.locator(".link-list > li");
    await expect(rows).toHaveCount(1);
    await idle(page);
    const dialog = page.getByRole("alertdialog");
    const kind = page.locator(".links-filters").getByLabel("Kind");
    const search = page.getByRole("textbox", { name: "Search links" });
    await openFilters(page);
    await linkAct(page, rows.first(), "Edit");
    const editing = page.locator(".link-row.is-editing");
    await editing.getByLabel("Title").fill("typed, not saved");

    await kind.selectOption("social");
    await expect(dialog).toContainText("not saved");
    await dialog.getByRole("button", { name: "Keep editing" }).click();
    await expect(page).toHaveURL(`/links?q=${host}`);
    await expect(kind).toHaveValue("");
    await expect(editing.getByLabel("Title")).toHaveValue("typed, not saved");

    await search.fill(`${host}/zzz`);
    await expect(dialog).toContainText("not saved");
    await dialog.getByRole("button", { name: "Keep editing" }).click();
    await expect(search).toHaveValue(host);
    await expect(page).toHaveURL(`/links?q=${host}`);
    await expect(editing.getByLabel("Title")).toHaveValue("typed, not saved");

    await page.locator(".links-filters").getByRole("button", { name: "Clear filters" }).click();
    await expect(page).toHaveURL(/\/links$/);
    await expect(dialog).toHaveCount(0);
    await expect(editing.getByLabel("Title")).toHaveValue("typed, not saved");

    await kind.selectOption("social");
    await dialog.getByRole("button", { name: "Discard" }).click();
    await expect(page).toHaveURL("/links?kind=social");
    await expect(page.locator(".link-row", { hasText: host })).toHaveCount(0);
    await idle(page);
  } finally {
    for (const id of ids) await request.delete(`/api/links/${id}`, { headers: H });
  }
});

// #172: the router puts Clear filters in the address at once and renders it
// in a transition; a Kind chosen before that render started from the
// filters before the clear (`?q=…&kind=social`). Chosen in the same task as
// the click, once the address is clear, so it always lands in between.
test("Links: a filter changed right after Clear filters keeps the others cleared", async ({ page, request }) => {
  const host = `e2e-clear-${Date.now()}.example`;
  const ids = await makeLinks(request, [`https://${host}/a`]);
  try {
    await page.goto(`/links?q=${host}`);
    await expect(page.locator(".link-list > li")).toHaveCount(1);
    await idle(page);
    const cleared = await page.evaluate(async () => {
      const filters = document.querySelector(".links-filters");
      [...filters.querySelectorAll("button")].find(b => b.textContent.includes("Clear filters")).click();
      let n = 0;
      while (location.search && n < 1000) { await Promise.resolve(); n++; }
      const cleared = !location.search;
      const kind = [...filters.querySelectorAll("select")].find(s => [...s.options].some(o => o.value === "social"));
      kind.value = "social";
      kind.dispatchEvent(new Event("change", { bubbles: true }));
      return cleared;
    });
    expect(cleared).toBe(true);
    await expect(page).toHaveURL("/links?kind=social");
    await idle(page);
  } finally {
    for (const id of ids) await request.delete(`/api/links/${id}`, { headers: H });
  }
});

// #126: an edit to an address saved already points at that link, as Add
// does: every filter off, the link lit and in view, the edit still open.
test("Links: an edit to a saved address lights the link that has it", async ({ page, request, pageErrors }) => {
  const host = `e2e-taken-${Date.now()}.example`;
  const [a, b] = await makeLinks(request, [`https://${host}/a`, `https://${host}/b`]);
  // The server's answer to the taken address: a 409, which the test is about.
  pageErrors.allow(new RegExp(`^api: POST \\S+/api/links/${b} → 409$`));
  pageErrors.allow(new RegExp(`^console: .*status of 409 .*/api/links/${b}\\)$`));
  try {
    await page.goto(`/links?q=${encodeURIComponent(`${host}/b`)}`);
    await expect(page.locator(".link-list > li")).toHaveCount(1);
    await idle(page);
    await linkAct(page, page.locator(".link-row"), "Edit");
    const editing = page.locator(".link-row.is-editing");
    await editing.getByLabel("Address").fill(`https://${host}/a`);
    await editing.getByRole("button", { name: "Save" }).click();
    await expect(editing.getByRole("alert")).toContainText("saved already");
    await expect(page).toHaveURL(/\/links$/);
    const lit = page.locator(`.link-row.is-flash[data-link-id="${a}"]`);
    await expect(lit).toHaveCount(1);
    await expect(lit).toBeInViewport();
    await expect(editing.getByLabel("Address")).toHaveValue(`https://${host}/a`);
    await idle(page);
  } finally {
    const { links } = await (await request.get(`/api/links?q=${host}`, { headers: H })).json();
    for (const l of links) await request.delete(`/api/links/${l.id}`, { headers: H });
  }
});

// #126: an address typed with no scheme is saved as https://, not refused.
test("Links: an address with no scheme is added as https://", async ({ page, request }) => {
  const host = `e2e-scheme-${Date.now()}.example`;
  try {
    await openPage(page, { name: "Links", path: "/links" });
    const add = await openLinksAdd(page);
    await add.getByLabel("Address").fill(`${host}/x`);
    await add.getByLabel("Address").press("Enter");
    await expect(add).toBeHidden();
    const row = page.locator(".link-row", { has: page.locator(`a[href="https://${host}/x"]`) });
    await expect(row).toHaveCount(1);
    await idle(page);
  } finally {
    const { links } = await (await request.get(`/api/links?q=${host}`, { headers: H })).json();
    for (const l of links) await request.delete(`/api/links/${l.id}`, { headers: H });
  }
});

/* ── Quick-add (#165 A): Alt+L, the header's + Link, a dropped URL ── */

// The clipboard as the quick-add reads it: this text, or a refusal (as a
// browser that was not given the permission). No real clipboard is touched.
async function stubClipboard(page, text) {
  await page.addInitScript(t => {
    Object.defineProperty(navigator, "clipboard", {
      configurable: true,
      value: { readText: () => (t == null ? Promise.reject(new DOMException("denied", "NotAllowedError")) : Promise.resolve(t)) },
    });
  }, text);
}

// A drag from outside the page carrying ``url``, over the page; then
// dropped on the drop overlay, once it shows.
async function dragUrlIn(page, url) {
  await page.evaluate(u => {
    const dt = new DataTransfer();
    dt.setData("text/uri-list", u);
    dt.setData("text/plain", u);
    window.__fvDrop = dt;
    const main = document.querySelector("main");
    for (const type of ["dragenter", "dragover"]) {
      main.dispatchEvent(new DragEvent(type, { bubbles: true, cancelable: true, dataTransfer: dt }));
    }
  }, url);
}
async function dropOnOverlay(page) {
  await page.evaluate(() => {
    const el = document.querySelector(".drop-overlay");
    el.dispatchEvent(new DragEvent("drop", { bubbles: true, cancelable: true, dataTransfer: window.__fvDrop }));
  });
}

async function linkByUrl(request, url) {
  const { links } = await (await request.get(`/api/links?q=${encodeURIComponent(new URL(url).host)}`, { headers: H })).json();
  return links.find(l => l.url === url) || null;
}

async function cleanUp(request, host, pid) {
  const { links } = await (await request.get(`/api/links?q=${encodeURIComponent(host)}`, { headers: H })).json();
  for (const l of links) await request.delete(`/api/links/${l.id}`, { headers: H });
  if (pid != null) await request.delete(`/api/people/${pid}`, { headers: H });
}

test("quick-add: Alt+L prefills the clipboard's address, Enter saves to a recent person", async ({ page, request }) => {
  const stamp = Date.now();
  const host = `e2e-quick-${stamp}.example`;
  const name = `E2E recent ${stamp}`;
  const pid = (await (await request.post("/api/people", { headers: H, data: { name } })).json()).person.id;
  try {
    // Given a link just now: the most recent person, first under "No person".
    await request.post("/api/links", { headers: H, data: { url: `https://${host}/older`, person: pid } });
    await stubClipboard(page, `  https://${host}/from-clipboard \n`);
    await openPage(page, { name: "Links", path: "/links" });
    await page.locator("body").press("Alt+l");
    const dialog = page.getByRole("dialog", { name: "Add a link" });
    await expect(dialog).toBeVisible();
    await expect(dialog.getByLabel("Address")).toHaveValue(`https://${host}/from-clipboard`);
    const picker = dialog.getByRole("combobox", { name: "Person" });
    await expect(picker).toBeFocused();
    const options = dialog.getByRole("option");
    await expect(options.first()).toHaveText("No person (Unsorted)");
    await expect(options.nth(1)).toHaveText(name);
    await expect(dialog.locator(".person-pick-head").first()).toHaveText("Recent");
    await expect(options.first()).toHaveAttribute("aria-selected", "true");

    await picker.press("ArrowDown");
    await expect(options.nth(1)).toHaveAttribute("aria-selected", "true");
    await expect(dialog.getByRole("button", { name: `Save to ${name}` })).toBeVisible();
    await dialog.getByLabel("Title").fill("From the clipboard");
    await picker.press("Enter");
    await expect(dialog).toBeHidden();
    const toast = page.locator(".toast", { hasText: `Link saved to ${name}` });
    await expect(toast).toBeVisible();
    await expect(toast.getByRole("link", { name: "Show" })).toHaveAttribute("href", `/people/${pid}`);
    const saved = await linkByUrl(request, `https://${host}/from-clipboard`);
    expect(saved.people).toEqual([{ id: pid, name }]);
    expect(saved.title).toBe("From the clipboard");
    // The Links page lists it without a reload.
    await expect(page.locator(".link-row", { hasText: "From the clipboard" })).toHaveCount(1);

    // Typing searches everyone; Alt+L again (from a button) keeps what was typed; Escape closes.
    await page.locator("body").press("Alt+l");
    await expect(dialog).toBeVisible();
    await dialog.getByLabel("Title").fill("typed, kept");
    await dialog.getByRole("combobox", { name: "Person" }).fill(`recent ${stamp}`);
    // Matches first; a name that is nobody's can still be made a new person.
    await expect(options).toHaveText([name, `Create “recent ${stamp}”`, "No person (Unsorted)"]);
    await dialog.getByRole("button", { name: "Cancel" }).focus();
    await page.keyboard.press("Alt+l");
    await expect(dialog.getByLabel("Title")).toHaveValue("typed, kept");
    await expect(dialog.getByRole("combobox", { name: "Person" })).toHaveValue(`recent ${stamp}`);
    await page.keyboard.press("Escape");
    await expect(dialog).toBeHidden();
    await idle(page);
  } finally {
    await cleanUp(request, host, pid);
  }
});

test("quick-add: the header's + Link saves a typed address to no one; no clipboard is fine", async ({ page, request }) => {
  const host = `e2e-quick-untied-${Date.now()}.example`;
  try {
    await stubClipboard(page, null);                 // the permission refused: nothing shows, nothing fails
    await openPage(page, { name: "Feed", path: "/" });
    await page.getByRole("banner").getByRole("button", { name: "Add a link" }).click();
    const dialog = page.getByRole("dialog", { name: "Add a link" });
    const address = dialog.getByLabel("Address");
    await expect(address).toBeFocused();
    await expect(address).toHaveValue("");
    await address.fill(`${host}/typed`);
    await expect(dialog.getByRole("button", { name: "Save to Unsorted" })).toBeVisible();
    await address.press("Enter");
    await expect(dialog).toBeHidden();
    const toast = page.locator(".toast", { hasText: "Link saved to Unsorted" });
    await expect(toast.getByRole("link", { name: "Show" })).toHaveAttribute("href", "/links?person=none");
    const saved = await linkByUrl(request, `https://${host}/typed`);
    expect(saved.people).toEqual([]);
    await idle(page);
  } finally {
    await cleanUp(request, host);
  }
});

test("quick-add: Alt+L while typing types, it does not open", async ({ page }) => {
  await stubClipboard(page, null);
  await openPage(page, { name: "Links", path: "/links" });
  await page.getByRole("textbox", { name: "Search links" }).press("Alt+l");
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await idle(page);
});

test("quick-add: a dropped URL opens it; one saved already says whose it is", async ({ page, request, pageErrors }) => {
  const stamp = Date.now();
  const host = `e2e-quick-drop-${stamp}.example`;
  const name = `E2E dropped ${stamp}`;
  const pid = (await (await request.post("/api/people", { headers: H, data: { name } })).json()).person.id;
  // The server's answer to the address saved already: a 409, which the test is about.
  pageErrors.allow(/^api: POST \S+\/api\/links → 409$/);
  pageErrors.allow(/^console: .*status of 409 .*\/api\/links\)$/);
  try {
    await openPage(page, { name: "Collections", path: "/collections" });
    await dragUrlIn(page, `https://${host}/dropped`);
    await expect(page.locator(".drop-overlay")).toBeVisible();
    await expect(page.locator(".drop-overlay")).toHaveText("Drop to add the link");
    await dropOnOverlay(page);
    await expect(page.locator(".drop-overlay")).toHaveCount(0);
    const dialog = page.getByRole("dialog", { name: "Add a link" });
    await expect(dialog.getByLabel("Address")).toHaveValue(`https://${host}/dropped`);
    const picker = dialog.getByRole("combobox", { name: "Person" });
    await expect(picker).toBeFocused();
    await picker.fill(name);
    await picker.press("Enter");                      // the one match, highlighted
    await expect(page.locator(".toast", { hasText: `Link saved to ${name}` })).toBeVisible();

    // The same address again: not saved twice, and the message leads to its person.
    await dragUrlIn(page, `https://${host}/dropped`);
    await dropOnOverlay(page);
    await expect(dialog.getByLabel("Address")).toHaveValue(`https://${host}/dropped`);
    await dialog.getByRole("combobox", { name: "Person" }).press("Enter");    // to no one
    const alert = dialog.locator(".quick-add-taken");
    await expect(alert).toHaveText(`Already saved, tied to ${name}.`);
    await alert.getByRole("link", { name }).click();
    await expect(dialog).toBeHidden();
    await expect(page).toHaveURL(`/people/${pid}`);
    await idle(page);
  } finally {
    await cleanUp(request, host, pid);
  }
});

test("quick-add: a name that is nobody's creates the person, whose page opens; an alias finds them", async ({ page, request }) => {
  const stamp = Date.now();
  const host = `e2e-quick-new-${stamp}.example`;
  const name = `E2E new artist ${stamp}`;
  let pid = null;
  try {
    await openPage(page, { name: "Collections", path: "/collections" });
    await dragUrlIn(page, `https://${host}/new`);
    await dropOnOverlay(page);
    const dialog = page.getByRole("dialog", { name: "Add a link" });
    const picker = dialog.getByRole("combobox", { name: "Person" });
    await picker.fill(name);
    await expect(dialog.getByRole("option", { name: `Create “${name}”` })).toHaveAttribute("aria-selected", "true");
    await expect(dialog.getByRole("button", { name: `Save to new person ${name}` })).toBeVisible();
    await picker.press("Enter");
    await expect(dialog).toBeHidden();
    await expect(page.locator(".toast", { hasText: `${name} created, link saved` })).toBeVisible();
    await expect(page).toHaveURL(/\/people\/\d+$/);
    pid = Number(new URL(page.url()).pathname.split("/").pop());
    const saved = await linkByUrl(request, `https://${host}/new`);
    expect(saved.people.map(p => p.id)).toEqual([pid]);

    // Also known as: saved with the About fields, and the pickers find them by it.
    const alias = `Alias ${stamp}`;
    await page.locator(".person-about").getByRole("button", { name: /^Edit about / }).click();
    const field = page.getByPlaceholder("Add another name…");
    await field.fill(alias);
    await field.press("Enter");
    await page.locator(".person-about").getByRole("button", { name: "Save" }).click();
    await expect(page.locator(".person-about").getByRole("button", { name: "Save" })).toHaveCount(0);
    const got = await (await request.get(`/api/people/${pid}`, { headers: H })).json();
    expect(got.aliases).toEqual([alias]);
    await page.getByRole("banner").getByRole("button", { name: "Add a link" }).click();
    await dialog.getByRole("combobox", { name: "Person" }).fill(alias);
    await expect(dialog.getByRole("option", { name })).toBeVisible();
    await expect(dialog.getByRole("option", { name: /^Create/ })).toHaveCount(0);
    await dialog.getByRole("button", { name: "Cancel" }).click();
    await idle(page);
  } finally {
    await cleanUp(request, host, pid);
  }
});

test("quick-add: a drag that starts in the page is left to the page", async ({ page }) => {
  await openPage(page, { name: "Collections", path: "/collections" });
  // As a collection card's reorder, or an image dragged: dragstart comes first.
  await page.evaluate(() => {
    const dt = new DataTransfer();
    dt.setData("text/uri-list", "https://inside.example/");
    const main = document.querySelector("main");
    main.dispatchEvent(new DragEvent("dragstart", { bubbles: true, dataTransfer: dt }));
    main.dispatchEvent(new DragEvent("dragover", { bubbles: true, cancelable: true, dataTransfer: dt }));
  });
  await expect(page.locator(".drop-overlay")).toHaveCount(0);
  await page.evaluate(() => {
    const main = document.querySelector("main");
    main.dispatchEvent(new DragEvent("drop", { bubbles: true, cancelable: true, dataTransfer: new DataTransfer() }));
    main.dispatchEvent(new DragEvent("dragend", { bubbles: true }));
  });
  await expect(page.getByRole("dialog")).toHaveCount(0);

  // Its dragend never came (the dragged node went away): a drag from
  // outside, once the page's drag events have stopped, is taken again.
  await page.evaluate(() => document.querySelector("main")
    .dispatchEvent(new DragEvent("dragstart", { bubbles: true, dataTransfer: new DataTransfer() })));
  await page.waitForTimeout(800);
  await dragUrlIn(page, "https://outside.example/");
  await expect(page.locator(".drop-overlay")).toBeVisible();
  await page.evaluate(() => window.dispatchEvent(new DragEvent("dragleave", { relatedTarget: null })));
  await expect(page.locator(".drop-overlay")).toHaveCount(0);
  await idle(page);
});

test("quick-add: text dragged into a text field is left to the field; plain words open nothing", async ({ page }) => {
  await openPage(page, { name: "Links", path: "/links" });
  const field = page.getByRole("textbox", { name: "Search links" });
  // Over and onto a text field: not taken (the browser types it there), no overlay, even for a link.
  const taken = await field.evaluate(el => {
    const out = [];
    for (const [type, text] of [["text/plain", "some words"], ["text/uri-list", "https://a.example/"]]) {
      const dt = new DataTransfer();
      dt.setData(type, text);
      for (const ev of ["dragenter", "dragover", "drop"]) {
        out.push(!el.dispatchEvent(new DragEvent(ev, { bubbles: true, cancelable: true, dataTransfer: dt })));
      }
    }
    return out;
  });
  expect(taken, "no drag event on the field was cancelled").toEqual([false, false, false, false, false, false]);
  await expect(page.locator(".drop-overlay")).toHaveCount(0);
  await expect(page.getByRole("dialog")).toHaveCount(0);

  // Plain words dropped on the page: no overlay while dragged, no dialog, no error.
  await page.evaluate(() => {
    const dt = new DataTransfer();
    dt.setData("text/plain", "just some words");
    const main = document.querySelector("main");
    for (const ev of ["dragenter", "dragover", "drop"]) main.dispatchEvent(new DragEvent(ev, { bubbles: true, cancelable: true, dataTransfer: dt }));
  });
  await expect(page.locator(".drop-overlay")).toHaveCount(0);
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await expect(page.locator(".toast")).toHaveCount(0);

  // A plain-text address dropped on the page opens the quick-add with it.
  await page.evaluate(() => {
    const dt = new DataTransfer();
    dt.setData("text/plain", "https://plain.example/x");
    const main = document.querySelector("main");
    for (const ev of ["dragenter", "dragover", "drop"]) main.dispatchEvent(new DragEvent(ev, { bubbles: true, cancelable: true, dataTransfer: dt }));
  });
  await expect(page.getByRole("dialog", { name: "Add a link" }).getByLabel("Address")).toHaveValue("https://plain.example/x");
  await page.keyboard.press("Escape");
  await idle(page);
});

/* ── Unsorted (#165 B): the queue, assign, select, Copy URLs ── */

// The clipboard as Copy URLs writes it: kept in window.__fvCopied, never
// the real one. Reading it is refused (the quick-add then reads nothing).
async function stubClipboardWrites(page) {
  await page.addInitScript(() => {
    window.__fvCopied = [];
    Object.defineProperty(navigator, "clipboard", {
      configurable: true,
      value: {
        writeText: t => { window.__fvCopied.push(t); return Promise.resolve(); },
        readText: () => Promise.reject(new DOMException("denied", "NotAllowedError")),
      },
    });
  });
}
const copied = page => page.evaluate(() => window.__fvCopied);

async function unsortedCount(request) {
  return (await (await request.get("/api/jobs", { headers: H })).json()).unsorted_links;
}

test("Unsorted: the tab, and the nav's count that follows saves, deletes and assigns", async ({ page, request }) => {
  const stamp = Date.now();
  const host = `e2e-unsorted-${stamp}.example`;
  const name = `E2E sorter ${stamp}`;
  const pid = (await (await request.post("/api/people", { headers: H, data: { name } })).json()).person.id;
  await makeLinks(request, [`https://${host}/a`, `https://${host}/b`]);
  await request.post("/api/links", { headers: H, data: { url: `https://${host}/tied`, person: pid } });
  // The demo's own Unsorted links, given back to no one at the end.
  let parked = [];
  try {
    await stubClipboard(page, null);
    const before = await unsortedCount(request);
    await openPage(page, { name: "Links", path: "/links" });
    const badge = page.locator("#main-nav a.side-unsorted");
    await expect(badge).toHaveText(String(before));
    await expect(badge).toHaveAttribute("href", "/links?person=none");
    await expect(badge).toHaveAccessibleName(`Unsorted links: ${before}`);
    // It says what it counts (#295), as the Feed's "N new" does.
    await expect(badge).toHaveAttribute("title", /^\S+ unsorted: /);

    // One click to the queue, from the tab: only links of no one.
    const tab = page.locator(".links-tabs").getByRole("button", { name: /^Unsorted/ });
    await expect(tab).toHaveText(`Unsorted${before}`);
    await tab.click();
    await expect(page).toHaveURL("/links?person=none");
    await expect(tab).toHaveAttribute("aria-pressed", "true");
    await page.getByRole("textbox", { name: "Search links" }).fill(host);
    const rows = page.locator(".link-list > li");
    await expect(rows).toHaveCount(2);
    await expect(rows.locator(".link-person")).toHaveCount(0);

    // A delete, a quick-add to no one: the count follows at once, not on the next poll.
    await linkAct(page, rows.filter({ hasText: `${host}/a` }), "Delete");
    await page.getByRole("alertdialog").getByRole("button", { name: "Delete link" }).click();
    await expect(badge).toHaveText(String(before - 1));
    // The page's own Add link: the header's "+ Link" is not shown here.
    await expect(page.getByRole("banner").getByRole("button", { name: "Add a link" })).toHaveCount(0);
    const dialog = await openLinksAdd(page);
    await dialog.getByLabel("Address").fill(`https://${host}/quick`);
    await dialog.getByLabel("Address").press("Enter");
    await expect(dialog).toBeHidden();
    await expect(badge).toHaveText(String(before));
    await expect(rows).toHaveCount(2);

    // Nothing left to sort: no badge, and the queue says so.
    parked = (await (await request.get("/api/links?person=none", { headers: H })).json()).links.map(l => l.id);
    await request.post("/api/links/assign", { headers: H, data: { ids: parked, person: pid } });
    // (Changed from elsewhere: read on the next poll, or at once on a reload.)
    await page.goto("/links?person=none");
    await expect(page.locator(".card .empty")).toHaveText("Nothing to sort: every link has its person.");
    await expect(badge).toHaveCount(0);
    await expect(tab).toHaveText("Unsorted");
    await idle(page);
  } finally {
    if (parked.length) await request.post("/api/links/assign", { headers: H, data: { ids: parked, person: null } });
    await cleanUp(request, host, pid);
  }
});

test("Unsorted: Assign… gives a row's link to a recent person by keyboard, with Undo", async ({ page, request }) => {
  const stamp = Date.now();
  const host = `e2e-assign-${stamp}.example`;
  const name = `E2E assignee ${stamp}`;
  const pid = (await (await request.post("/api/people", { headers: H, data: { name } })).json()).person.id;
  try {
    await request.post("/api/links", { headers: H, data: { url: `https://${host}/theirs`, person: pid } });   // recent
    await makeLinks(request, [`https://${host}/one`, `https://${host}/two`]);
    await page.goto(`/links?person=none&q=${host}`);
    const rows = page.locator(".link-list > li");
    await expect(rows).toHaveCount(2);                      // newest first: two, one
    await idle(page);
    const badge = page.locator("#main-nav a.side-unsorted");
    const before = Number(await badge.textContent());

    await page.getByRole("button", { name: `Assign ${host}/two to a person` }).click();
    const picker = page.getByRole("combobox", { name: `Assign ${host}/two to` });
    await expect(picker).toBeFocused();
    const open = page.locator(".link-row.is-assigning");
    await expect(open.getByRole("option").first()).toHaveText(name);   // the most recent, and no "No person"
    await expect(open.locator(".person-pick-head").first()).toHaveText("Recent");
    await expect(open).not.toContainText("No person");
    await picker.press("Enter");
    await expect(rows).toHaveCount(1);
    const toast = page.locator(".toast", { hasText: `${host}/two: assigned to ${name}` });
    await expect(toast).toBeVisible();
    await expect(badge).toHaveText(String(before - 1));
    expect((await linkByUrl(request, `https://${host}/two`)).people).toEqual([{ id: pid, name }]);
    // Focus went on to the next link's Assign…: Enter opens it, Escape closes it and gives focus back.
    const next = page.getByRole("button", { name: `Assign ${host}/one to a person` });
    await expect(next).toBeFocused();
    await page.keyboard.press("Enter");
    await expect(page.getByRole("combobox", { name: `Assign ${host}/one to` })).toBeFocused();
    await page.keyboard.press("Escape");
    await expect(open).toHaveCount(0);
    await expect(next).toBeFocused();

    // Undo: back with no one, in the queue again.
    await toast.getByRole("button", { name: "Undo" }).click();
    await expect(rows).toHaveCount(2);
    await expect(badge).toHaveText(String(before));
    expect((await linkByUrl(request, `https://${host}/two`)).people).toEqual([]);
    await idle(page);
  } finally {
    await cleanUp(request, host, pid);
  }
});

// #261: a link whose address names someone (here an alias of theirs) gets
// that person as its one button, assigned in one click; the picker opens
// over the grid, which does not move, and shows them first. In All links a
// link of no one says "Unsorted" and has the same button. The head keeps
// its place from tab to tab, and has the only Add link.
test("Unsorted: the person a link names, in one click; the picker over the grid; All links marks it", async ({ page, request }) => {
  const stamp = Date.now();
  const key = `e2esug${stamp}`;
  const name = `E2E Suggested ${stamp}`;
  const pid = (await (await request.post("/api/people", { headers: H, data: { name } })).json()).person.id;
  await request.post(`/api/people/${pid}`, { headers: H, data: { aliases: [key] } });
  try {
    await request.post("/api/links", { headers: H, data: { url: `https://linktr.ee/${key}`, title: `Named ${stamp}` } });
    await request.post("/api/links", { headers: H, data: { url: `https://${key}-plain.example/x`, title: `Plain ${stamp}` } });
    await page.goto(`/links?person=none&q=${key}`);
    const rows = page.locator(".link-list > li");
    await expect(rows).toHaveCount(2);
    await idle(page);
    const named = rows.filter({ hasText: `Named ${stamp}` });
    const plain = rows.filter({ hasText: `Plain ${stamp}` });
    // A guess (#295): "Name?", dashed, never an assigned person's chip; its ▾ picks someone else.
    const one = named.getByRole("button", { name: `Assign Named ${stamp} to ${name} (suggested)` });
    await expect(one).toHaveText(`${name}?`);
    await expect(one).toHaveAttribute("title", `Suggested: matches ${key}. Click to assign it to ${name}`);
    await expect(named.locator(".link-assign.is-suggested")).toHaveCSS("border-top-style", "dashed");
    await expect(named.locator(".person-chip")).toHaveCount(0);
    const other = named.getByRole("button", { name: `Assign Named ${stamp} to someone else` });
    await other.click();
    await expect(page.locator(".link-assign-pop")).toBeVisible();
    await expect(page.getByRole("combobox", { name: `Assign Named ${stamp} to` })).toBeFocused();
    await page.keyboard.press("Escape");
    await expect(page.locator(".link-assign-pop")).toHaveCount(0);
    await expect(other).toBeFocused();
    await expect(plain.getByRole("button", { name: `Assign Plain ${stamp} to a person` })).toBeVisible();

    // The picker: over the grid, which keeps every card where it was.
    const boxes = () => rows.evaluateAll(els => els.map(e => { const r = e.getBoundingClientRect(); return [r.x, r.y, r.width, r.height]; }));
    const before = await boxes();
    await plain.getByRole("button", { name: `Assign Plain ${stamp} to a person` }).click();
    await expect(page.locator(".link-assign-pop")).toBeVisible();
    await expect(page.getByRole("combobox", { name: `Assign Plain ${stamp} to` })).toBeFocused();
    expect(await boxes()).toEqual(before);
    await page.keyboard.press("Escape");
    await expect(page.locator(".link-assign-pop")).toHaveCount(0);

    // From the menu, someone else: the person it names comes first, and says why.
    await linkAct(page, named, "Assign to someone else…");
    const pop = page.locator(".link-assign-pop");
    await expect(pop.locator(".person-pick-head").first()).toHaveText("Suggested");
    await expect(pop.getByRole("option").first()).toContainText(`${name}Matches ${key}`);
    await page.keyboard.press("Escape");

    // One click: theirs, out of the queue.
    await one.click();
    await expect(page.locator(".toast", { hasText: `Named ${stamp}: assigned to ${name}` })).toBeVisible();
    await expect(rows).toHaveCount(1);
    expect((await linkByUrl(request, `https://linktr.ee/${key}`)).people).toEqual([{ id: pid, name }]);

    // All links: the one left says Unsorted and keeps its Assign…; the other has its person.
    const addAt = async () => (await page.locator(".links-add-open").boundingBox()).x;
    await page.goto(`/links?q=${key}`);
    await expect(rows).toHaveCount(2);
    await idle(page);
    await expect(plain.locator(".link-unsorted")).toHaveText("Unsorted");
    await expect(plain.getByRole("button", { name: `Assign Plain ${stamp} to a person` })).toBeVisible();
    await expect(named.locator(".link-unsorted")).toHaveCount(0);
    await expect(page.getByRole("banner").getByRole("button", { name: "Add a link" })).toHaveCount(0);
    const x = await addAt();
    await page.getByRole("group", { name: "Show", exact: true }).getByRole("button", { name: /^Downloads/ }).click();
    await expect(page.locator(".card .empty")).toBeVisible();
    await expect(page.locator(".page-head .select-toggle")).toBeDisabled();
    expect(await addAt()).toBe(x);
    await idle(page);
  } finally {
    const { links } = await (await request.get(`/api/links?q=${key}`, { headers: H })).json();
    for (const l of links) await request.delete(`/api/links/${l.id}`, { headers: H });
    await request.delete(`/api/people/${pid}`, { headers: H });
  }
});

// #295: the card's picker makes a person of a name that is nobody's, and
// says so: its field ("Search or create a person…") and, with no people
// yet, its empty list.
test("Assign picker: type a name to create a person, said when there are no people", async ({ page, request }) => {
  const stamp = Date.now();
  const host = `e2e-create-${stamp}.example`;
  const name = `E2E Made ${stamp}`;
  let pid = null;
  try {
    await request.post("/api/links", { headers: H, data: { url: `https://${host}/x`, title: `Make ${stamp}` } });
    // No people yet (the list stubbed empty): the list says how to make one.
    await page.route(url => url.pathname === "/api/people" || url.pathname === "/api/people/recent-links", route =>
      route.request().method() === "GET"
        ? route.fulfill({ json: route.request().url().includes("recent-links") ? { people: [] } : [] })
        : route.fallback());
    await request.post("/api/links", { headers: H, data: { url: `https://${host}` } });
    await page.goto(`/links?person=none&q=${host}`);
    const row = page.locator(".link-list > li").filter({ hasText: `Make ${stamp}` });
    await idle(page);
    // A link of a bare host and no title: its host as written, once (no "E2e-create-….example" over it).
    const bare = page.locator(".link-list > li").filter({ hasNotText: `Make ${stamp}` });
    await expect(bare.locator(".link-row-title")).toHaveText(host);
    await expect(bare.locator(".link-url")).toHaveCount(0);
    await row.getByRole("button", { name: `Assign Make ${stamp} to a person` }).click();
    const pop = page.locator(".link-assign-pop");
    const field = pop.getByRole("combobox", { name: `Assign Make ${stamp} to` });
    await expect(field).toHaveAttribute("placeholder", "Search or create a person…");
    await expect(pop.locator(".picker-empty")).toHaveText("No people yet: type a name to create one");
    await field.fill(name);
    await expect(pop.getByRole("option").first()).toContainText(name);
    await field.press("Enter");
    await expect(page.locator(".toast", { hasText: `Make ${stamp}: assigned to ${name}` })).toBeVisible();
    const link = await linkByUrl(request, `https://${host}/x`);
    expect(link.people.map(p => p.name)).toEqual([name]);
    pid = link.people[0].id;
    await idle(page);
  } finally {
    await page.unrouteAll({ behavior: "ignoreErrors" });
    await cleanUp(request, host, pid);
  }
});

test("Links: select with shift-click, copy the URLs, assign them all, delete", async ({ page, request }) => {
  const stamp = Date.now();
  const host = `e2e-select-${stamp}.example`;
  const name = `E2E bulk ${stamp}`;
  const pid = (await (await request.post("/api/people", { headers: H, data: { name } })).json()).person.id;
  const urls = ["a", "b", "c", "d"].map(x => `https://${host}/${x}`);
  try {
    await makeLinks(request, urls);
    await stubClipboardWrites(page);
    await page.goto(`/links?q=${host}`);
    const rows = page.locator(".link-list > li");
    await expect(rows).toHaveCount(4);                      // newest first: d, c, b, a
    await idle(page);
    const shown = [...urls].reverse();

    // Checkboxes come with the head's Select, not before; with nothing chosen the bar's actions wait.
    await expect(rows.getByRole("checkbox")).toHaveCount(0);
    const bar = await selectLinks(page);
    await expect(bar.getByRole("button", { name: "Copy URLs" })).toBeDisabled();
    await rows.nth(0).getByRole("checkbox").click();
    await rows.nth(2).getByRole("checkbox").click({ modifiers: ["Shift"] });
    await expect(bar.locator(".select-count")).toHaveText("3 selected");
    await expect(rows.nth(1).getByRole("checkbox")).toBeChecked();
    await expect(rows.nth(3).getByRole("checkbox")).not.toBeChecked();

    await bar.getByRole("button", { name: "Copy URLs" }).click();
    await expect(page.locator(".toast", { hasText: "Copied 3 links" })).toBeVisible();
    expect(await copied(page)).toEqual([shown.slice(0, 3).join("\n")]);

    await bar.getByRole("button", { name: "Assign to…" }).click();
    const dialog = page.getByRole("dialog", { name: "Assign 3 links to…" });
    const picker = dialog.getByRole("combobox", { name: "Person" });
    await expect(picker).toBeFocused();
    await picker.fill(name);
    await picker.press("Enter");
    await expect(dialog).toBeHidden();
    await expect(page.locator(".toast", { hasText: `3 links assigned to ${name}` })).toBeVisible();
    await expect(bar).toHaveCount(0);
    await expect(rows.locator(".link-person")).toHaveCount(3);
    const { links } = await (await request.get(`/api/links?person=${pid}`, { headers: H })).json();
    expect(links.map(l => l.url)).toEqual(shown.slice(0, 3));   // in her order, as selected

    // The person's panel copies all of theirs, in its order.
    await page.goto(`/people/${pid}`);
    await page.locator(".person-links-section").getByRole("button", { name: "Copy URLs" }).click();
    await expect(page.locator(".toast", { hasText: "Copied 3 links" })).toBeVisible();
    expect((await copied(page)).at(-1)).toBe(shown.slice(0, 3).join("\n"));

    // Delete from the selection, through the confirm dialog.
    await page.goto(`/links?q=${host}`);
    await expect(rows).toHaveCount(4);
    await selectLinks(page);
    await rows.nth(3).getByRole("checkbox").click();
    await bar.getByRole("button", { name: "Delete…" }).click();
    const confirm = page.getByRole("alertdialog");
    await expect(confirm).toContainText("Delete 1 link?");
    await confirm.getByRole("button", { name: "Delete 1 link" }).click();
    await expect(rows).toHaveCount(3);
    await expect(page.locator(".toast", { hasText: "1 link deleted." })).toBeVisible();
    expect(await linkByUrl(request, urls[0])).toBeNull();
    await idle(page);
  } finally {
    await cleanUp(request, host, pid);
  }
});

test("Links: a shift range holds after a row comes in; Undo gives each link back to whom it had", async ({ page, request }) => {
  const stamp = Date.now();
  const host = `e2e-undo-${stamp}.example`;
  const people = {};
  for (const who of ["P", "Q", "R"]) {
    people[who] = (await (await request.post("/api/people", { headers: H, data: { name: `E2E ${who} ${stamp}` } })).json()).person.id;
  }
  const url = x => `https://${host}/${x}`;
  try {
    await makeLinks(request, [url("a")]);
    await request.post("/api/links", { headers: H, data: { url: url("b"), title: `${host}/b`, person: people.Q } });
    await makeLinks(request, [url("c")]);
    await stubClipboard(page, null);
    await page.goto(`/links?q=${host}`);
    const rows = page.locator(".link-list > li");
    await expect(rows).toHaveCount(3);                      // newest first: c, b, a
    await idle(page);

    // The anchor is c; a quick-add then puts d on top. The shift range is still c to a.
    const bar = await selectLinks(page);
    await rows.nth(0).getByRole("checkbox").click();
    const add = await openLinksAdd(page);
    await add.getByLabel("Address").fill(url("d"));
    await add.getByLabel("Address").press("Enter");
    await expect(add).toBeHidden();
    await expect(rows).toHaveCount(4);
    await expect(rows.nth(1).getByRole("checkbox")).toBeChecked();   // c, moved down one
    await rows.nth(3).getByRole("checkbox").click({ modifiers: ["Shift"] });
    await expect(bar.locator(".select-count")).toHaveText("3 selected");
    await expect(rows.nth(0).getByRole("checkbox")).not.toBeChecked();

    // c and a had no one, b had Q: all to P.
    await bar.getByRole("button", { name: "Assign to…" }).click();
    const dialog = page.getByRole("dialog", { name: "Assign 3 links to…" });
    await dialog.getByRole("combobox", { name: "Person" }).fill(`E2E P ${stamp}`);
    await dialog.getByRole("combobox", { name: "Person" }).press("Enter");
    const toast = page.locator(".toast", { hasText: `3 links assigned to E2E P ${stamp}` });
    await expect(toast).toBeVisible();

    // a moves on to R meanwhile: Undo leaves it there, the others go back.
    await request.post(`/api/links/${(await linkByUrl(request, url("a"))).id}`, { headers: H, data: { person: people.R } });
    await toast.getByRole("button", { name: "Undo" }).click();
    await expect(page.locator(".toast", { hasText: "1 link changed since: left as it is." })).toBeVisible();
    expect((await linkByUrl(request, url("a"))).people.map(p => p.id)).toEqual([people.R]);
    expect((await linkByUrl(request, url("b"))).people.map(p => p.id)).toEqual([people.Q]);
    expect((await linkByUrl(request, url("c"))).people).toEqual([]);
    await idle(page);
  } finally {
    await cleanUp(request, host, null);
    for (const pid of Object.values(people)) await request.delete(`/api/people/${pid}`, { headers: H });
  }
});

/* ── /links/add and the bookmarklet (#165 C) ── */

// /links/add with this fragment, loaded afresh (a new fragment on the page
// already open would only move the fragment, as in any browser): the form
// alone, no app around it.
async function openAdd(page, given, query = "") {
  await page.goto("about:blank");
  await page.goto(`/links/add${query}#${new URLSearchParams(given)}`);
  await expect(page.getByRole("heading", { level: 2, name: "Add a link" })).toBeVisible();
  await expect(page.locator("#main-nav")).toHaveCount(0);
  await idle(page);
}

test("/links/add: prefilled from the fragment; Enter saves only once a person is chosen; Add another", async ({ page, request }) => {
  const stamp = Date.now();
  const host = `e2e-add-page-${stamp}.example`;
  const url = `https://${host}/page?a=1&token=x#frag`;
  const name = `E2E add page ${stamp}`;
  const pid = (await (await request.post("/api/people", { headers: H, data: { name } })).json()).person.id;
  const sent = [];
  page.on("request", r => { if (r.isNavigationRequest()) sent.push(r.url()); });
  try {
    await request.post("/api/links", { headers: H, data: { url: `https://${host}/older`, person: pid } });
    await openAdd(page, { url, title: "  A page\n\ttitle  " });
    expect(sent.some(u => u.includes(host)), "the address never reaches the server").toBe(false);
    await expect(page).toHaveTitle("Add a link · FeedVault");
    await expect(page.getByLabel("Address")).toHaveValue(url);
    await expect(page.getByLabel("Title")).toHaveValue("A page title");
    await expect(page.locator(".links-add-refused")).toHaveCount(0);
    const picker = page.getByRole("combobox", { name: "Person" });
    await expect(picker).toBeFocused();
    const options = page.getByRole("option");
    await expect(options.first()).toHaveText("No person (Unsorted)");
    await expect(options.nth(1)).toHaveText(name);
    // Not a popup: Esc closes nothing, so the hint does not offer it.
    await expect(page.locator(".quick-add-hint")).not.toContainText("Esc");

    // Nothing is highlighted yet: Enter (by accident, as the window opens) saves nothing, here or in a field.
    await expect(page.locator('[role="option"][aria-selected="true"]')).toHaveCount(0);
    await picker.press("Enter");
    await page.getByLabel("Title").press("Enter");
    await expect(page.getByRole("alert")).toHaveText("Choose who it goes to first (↓ or a click), then Enter saves.");
    await idle(page);
    expect(await linkByUrl(request, url), "nothing saved before a choice").toBeNull();

    await picker.press("ArrowDown");                          // No person
    await expect(page.getByRole("alert")).toHaveCount(0);
    await picker.press("ArrowDown");                          // the recent one
    await expect(options.nth(1)).toHaveAttribute("aria-selected", "true");
    await picker.press("Enter");
    const done = page.getByRole("status");
    await expect(done).toHaveText(`Saved to ${name}.`);
    await expect(done.getByRole("link", { name })).toHaveAttribute("href", `/people/${pid}`);
    await expect(page.getByRole("link", { name: "All links" })).toHaveAttribute("href", "/links");
    const saved = await linkByUrl(request, url);
    expect(saved.people).toEqual([{ id: pid, name }]);
    expect(saved.title).toBe("A page title");

    // Typed by hand: Enter saves at once, as in the dialog.
    await page.getByRole("button", { name: "Add another" }).click();
    await expect(page.getByLabel("Address")).toHaveValue("");
    await expect(page.getByLabel("Address")).toBeFocused();
    await expect(page.getByLabel("Title")).toHaveValue("");
    await page.getByLabel("Address").fill(`https://${host}/typed`);
    await page.getByLabel("Address").press("Enter");
    await expect(page.getByRole("status")).toHaveText("Saved to Unsorted.");
    await page.getByRole("button", { name: "Add another" }).click();
    // Cancel, on a page of its own, goes to Links.
    await page.getByRole("button", { name: "Cancel" }).click();
    await expect(page).toHaveURL("/links");
    await expect(page.getByRole("heading", { level: 2, name: "Links", exact: true })).toBeVisible();
    await idle(page);
  } finally {
    await cleanUp(request, host, pid);
  }
});

test("/links/add: a click on No person saves to no one; one saved already says whose it is", async ({ page, request, pageErrors }) => {
  const stamp = Date.now();
  const host = `e2e-add-untied-${stamp}.example`;
  const name = `E2E add taken ${stamp}`;
  const pid = (await (await request.post("/api/people", { headers: H, data: { name } })).json()).person.id;
  // The server's answer to the address saved already: a 409, which the test is about.
  pageErrors.allow(/^api: POST \S+\/api\/links → 409$/);
  pageErrors.allow(/^console: .*status of 409 .*\/api\/links\)$/);
  try {
    await openAdd(page, { url: `https://${host}/untied` });
    await expect(page.getByLabel("Title")).toHaveValue("");
    await page.getByRole("option", { name: "No person (Unsorted)" }).click();
    const done = page.getByRole("status");
    await expect(done).toHaveText("Saved to Unsorted.");
    await expect(done.getByRole("link", { name: "Unsorted" })).toHaveAttribute("href", "/links?person=none");
    expect((await linkByUrl(request, `https://${host}/untied`)).people).toEqual([]);

    await request.post("/api/links", { headers: H, data: { url: `https://${host}/taken`, person: pid } });
    await openAdd(page, { url: `https://${host}/taken`, title: "Again" });
    const picker = page.getByRole("combobox", { name: "Person" });
    await picker.fill(name);                                  // typing chooses: Enter saves
    await picker.press("Enter");
    const alert = page.locator(".quick-add-taken");
    await expect(alert).toHaveText(`Already saved, tied to ${name}.`);
    await expect(page.getByRole("status")).toHaveCount(0);
    await alert.getByRole("link", { name }).click();
    await expect(page).toHaveURL(`/people/${pid}`);
    await idle(page);
  } finally {
    await cleanUp(request, host, pid);
  }
});

test("/links/add: an address that is not one web address is not filled in, and it says why", async ({ page }) => {
  for (const [bad, why] of [
    ["javascript:alert(1)", "it is not an http(s) address"],
    ["data:text/html,<b>x</b>", "it is not an http(s) address"],
    ["e2e.example/no-scheme", "it is not an http(s) address"],
    ["https://user:pw@e2e.example/x", "it has a user name or password in it"],
    ["https://e2e.example/a b", "it has a space, a backslash or a control character in it"],
    [`https://e2e.example/${"x".repeat(2100)}`, "it is longer than 2048 characters"],
  ]) {
    await openAdd(page, { url: bad, title: "<b>Bold</b> & more" });
    await expect(page.getByLabel("Address"), bad).toHaveValue("");
    await expect(page.getByLabel("Address"), bad).toBeFocused();
    await expect(page.locator(".links-add-refused")).toHaveText(`The page's address was not filled in: ${why}.`);
    // The title is text: shown as typed, never as markup.
    await expect(page.getByLabel("Title")).toHaveValue("<b>Bold</b> & more");
    await expect(page.locator(".links-add-page b")).toHaveCount(0);
  }
  await openAdd(page, { url: "https://e2e.example/long", title: "x".repeat(400) });
  await expect(page.getByLabel("Title")).toHaveValue("x".repeat(300));
  await expect(page.locator(".links-add-refused")).toHaveCount(0);
  // The address in the query is not read: only the fragment fills the form.
  await page.goto("about:blank");
  await page.goto("/links/add?url=https%3A%2F%2Fe2e.example%2Fq&title=Q");
  await expect(page.getByLabel("Address")).toHaveValue("");
  await expect(page.getByLabel("Title")).toHaveValue("");
});

test("/links/add: a link dropped beside the fields leaves the page as it is", async ({ page }) => {
  await openAdd(page, { url: "https://e2e.example/dropped-on", title: "Kept" });
  const drop = await page.evaluate(() => {
    const dt = new DataTransfer();
    dt.setData("text/uri-list", "https://e2e.example/elsewhere");
    const head = document.querySelector(".links-add-head");
    const over = new DragEvent("dragover", { bubbles: true, cancelable: true, dataTransfer: dt });
    const drop = new DragEvent("drop", { bubbles: true, cancelable: true, dataTransfer: dt });
    head.dispatchEvent(over);
    head.dispatchEvent(drop);
    return { over: over.defaultPrevented, drop: drop.defaultPrevented };
  });
  expect(drop).toEqual({ over: true, drop: true });
  await expect(page).toHaveURL(/\/links\/add#/);
  await expect(page.getByLabel("Title")).toHaveValue("Kept");
});

test("the bookmarklet opens /links/add in a popup that closes after the save; blocked, it opens in the tab", async ({ page, request }) => {
  const stamp = Date.now();
  await openPage(page, { name: "Links", path: "/links" });
  // Behind the head's More (#236): shown when asked for, hidden again by its ×.
  const strip = page.locator(".links-bookmarklet");
  await expect(strip).toHaveCount(0);
  await (await menuItem(page, page.locator(".page-head"), "More", "Bookmarklet…")).click();
  await strip.getByRole("button", { name: "Hide the bookmarklet" }).click();
  await expect(strip).toHaveCount(0);
  await (await menuItem(page, page.locator(".page-head"), "More", "Bookmarklet…")).click();
  const mark = page.getByRole("link", { name: "Save to FeedVault" });
  const origin = new URL(page.url()).origin;
  await expect(mark).toHaveAttribute("href", /^javascript:/);
  const href = await mark.getAttribute("href");
  expect(decodeURIComponent(href.slice("javascript:".length))).toContain(JSON.stringify(`${origin}/links/add`));
  await expect(page.locator(".links-bookmarklet")).toContainText("Drag it to your bookmarks bar to save any page you are on");
  // A click here runs nothing: it says how it is used.
  await mark.click();
  await expect(page.locator(".toast", { hasText: "Drag it to your bookmarks bar" })).toBeVisible();
  expect(page.context().pages()).toHaveLength(1);

  // The bookmark clicked on a page of this instance (no other site is
  // reached): its script, as a browser runs it, on that page.
  const here = `${origin}/links?bookmarklet=${stamp}`;
  const run = h => page.evaluate(code => (0, eval)(code), decodeURIComponent(h.slice("javascript:".length)));
  const title = "Bookmarklet & 100% #test";
  try {
    await page.goto(here);
    await page.evaluate(t => { document.title = t; }, title);
    const [popup] = await Promise.all([page.waitForEvent("popup"), run(href)]);
    await popup.waitForLoadState();
    const u = new URL(popup.url());
    const frag = new URLSearchParams(u.hash.slice(1));
    expect([u.pathname, u.search, frag.get("url"), frag.get("title")]).toEqual(["/links/add", "?popup=1", here, title]);
    await expect(popup.getByLabel("Address")).toHaveValue(here);
    await expect(popup.getByLabel("Title")).toHaveValue(title);
    await expect(popup.locator(".quick-add-hint")).toContainText("Esc close");
    const picker = popup.getByRole("combobox", { name: "Person" });
    await expect(picker).toBeFocused();

    // A second click while it is open: a window of its own, the first one keeps its typing.
    await popup.getByLabel("Notes").fill("typed in the first");
    const [second] = await Promise.all([page.waitForEvent("popup"), run(href)]);
    await second.waitForLoadState();
    await expect(second.getByLabel("Address")).toHaveValue(here);
    await expect(popup.getByLabel("Notes")).toHaveValue("typed in the first");
    await second.close();

    // An Enter as the window opens saves nothing; the arrow, then Enter, does.
    await picker.press("Enter");
    await expect(popup.getByRole("alert")).toContainText("Choose who it goes to first");
    expect(await linkByUrl(request, here)).toBeNull();
    const closed = popup.waitForEvent("close");
    await picker.press("ArrowDown");
    await picker.press("Enter");
    await expect(popup.getByRole("status")).toHaveText("Saved to Unsorted. Closing…");
    await closed;
    const saved = await linkByUrl(request, here);
    expect(saved).toMatchObject({ title, notes: "typed in the first", people: [] });

    // No window (a popup blocker): the same page, in this tab, ends on links.
    await request.delete(`/api/links/${saved.id}`, { headers: H });
    await page.evaluate(() => { window.open = () => null; });
    await Promise.all([page.waitForURL(/\/links\/add#/), run(href)]);
    expect(new URL(page.url()).search).toBe("");
    await expect(page.getByLabel("Address")).toHaveValue(here);
    await page.getByRole("option", { name: "No person (Unsorted)" }).click();
    await expect(page.getByRole("status")).toHaveText("Saved to Unsorted.");
    await expect(page.getByRole("button", { name: "Add another" })).toBeVisible();
    await idle(page);
  } finally {
    const left = await linkByUrl(request, here);
    if (left) await request.delete(`/api/links/${left.id}`, { headers: H });
  }
});

// #215: a band's account is the band's and each member's. Also link to…
// (its row's menu) adds a person and keeps the others; the edit form takes one off and adds one; a
// person's page shows the others, Remove takes it from them only.
test("Links: a link shared by two people, on both, each one removable alone", async ({ page, request }) => {
  const stamp = Date.now();
  const host = `e2e-shared-${stamp}.example`;
  const url = `https://${host}/account`;
  const [band, member] = [`E2E band ${stamp}`, `E2E member ${stamp}`];
  const made = async name => (await (await request.post("/api/people", { headers: H, data: { name } })).json()).person.id;
  const [bid, mid] = [await made(band), await made(member)];
  const people = async () => (await linkByUrl(request, url)).people.map(p => p.name);
  try {
    await request.post("/api/links", { headers: H, data: { url, title: "Shared account", person: bid } });
    await page.goto(`/links?q=${host}`);
    const row = page.locator(".link-list > li", { hasText: "Shared account" });
    await expect(row.locator(".link-person")).toHaveText([band]);
    await idle(page);

    // Also link to…: the member's too, the band's kept.
    await linkAct(page, row, "Also link to…");
    const dialog = page.getByRole("dialog", { name: "Also link 1 link to…" });
    const picker = dialog.getByRole("combobox", { name: "Person" });
    await picker.fill(member);
    await picker.press("Enter");
    await expect(dialog).toBeHidden();
    await expect(page.locator(".toast", { hasText: `1 link also linked to ${member}` })).toBeVisible();
    await expect(row.locator(".link-person")).toHaveText([band, member]);
    expect(await people()).toEqual([band, member]);
    // The person filter finds it under either of them.
    for (const pid of [bid, mid]) {
      const { links } = await (await request.get(`/api/links?person=${pid}`, { headers: H })).json();
      expect(links.map(l => l.url)).toEqual([url]);
    }

    // The edit form: a chip each; × takes the member off, the picker adds them back.
    await linkAct(page, row, "Edit");
    const edit = page.locator(".link-row.is-editing");
    await expect(edit.locator(".link-form-people .tag-chip-name")).toHaveText([band, member]);
    await edit.getByRole("button", { name: `Remove ${member}` }).click();
    await edit.getByRole("button", { name: "Save" }).click();
    await expect(edit).toHaveCount(0);
    expect(await people()).toEqual([band]);
    await linkAct(page, row, "Edit");
    const add = edit.getByRole("combobox", { name: "Add a person" });
    await add.fill(member);
    await add.press("Enter");
    await expect(edit.locator(".link-form-people .tag-chip-name")).toHaveText([band, member]);
    await edit.getByRole("button", { name: "Save" }).click();
    await expect(edit).toHaveCount(0);
    expect(await people()).toEqual([band, member]);

    // The member's page: the band beside it; Remove takes it from the member only, Undo gives it back.
    await page.goto(`/people/${mid}`);
    const theirs = page.locator(".person-links-section .link-row", { hasText: "Shared account" });
    await expect(theirs.locator(".link-person")).toHaveText([band]);
    await linkAct(page, theirs, "Remove from this person");
    const toast = page.locator(".toast", { hasText: `Shared account: no longer ${member}'s` });
    await expect(toast).toBeVisible();
    await expect(theirs).toHaveCount(0);
    expect(await people()).toEqual([band]);
    await toast.getByRole("button", { name: "Undo" }).click();
    await expect(theirs).toHaveCount(1);
    expect(await people()).toEqual([band, member]);

    // Delete on the band's page says the member loses it too.
    await page.goto(`/people/${bid}`);
    await linkAct(page, page.locator(".person-links-section .link-row", { hasText: "Shared account" }), "Delete");
    const confirm = page.getByRole("alertdialog");
    await expect(confirm).toContainText(`It is ${member}'s too`);
    await confirm.getByRole("button", { name: "Cancel" }).click();
    await expect(confirm).toBeHidden();
    await idle(page);
  } finally {
    await cleanUp(request, host, bid);
    await request.delete(`/api/people/${mid}`, { headers: H });
  }
});

/* ── Downloads and Sort ── */

async function downloadCount(request) {
  return (await (await request.get("/api/jobs", { headers: H })).json()).download_links;
}

// A download is a category of its own, apart from a link's people: moved
// there from Unsorted (it stays in the queue until assigned, and says "To
// download"), listed by the Downloads tab whoever's it is, never by All
// links. There a row's check marks it downloaded: it leaves To download
// with an Undo, and the tab counts what is still to do.
test("Downloads: moved from Unsorted, kept by an assign; marked downloaded with Undo; never in All links", async ({ page, request }) => {
  const stamp = Date.now();
  const host = `e2e-download-${stamp}.example`;
  const name = `E2E artist ${stamp}`;
  const pid = (await (await request.post("/api/people", { headers: H, data: { name } })).json()).person.id;
  const link = x => linkByUrl(request, `https://${host}/${x}`);
  try {
    await makeLinks(request, ["a", "b", "c"].map(x => `https://${host}/${x}`));
    const before = await downloadCount(request);
    await page.goto(`/links?person=none&q=${host}`);
    const rows = page.locator(".link-list > li");
    await expect(rows).toHaveCount(3);                      // newest first: c, b, a
    await idle(page);
    const tab = page.getByRole("group", { name: "Show", exact: true }).getByRole("button", { name: /^Downloads/ });
    const counted = n => (n ? `Downloads${n}` : "Downloads");

    // One row's menu: moved, it stays in Unsorted, says so, and the tab counts it.
    await linkAct(page, rows.nth(1), "Move to Downloads");
    await expect(page.locator(".toast", { hasText: `${host}/b: moved to Downloads` })).toBeVisible();
    await expect(rows).toHaveCount(3);
    await expect(rows.nth(1).locator(".link-dl-mark")).toHaveText("To download");
    await expect(rows.locator(".link-dl-mark")).toHaveCount(1);
    await expect(rows.nth(1).locator(".link-kind")).toHaveCount(0);    // not a social nor an other link any more
    await expect(tab).toHaveText(counted(before + 1));

    // The selection: the others moved too; they stay, selected, to be assigned next.
    const bar = await selectLinks(page);
    await rows.nth(0).getByRole("checkbox").click();
    await rows.nth(2).getByRole("checkbox").click();
    await bar.getByRole("button", { name: "Move to Downloads" }).click();
    await expect(page.locator(".toast", { hasText: "2 links moved to Downloads" })).toBeVisible();
    await expect(rows.locator(".link-dl-mark")).toHaveCount(3);
    await expect(bar.locator(".select-count")).toHaveText("2 selected");
    await expect(bar.getByRole("button", { name: "Move to Downloads" })).toBeDisabled();
    await expect(tab).toHaveText(counted(before + 3));
    await page.locator(".page-head .select-toggle").click();
    await expect(bar).toHaveCount(0);

    // Assigned, b leaves Unsorted and stays a download.
    await page.getByRole("button", { name: `Assign ${host}/b to a person` }).click();
    const picker = page.getByRole("combobox", { name: `Assign ${host}/b to` });
    await picker.fill(name);
    await picker.press("Enter");
    await expect(rows).toHaveCount(2);
    expect((await link("b")).download_at).not.toBeNull();

    // The tab: what is still to download, whoever's, in the address; no chip says what the tab does.
    await tab.click();
    await expect(page).toHaveURL(/\/links\?(?=.*download=todo)(?!.*person=)/);
    await expect(tab).toHaveAttribute("aria-pressed", "true");
    await expect(rows).toHaveCount(3);
    await expect(rows.nth(1).locator(".link-person")).toHaveText([name]);
    await expect(rows.locator(".link-dl-mark")).toHaveCount(0);
    // Status and Has a person are in Filters (#261), To download and Anyone by default.
    await openFilters(page);
    const filters = page.locator(".links-filters");
    const shown = filters.getByRole("combobox", { name: "Status", exact: true });
    const whose = filters.getByRole("combobox", { name: "Has a person", exact: true });
    await expect(shown).toHaveValue("todo");
    await whose.selectOption("any");
    await expect(page).toHaveURL(/person=any/);
    await expect(filters.locator(".filters-toggle .chip")).toHaveText("1");
    await expect(rows.locator(".link-row-title")).toHaveText([`${host}/b`]);
    await whose.selectOption("none");
    await expect(rows.locator(".link-row-title")).toHaveText([`${host}/c`, `${host}/a`]);
    await whose.selectOption("");
    await expect(page).not.toHaveURL(/person=/);
    await expect(rows).toHaveCount(3);

    // A row's check: downloaded, it leaves To download; focus goes on to the next one's check; Undo brings it back.
    await page.getByRole("button", { name: `Mark ${host}/c downloaded` }).click();
    await expect(rows).toHaveCount(2);
    const toast = page.locator(".toast", { hasText: `${host}/c: downloaded` });
    await expect(toast).toBeVisible();
    await expect(page.getByRole("button", { name: `Mark ${host}/b downloaded` })).toBeFocused();
    await expect(tab).toHaveText(counted(before + 2));
    expect(await link("c")).toMatchObject({ download_at: expect.any(Number), downloaded_at: expect.any(Number) });
    await toast.getByRole("button", { name: "Undo" }).click();
    await expect(rows).toHaveCount(3);
    await expect(tab).toHaveText(counted(before + 3));
    expect((await link("c")).downloaded_at).toBeNull();

    // Downloaded: its own list, dimmed, and the check takes it back.
    await page.getByRole("button", { name: `Mark ${host}/c downloaded` }).click();
    await expect(rows).toHaveCount(2);
    await shown.selectOption("done");
    await expect(page).toHaveURL(/download=done/);
    await expect(rows.locator(".link-row-title")).toHaveText([`${host}/c`]);
    await expect(rows.first()).toHaveClass(/is-downloaded/);
    await expect(rows.first().locator(".link-dl-mark")).toHaveText("Downloaded");
    await expect(page.getByRole("button", { name: `Mark ${host}/c to download` })).toHaveAttribute("aria-pressed", "true");
    await shown.selectOption("all");
    await expect(page).toHaveURL(/download=all/);
    await expect(rows).toHaveCount(3);

    // Not a download (a row's menu): it leaves Downloads, with an Undo.
    await linkAct(page, rows.nth(2), "Not a download");
    await expect(rows).toHaveCount(2);
    const out = page.locator(".toast", { hasText: `${host}/a: not a download any more` });
    await expect(out).toBeVisible();
    expect((await link("a")).download_at).toBeNull();
    await out.getByRole("button", { name: "Undo" }).click();
    await expect(rows).toHaveCount(3);

    // The selection: marked downloaded here (they stay in All); the rarer changes are in the bar's ⋯.
    await selectLinks(page);
    await bar.getByRole("button", { name: "Select all loaded (3)" }).click();
    await bar.getByRole("button", { name: "Mark downloaded" }).click();
    await expect(page.locator(".toast", { hasText: "2 links marked downloaded" })).toBeVisible();   // c was already
    await expect(rows.locator(".link-dl-mark.is-done")).toHaveCount(3);
    await expect(tab).toHaveText(counted(before));
    const more = await openMenu(page, bar, "More for the selection");
    await expect(more.getByRole("menuitem")).toHaveText(["Also link to…", "Move to Downloads", "Mark to download", "Not a download"]);
    await more.getByRole("menuitem", { name: "Not a download" }).click();
    await expect(rows).toHaveCount(0);
    await expect(page.locator(".card .empty")).toHaveText("No link matches.");
    const cleared = page.locator(".toast", { hasText: "3 links moved out of Downloads" });
    await expect(cleared).toBeVisible();
    await cleared.getByRole("button", { name: "Undo" }).click();
    await expect(rows).toHaveCount(3);
    expect(await link("b")).toMatchObject({ download_at: expect.any(Number), downloaded_at: expect.any(Number) });

    // All links never lists a download.
    await page.goto(`/links?q=${host}`);
    await expect(page.locator(".card .empty")).toHaveText("No link matches.");
    await idle(page);
  } finally {
    await cleanUp(request, host, pid);
  }
});

// A link is added as a download with the form's Download box, ticked
// already in the Downloads tab. A creator's downloads are a block of their
// own under their Links (socials and others only), behind To download |
// Downloaded; every row copies its address.
test("Downloads: added with the Download box; a creator's Downloads block, apart from their Links", async ({ page, request }) => {
  const stamp = Date.now();
  const host = `e2e-dl-creator-${stamp}.example`;
  const social = `https://www.patreon.com/e2e-dl-${stamp}`;
  const name = `E2E downloader ${stamp}`;
  const pid = (await (await request.post("/api/people", { headers: H, data: { name } })).json()).person.id;
  try {
    await request.post("/api/links", { headers: H, data: { url: social, person: pid } });
    await stubClipboardWrites(page);
    await page.goto("/links?download=todo");
    await expect(page.getByRole("group", { name: "Show", exact: true }).getByRole("button", { name: /^Downloads/ }))
      .toHaveAttribute("aria-pressed", "true");
    await idle(page);

    // To no one: saved to Downloads, and listed at once.
    let add = await openLinksAdd(page);
    await expect(add.getByRole("checkbox", { name: "Download" })).toBeChecked();
    await expect(add.getByRole("button", { name: "Save to Downloads" })).toBeVisible();
    await add.getByLabel("Address").fill(`https://${host}/one`);
    await add.getByLabel("Address").press("Enter");
    await expect(add).toBeHidden();
    const saved = page.locator(".toast", { hasText: "Link saved to Downloads" });
    await expect(saved.getByRole("link", { name: "Show" })).toHaveAttribute("href", "/links?download=todo");
    await expect(page.locator(`.link-row a[href="https://${host}/one"]`)).toHaveCount(1);
    expect(await linkByUrl(request, `https://${host}/one`)).toMatchObject({ download_at: expect.any(Number), downloaded_at: null, people: [] });

    // To a creator: theirs, and a download.
    add = await openLinksAdd(page);
    await add.getByLabel("Address").fill(`https://${host}/two`);
    await add.getByLabel("Title").fill("Second set");
    const picker = add.getByRole("combobox", { name: "Person" });
    await picker.fill(name);
    await picker.press("Enter");
    await expect(add).toBeHidden();
    await expect(page.locator(".toast", { hasText: `Download saved to ${name}` })).toBeVisible();

    // Their page: Links has the social only; Downloads, right after, the download.
    await page.goto(`/people/${pid}`);
    const links = page.locator(".person-links-section");
    const downloads = page.locator(".person-downloads-section");
    await expect(links.locator(".link-row-title")).toHaveText(["patreon.com"]);
    await expect(links.locator(".link-group-title")).toHaveText(["Socials"]);
    const rows = downloads.locator(".link-row");
    await expect(rows.locator(".link-row-title")).toHaveText(["Second set"]);
    const states = downloads.getByRole("group", { name: "Show downloads" });
    await expect(states.getByRole("button")).toHaveText(["To download1", "Downloaded0"]);
    await idle(page);

    // Copy on a row, Copy URLs for what is to download.
    await downloads.getByRole("button", { name: "Copy the address of Second set" }).click();
    await expect(page.locator(".toast", { hasText: /^Copied$/ })).toBeVisible();
    expect((await copied(page)).at(-1)).toBe(`https://${host}/two`);
    await downloads.getByRole("button", { name: "Copy URLs" }).click();
    await expect(page.locator(".toast", { hasText: "Copied 1 link" })).toBeVisible();

    // The social, moved to Downloads from its menu: out of Links; back with Not a download.
    await linkAct(page, links.locator(".link-row"), "Move to Downloads");
    await expect(page.locator(".toast", { hasText: "patreon.com: moved to Downloads" })).toBeVisible();
    await expect(links.locator(".link-row")).toHaveCount(0);
    await expect(rows).toHaveCount(2);
    await linkAct(page, rows.filter({ hasText: "patreon.com" }), "Not a download");
    await expect(links.locator(".link-row-title")).toHaveText(["patreon.com"]);
    await expect(rows).toHaveCount(1);

    // The check: downloaded, it moves to the other list; Undo brings it back.
    await downloads.getByRole("button", { name: "Mark Second set downloaded" }).click();
    const done = page.locator(".toast", { hasText: "Second set: downloaded" });
    await expect(done).toBeVisible();
    await expect(downloads.locator(".empty")).toHaveText("Nothing left to download.");
    await expect(states.getByRole("button")).toHaveText(["To download0", "Downloaded1"]);
    await expect(downloads.getByRole("button", { name: "Copy URLs" })).toHaveCount(0);
    await states.getByRole("button", { name: /^Downloaded/ }).click();
    await expect(rows).toHaveClass(/is-downloaded/);
    await expect(rows.locator(".link-dl-mark")).toHaveText("Downloaded");
    await done.getByRole("button", { name: "Undo" }).click();
    await expect(downloads.locator(".empty")).toHaveText("Nothing downloaded yet.");
    await states.getByRole("button", { name: /^To download/ }).click();
    await expect(rows).toHaveCount(1);

    // Their folded Add link: unticked here; ticked, the link goes to their Downloads.
    const form = await openAddLink(page);
    const box = form.getByRole("checkbox", { name: "Download" });
    await expect(box).not.toBeChecked();
    await form.getByLabel("Address").fill(`https://${host}/three`);
    await form.getByLabel("Title").fill("Third set");
    await box.check();
    await form.getByRole("button", { name: "Add link" }).click();
    await expect(page.locator(".toast", { hasText: "Link added to Downloads." })).toBeVisible();
    await expect(rows.locator(".link-row-title")).toHaveText(["Second set", "Third set"]);
    await expect(links.locator(".link-row")).toHaveCount(1);
    await idle(page);
  } finally {
    await cleanUp(request, host, pid);
    const left = await linkByUrl(request, social);
    if (left) await request.delete(`/api/links/${left.id}`, { headers: H });
  }
});

// Sort, in the address: by site, A to Z, a heading per site with its count
// (rows of the windowed list), the newest first in each; a shift range
// runs over the headings, links only; Clear filters keeps the sort.
test("Links: sort by site shows a heading per site; oldest first; the sort stays in the address", async ({ page, request }) => {
  const stamp = Date.now();
  const tag = `sort-${stamp}`;
  const [a, b] = [`a-${tag}.example`, `b-${tag}.example`];
  try {
    await makeLinks(request, [`https://${b}/1`, `https://${a}/1`, `https://${b}/2`]);
    await page.goto(`/links?q=${tag}`);
    const titles = page.locator(".link-list .link-row-title");
    await expect(titles).toHaveText([`${b}/2`, `${a}/1`, `${b}/1`]);
    await expect(page.locator(".link-site-head")).toHaveCount(0);
    await idle(page);

    const sort = page.locator(".links-filters").getByLabel(/^Sort/);
    await sort.selectOption("site");
    await expect(page).toHaveURL(/[?&]sort=site(&|$)/);
    const heads = page.locator(".link-list > .link-site-head");
    await expect(heads.locator(".link-site-name")).toHaveText([a, b]);
    await expect(heads.locator(".link-site-count")).toHaveText(["1 link", "2 links"]);
    await expect(titles).toHaveText([`${a}/1`, `${b}/2`, `${b}/1`]);
    await expect(page.locator(".link-list > li").nth(0)).toHaveClass(/link-site-head/);
    await expect(page.locator(".link-list > li").nth(2)).toHaveClass(/link-site-head/);

    // A shift range from a's link to b's last: three links, no heading in it.
    const rows = page.locator(".link-list > .link-row");
    const bar = await selectLinks(page);
    await rows.nth(0).getByRole("checkbox").click();
    await rows.nth(2).getByRole("checkbox").click({ modifiers: ["Shift"] });
    await expect(bar.locator(".select-count")).toHaveText("3 selected");
    await bar.getByRole("button", { name: "Clear", exact: true }).click();

    await page.reload();
    await expect(heads.locator(".link-site-name")).toHaveText([a, b]);
    await expect(sort).toHaveValue("site");

    await sort.selectOption("oldest");
    await expect(page).toHaveURL(/[?&]sort=oldest(&|$)/);
    await expect(titles).toHaveText([`${b}/1`, `${a}/1`, `${b}/2`]);
    await expect(heads).toHaveCount(0);

    await sort.selectOption("newest");
    await expect(page).not.toHaveURL(/sort=/);
    await expect(titles).toHaveText([`${b}/2`, `${a}/1`, `${b}/1`]);

    // Clear filters drops the search, not the sort.
    await sort.selectOption("site");
    await page.getByRole("button", { name: "Clear filters" }).click();
    await expect(page).toHaveURL(/\/links\?sort=site$/);
    await expect(heads.first()).toBeVisible();
    await idle(page);
  } finally {
    await cleanUp(request, tag, null);
  }
});

// Where each of ``loc``'s elements is on the page.
const boxes = loc => loc.evaluateAll(els => els.map(e => {
  const r = e.getBoundingClientRect();
  return { x: Math.round(r.x), y: Math.round(r.y), width: Math.round(r.width), height: Math.round(r.height), right: Math.round(r.right) };
}));

// The list is a grid of cards: three to a line at 1440, each a card wide
// however few there are; a site's heading and the form of a link being
// edited take the whole line. A card's address is short (its title has the
// whole one), and Copy, always in sight, copies the whole one.
test("Links: cards sit three to a line; a heading and an edited link take the whole line; Copy gives the whole address", async ({ page, request }) => {
  const stamp = Date.now();
  const tag = `grid-${stamp}`;
  const [a, b] = [`a-${tag}.example`, `b-${tag}.example`];
  const long = `https://www.${b}/some/path?x=1`;
  await stubClipboardWrites(page);
  try {
    for (const [url, title] of [[`https://${a}/1`, "Card A1"], [`https://${a}/2`, "Card A2"], [`https://${b}/1`, "Card B1"],
      [`https://${b}/2`, "Card B2"], [long, "Card B3"]]) {
      // One has notes over several lines: one line of them under its address (#295).
      const notes = title === "Card A2" ? "A note.\nIts second line, long enough to be cut short where the card ends, and then some more." : undefined;
      expect((await request.post("/api/links", { headers: H, data: { url, title, notes } })).ok()).toBe(true);
    }
    await page.goto(`/links?q=${tag}`);
    const list = page.locator(".link-list");
    const cards = list.locator("> .link-row");
    await expect(cards.locator(".link-row-title")).toHaveText(["Card B3", "Card B2", "Card B1", "Card A2", "Card A1"]);
    await idle(page);
    const [whole] = await boxes(list);
    let at = await boxes(cards);
    // Three on the first line, left to right in the list's order; the fourth starts the next, under the first.
    expect(at.slice(0, 3).map(c => c.y)).toEqual([at[0].y, at[0].y, at[0].y]);
    expect(at[0].x).toBe(whole.x);
    expect(at[1].x).toBeGreaterThan(at[0].right);
    expect(at[2].x).toBeGreaterThan(at[1].right);
    expect(at[2].right).toBeLessThanOrEqual(whole.right);
    expect(at[3].y).toBeGreaterThan(at[0].y);
    expect(at[3].x).toBe(at[0].x);
    expect(at[4].y).toBe(at[3].y);
    for (const c of at) expect(c.width).toBeLessThanOrEqual(560);
    // Every card is as wide; the cards of a line as tall, whatever they hold:
    // notes (Card A2) add one line, cut short, to their card and its line's others.
    for (const c of at) expect(c.width).toBe(at[0].width);
    expect(at.slice(1, 3).map(c => c.height)).toEqual([at[0].height, at[0].height]);
    expect(at[4].height).toBe(at[3].height);
    expect(at[3].height).toBeGreaterThan(at[0].height);
    expect(at[3].height - at[0].height).toBeLessThan(30);
    const noted = cards.filter({ hasText: "Card A2" }).locator(".link-notes");
    await expect(noted).toHaveAttribute("title", /^A note\.\nIts second line/);
    const [n] = await boxes(noted);
    const [u] = await boxes(cards.filter({ hasText: "Card A2" }).locator(".link-url"));
    expect(n.y).toBeGreaterThanOrEqual(u.y + u.height - 1);              // under the address, not in the foot
    expect(n.height, "one line").toBeLessThan(30);

    // The address: short, the whole one in its title; Copy (in sight with
    // the pointer away) copies the whole one.
    const card = cards.filter({ hasText: "Card B3" });
    await expect(card.locator(".link-url")).toHaveText(`${b}/some/path?x=1`);
    await expect(card.locator(".link-url")).toHaveAttribute("title", long);
    await page.mouse.move(2, 2);
    const copy = card.getByRole("button", { name: "Copy the address of Card B3" });
    await expect(copy).toBeVisible();
    expect(await copy.evaluate(e => getComputedStyle(e).opacity)).toBe("1");
    await copy.click();
    expect(await copied(page)).toEqual([long]);

    // Edited: its form takes the whole line; the cards before and after keep theirs.
    await linkAct(page, cards.filter({ hasText: "Card B2" }), "Edit");
    const editing = list.locator("> .link-row.is-editing");
    await expect(editing.getByLabel("Address")).toHaveValue(`https://${b}/2`);
    const [form] = await boxes(editing);
    expect([form.x, form.width]).toEqual([whole.x, whole.width]);
    at = await boxes(list.locator("> .link-row:not(.is-editing)"));
    expect(at[0].y).toBeLessThan(form.y);                          // Card B3, alone on the line before
    expect(at.slice(1).map(c => c.y)).toEqual([at[1].y, at[1].y, at[1].y]);
    expect(at[1].y).toBeGreaterThan(form.y);
    expect(at[1].x).toBe(whole.x);
    for (const c of at) expect(c.width).toBeLessThanOrEqual(560);
    await editing.getByRole("button", { name: "Cancel" }).click();
    await expect(editing).toHaveCount(0);

    // One link alone is still a card wide, not the list's width.
    await page.goto(`/links?q=${encodeURIComponent(`www.${b}`)}`);
    await expect(cards).toHaveCount(1);
    const [alone] = await boxes(cards);
    expect(alone.x).toBe(whole.x);
    expect(alone.width).toBeLessThanOrEqual(560);

    // By site: each heading takes the whole line, its site's cards on the lines under it.
    await page.goto(`/links?q=${tag}&sort=site`);
    const heads = list.locator("> .link-site-head");
    await expect(heads.locator(".link-site-name")).toHaveText([a, b]);
    await idle(page);
    const lines = await boxes(heads);
    for (const h of lines) expect([h.x, h.width]).toEqual([whole.x, whole.width]);
    at = await boxes(cards);
    expect(at.slice(0, 2).map(c => c.y)).toEqual([at[0].y, at[0].y]);            // a's two
    expect(at[0].y).toBeGreaterThan(lines[0].y);
    expect(at[0].y).toBeLessThan(lines[1].y);
    expect(at.slice(2).map(c => c.y)).toEqual([at[2].y, at[2].y, at[2].y]);      // b's three
    expect(at[2].y).toBeGreaterThan(lines[1].y);
    expect(at[2].x).toBe(whole.x);
    await idle(page);
  } finally {
    await cleanUp(request, tag, null);
  }
});
