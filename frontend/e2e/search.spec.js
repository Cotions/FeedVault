// Desktop, 1440x900: the header's search box searches the page it is on
// (lib/search.js). On Creators it stays there, narrows the cards and lists
// the links that match under them; elsewhere, a person's page included, it
// opens the Feed.
import { test, expect, openPage, idle } from "./fixtures.js";

const H = { "X-FeedVault": "1" };

// An account of the demo linked to no one, and a person and a link of the
// test's own around its handle: one search finds all three.
async function setUp(request, stamp) {
  const authors = await (await request.get("/api/authors", { headers: H })).json();
  const a = authors.find(x => !x.person && x.id != null && x.handle && x.handle.length >= 4);
  expect(a, "the demo has an account linked to no one").toBeTruthy();
  const made = await (await request.post("/api/people", {
    headers: H, data: { name: `Search ${a.handle} ${stamp}` },
  })).json();
  expect(made.ok).toBe(true);
  const link = await (await request.post("/api/links", {
    headers: H, data: { url: `https://e2e-search-${stamp}.example/${a.handle}`, title: `Search ${a.handle} ${stamp}`, person: made.person.id },
  })).json();
  expect(link.ok).toBe(true);
  return { account: a, person: made.person, link: link.link };
}

async function cleanUp(request, { person, link }) {
  await request.delete(`/api/links/${link.id}`, { headers: H });
  await request.delete(`/api/people/${person.id}`, { headers: H });
}

test("Creators: the header search is the page's one search; it narrows the cards, the links that match under them", async ({ page, request }) => {
  const stamp = Date.now();
  const made = await setUp(request, stamp);
  try {
    await openPage(page, { name: "Creators", path: "/creators" });
    const box = page.locator("input.header-search");
    await expect(box).toHaveAttribute("placeholder", "Search creators, accounts, links…");
    await expect(box).toHaveAccessibleName("Search creators, accounts and links");
    // One search box on the page (#235): no filter box of its own.
    await expect(page.locator(".page-head input")).toHaveCount(0);

    // "/" jumps to it, as on every page.
    await page.keyboard.press("/");
    await expect(box).toBeFocused();
    await page.keyboard.type(made.account.handle);
    await expect(page).toHaveURL(`/creators?q=${encodeURIComponent(made.account.handle)}`);
    // The cards it matches, as cards (their ⋯ menus and Select with them).
    const personCard = page.locator(".person-card", { hasText: made.person.name });
    const accountCard = page.locator(".creator-card:not(.person-card)", { has: page.getByRole("button", { name: `More for @${made.account.handle}`, exact: true }) });
    await expect(personCard).toHaveCount(1);
    await expect(accountCard).toHaveCount(1);
    await expect(page.getByRole("button", { name: "Select", exact: true })).toBeVisible();
    // The links that match, under them: the link opens its site; its person is one click away.
    const links = page.getByRole("region", { name: "Links", exact: true });
    const row = links.locator(".link-row", { has: page.locator(`a[href="${made.link.url}"]`) });
    await expect(row.locator("a.link-row-title")).toHaveAttribute("href", made.link.url);
    await expect(row.locator("a.link-person")).toHaveAttribute("href", `/people/${made.person.id}`);
    // Not the Sources fold while it searches.
    await expect(page.getByRole("region", { name: "Sources" })).toBeHidden();

    // A reload keeps it; one word only the person and link have narrows it.
    await page.reload();
    await expect(box).toHaveValue(made.account.handle);
    await box.fill(`${made.account.handle} ${stamp}`);
    await expect(page).toHaveURL(`/creators?${new URLSearchParams({ q: `${made.account.handle} ${stamp}` })}`);
    await expect(accountCard).toHaveCount(0);
    await expect(personCard).toHaveCount(1);
    await expect(row).toBeVisible();

    // Nothing at all: one line says so.
    await box.fill(`zz-nothing-${stamp}`);
    await expect(page.locator(".creator-search-empty")).toContainText("Nothing matches");

    // A creator clicked through, then Back: the search is there again.
    await box.fill(`${made.account.handle} ${stamp}`);
    await personCard.locator("a.creator-main").click();
    await expect(page).toHaveURL(`/people/${made.person.id}`);
    await expect(box).toHaveValue("");
    await page.goBack();
    await expect(box).toHaveValue(`${made.account.handle} ${stamp}`);
    await expect(personCard).toHaveCount(1);

    // Esc drops the search: the page as it was.
    await box.focus();
    await page.keyboard.press("Escape");
    await expect(box).toHaveValue("");
    await expect(page).toHaveURL("/creators");
    await expect(links).toHaveCount(0);
    await expect(page.getByRole("region", { name: "Sources" })).toBeVisible();
    await idle(page);
  } finally {
    await cleanUp(request, made);
  }
});

test("a person's page: the header search reads and searches as everywhere else, in the Feed", async ({ page, request }) => {
  const stamp = Date.now();
  const made = await setUp(request, stamp);
  try {
    await page.goto(`/people/${made.person.id}`);
    await expect(page.getByRole("heading", { level: 2, name: made.person.name })).toBeVisible();
    const box = page.locator("input.header-search");
    await expect(box).toHaveAttribute("placeholder", "Search all posts…");
    await expect(box).toHaveAccessibleName("Search all posts (opens the Feed)");
    await box.fill(`e2e-search-${stamp}`);
    await expect(page).toHaveURL(`/?q=e2e-search-${stamp}`);
    await idle(page);
  } finally {
    await cleanUp(request, made);
  }
});

test("elsewhere the header search still opens the Feed", async ({ page }) => {
  await openPage(page, { name: "Tags", path: "/tags" });
  // #262: the box says where the search goes before you type.
  const box = page.getByRole("textbox", { name: "Search all posts (opens the Feed)" });
  await expect(box).toHaveAttribute("placeholder", "Search all posts…");
  await box.fill("a");
  await expect(page).toHaveURL("/?q=a");
  await idle(page);
});

// #263: a Feed search that names a person or an account offers their
// pages above the posts.
test("Feed: a search that names a person or an account offers them above the posts", async ({ page, request }) => {
  const stamp = Date.now();
  const made = await setUp(request, stamp);
  try {
    await page.goto(`/?q=${encodeURIComponent(made.account.handle)}`);
    const hits = page.getByRole("navigation", { name: "People and accounts matching the search" });
    await expect(hits.getByRole("link", { name: made.person.name })).toHaveAttribute("href", `/people/${made.person.id}`);
    const account = hits.getByRole("button", { name: new RegExp(`^@${made.account.handle.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")} `) });
    await expect(account.first()).toBeVisible();
    await account.first().click();
    await expect(page).toHaveURL(new RegExp(`author=${encodeURIComponent(made.account.id)}`));
    await expect(hits).toHaveCount(0);
    await idle(page);
  } finally {
    await cleanUp(request, made);
  }
});
