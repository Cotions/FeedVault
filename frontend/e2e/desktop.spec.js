// Desktop, 1440x900: every page loads clean, the Feed shows posts, Review
// decides from the keyboard, and a person's link-in-bio import (faked).
import { test, expect, PAGES, openPage, keepTrashUndo, reviewLeft, stressData, idle, fakeBioImport, BIO_ACCOUNTS,
  openBioImport, menuItem, openFilters, openFold, openMenu, fakeVideoLengths, pickPreset } from "./fixtures.js";

test.describe("every page in the nav loads, no console error, no failed /api request", () => {
  for (const p of PAGES) {
    test(p.name, async ({ page }) => {
      await openPage(page, p);
    });
  }
});

test("the Feed shows posts", async ({ page }) => {
  await openPage(page, PAGES[0]);
  await expect(page.locator(".page-count").first()).toHaveText(/^[1-9][\d,]* posts?$/);
  await expect(page.locator("article.post-card").first()).toBeVisible();
  expect(await page.locator("article.post-card").count()).toBeGreaterThan(1);
});

// A video's length (media_hash.duration, faked: no ffprobe here) in the
// corner of its card's cover, inside it and clear of the other badges, and
// on its post page.
test("Feed: a video card shows its length, and so does its post", async ({ page }) => {
  await fakeVideoLengths(page);
  await page.goto("/?kind=video");
  const card = page.locator("article.post-card").filter({ has: page.locator(".post-length-badge") }).first();
  const badge = card.locator(".post-length-badge");
  await expect(badge).toHaveText(/^(\d+:)?\d{1,2}:\d\d$/);
  const [b, cover] = [await badge.boundingBox(), await card.locator(".post-cover").boundingBox()];
  expect(b.x + b.width).toBeLessThanOrEqual(cover.x + cover.width);
  expect(b.y + b.height).toBeLessThanOrEqual(cover.y + cover.height);
  for (const other of await card.locator(".post-count-badge, .missing-badge, .post-play").all()) {
    const o = await other.boundingBox();
    const apart = b.x >= o.x + o.width || o.x >= b.x + b.width || b.y >= o.y + o.height || o.y >= b.y + b.height;
    expect(apart, "the length badge overlaps another badge").toBe(true);
  }
  const length = await badge.textContent();
  await card.locator(".post-cover").click();
  await expect(page.locator(".post-length dd")).toHaveText(length);
  await idle(page);
});

// #238: a creator's feed. The creator is the page's scope, not a filter:
// the cards leave out the @handle the title has, Filters does not count
// it, "clear filters" keeps it, and "All posts" leaves it.
test("Feed: a creator's feed keeps its creator through clear filters", async ({ page }) => {
  const S = stressData();
  const scope = new URLSearchParams({ platform: S.post.platform, author: S.author.id });
  await page.goto(`/?${scope}`);
  await expect(page.locator("article.post-card").first()).toBeVisible();
  await expect(page.locator("article.post-card .post-author")).toHaveCount(0);
  const toggle = page.locator(".filters-toggle");
  await expect(toggle.locator(".chip")).toHaveCount(0);
  await expect(page.getByRole("button", { name: /Clear filters/ })).toHaveCount(0);
  await page.goto(`/?${scope}&review=unreviewed`);
  await expect(toggle.locator(".chip")).toHaveText("1");
  await page.getByRole("button", { name: /Clear filters/ }).click();
  await expect(page).toHaveURL(`/?${scope}`);
  await page.locator(".page-head").getByRole("link", { name: "All posts" }).click();
  await expect(page).toHaveURL("/");
  await expect(page.locator("article.post-card .post-author").first()).toBeVisible();
  await idle(page);
});

// QA pass 3: Back from a post opened far down the Feed came back at the
// top: the position was applied before the posts had loaded again.
test("Feed: Back from a post returns to where the Feed was scrolled", async ({ page }) => {
  await openPage(page, PAGES[0]);
  const cards = page.locator("a.post-cover");
  expect(await cards.count()).toBeGreaterThan(14);
  const card = cards.nth(14);
  const href = await card.getAttribute("href");
  await card.scrollIntoViewIfNeeded();
  const before = await page.evaluate(() => window.scrollY);
  expect(before).toBeGreaterThan(1000);
  await card.click();
  await expect(page).toHaveURL(/\/p\//);
  await idle(page);
  await page.goBack();
  await expect(page.locator("article.post-card").first()).toBeVisible();
  await expect.poll(() => page.evaluate(() => window.scrollY)).toBeGreaterThan(before - 50);
  // Not to the pixel: the next page of posts comes in once the position is
  // back, the columns fill again and the browser's scroll anchoring may
  // follow a card of another column (60px further, in CI). Where the Feed
  // was is the card that was opened, on screen again.
  await idle(page);
  await expect(page.locator(`a.post-cover[href="${href}"]`)).toBeInViewport();
});

// #149: Back from a post opened from the keyboard left focus on <body>, so
// the next Tab started from the header. The card that was opened has it.
test("Feed: Back from a post focuses the card that was opened", async ({ page }) => {
  await openPage(page, PAGES[0]);
  const cards = page.locator("a.post-cover");
  expect(await cards.count()).toBeGreaterThan(14);
  const card = cards.nth(14);
  const href = await card.getAttribute("href");
  await card.focus();
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(/\/p\//);
  await idle(page);
  await page.goBack();
  const again = page.locator(`a.post-cover[href="${href}"]`);
  await expect(again).toBeFocused();
  await expect(again).toBeInViewport();
  // The next Tab goes on from there, not from the header.
  await page.keyboard.press("Tab");
  expect(await page.evaluate(() => !!document.activeElement.closest(".masonry"))).toBe(true);
  await idle(page);
});

test("Review: K keeps, D trashes, Z undoes", async ({ page }) => {
  await openPage(page, { name: "Review", path: "/review" });
  await keepTrashUndo(page, {
    keep: () => page.keyboard.press("k"),
    trash: () => page.keyboard.press("d"),
    undo: () => page.keyboard.press("z"),
  });
});

// "Trash this item" came and went with the number of items, and Keep and
// Trash post moved under the pointer from one post to the next.
test("Review: Keep and Trash post stay put from a single item to an album", async ({ page }) => {
  await openPage(page, { name: "Review", path: "/review" });
  const bar = page.locator(".review-actions");
  const item = bar.getByRole("button", { name: /^Trash this item/ });
  const seen = new Map();
  for (let i = 0; i < 40 && seen.size < 2; i++) {
    const album = await page.locator(".review-stage .carousel-dot, .review-stage .carousel-arrow").count() > 0;
    // A single item has nothing to trash apart from the post: the button is
    // hidden then, and only an album shows it.
    if (album) { await expect(item).toBeVisible(); await expect(item).toBeEnabled(); }
    else await expect(item).toBeHidden();
    if (!seen.has(album)) {
      seen.set(album, await Promise.all(["Keep", "Trash post"].map(async n =>
        Math.round((await bar.getByRole("button", { name: new RegExp(`^${n}`) }).boundingBox()).y))));
    }
    await page.keyboard.press("ArrowDown");
    await idle(page);
  }
  expect([...seen.keys()].sort()).toEqual([false, true]);
  expect(seen.get(true)).toEqual(seen.get(false));
});

// QA pass 4: Enter on a focused link (the author, a hashtag, "Open post
// page") kept the post and moved on, instead of following the link.
test("Review: Enter on a focused link follows it and decides nothing", async ({ page }) => {
  const decisions = [];
  page.on("request", r => { if (r.method() === "POST" && new URL(r.url()).pathname === "/api/review") decisions.push(r.postData()); });
  await openPage(page, { name: "Review", path: "/review" });
  await expect(page.locator(".review-session")).toHaveText("0 kept · 0 trashed");
  const open = page.locator(".review-open");
  const href = await open.getAttribute("href");
  await open.focus();
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(new RegExp(`${href.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}$`));
  await idle(page);
  expect(decisions).toEqual([]);
});

// #159: the shortcuts dialog keeps Tab inside it, and gives focus back to
// its button when it closes, from the keyboard or the mouse.
test("Review: the shortcuts dialog holds focus and gives it back", async ({ page }) => {
  await openPage(page, { name: "Review", path: "/review" });
  const dialog = page.getByRole("dialog", { name: "Keyboard shortcuts" });
  const button = page.locator(".review-actions").getByRole("button", { name: "Keyboard shortcuts" });
  const inDialog = () => page.evaluate(() => !!document.activeElement?.closest(".review-help"));

  await page.keyboard.press("?");
  await expect(dialog).toBeVisible();
  await expect(dialog.getByRole("button", { name: "Close" })).toBeFocused();
  for (const key of ["Tab", "Tab", "Shift+Tab", "Shift+Tab", "Shift+Tab"]) {
    await page.keyboard.press(key);
    expect(await inDialog(), `after ${key}`).toBe(true);
  }
  await page.keyboard.press("Escape");
  await expect(dialog).toHaveCount(0);
  await expect(button).toBeFocused();

  // Focus on <body> (a click elsewhere) when it opens: Tab still lands in it.
  await page.evaluate(() => document.activeElement?.blur());
  await page.keyboard.press("?");
  await expect(dialog).toBeVisible();
  await page.evaluate(() => document.activeElement?.blur());
  await page.keyboard.press("Tab");
  expect(await inDialog()).toBe(true);
  await page.keyboard.press("Escape");
  await expect(button).toBeFocused();

  await button.click();
  await expect(dialog).toBeVisible();
  await dialog.getByRole("button", { name: "Close" }).click();
  await expect(dialog).toHaveCount(0);
  await expect(button).toBeFocused();
  await expect(page.locator(".review-session")).toHaveText("0 kept · 0 trashed");
});

// Re-review (again=1): a creator's posts again, kept ones too. A post kept
// before says so; K moves on and leaves it kept, and so does its undo (no
// call clears it); D trashes as ever. The usual Review still leaves kept
// posts out. Each post's decision is put back as it was after.
test("Review: re-review goes through a creator's kept posts too and leaves them kept", async ({ page, request }) => {
  const S = stressData();
  const authors = await (await request.get("/api/authors", { headers: H })).json();
  const a = authors.find(x => x.count >= 3 && x.count <= 20 && x.id != null && !(x.platform === S.post.platform && x.id === S.author.id));
  expect(a, "a creator with 3 to 20 posts").toBeTruthy();
  const scope = new URLSearchParams({ platform: a.platform, author: a.id });
  const list = async (review = "") => (await (await request.get(
    `/api/posts?${scope}&sort=posted&limit=200${review ? `&review=${review}` : ""}`, { headers: H })).json()).posts;
  const decide = (posts, decision) => posts.length && request.post("/api/review", { headers: H, data: { posts, decision } });
  const decisionOf = async p => (await list()).find(x => x.id === p.id)?.decision ?? null;
  const href = p => `/p/${encodeURIComponent(p.platform)}/${encodeURIComponent(p.post_id)}`;
  const posts = await list();
  expect(posts.length).toBeGreaterThanOrEqual(3);
  const was = posts.filter(p => p.decision === "keep").map(p => p.id);
  const [p0, p1, p2] = posts;
  const sent = [];
  page.on("request", r => { if (r.method() === "POST" && new URL(r.url()).pathname === "/api/review") sent.push(r.postDataJSON()); });
  const open = page.locator(".review-open");
  const kept = page.locator(".review-meta .review-kept");
  const session = page.locator(".review-session");
  try {
    // Every post kept: the usual Review has nothing left, and offers the re-review.
    await decide(posts.map(p => p.id), "keep");
    await page.goto(`/review?${scope}`);
    await expect(page.getByRole("heading", { level: 3, name: "Nothing left to review in this scope" })).toBeVisible();
    await page.getByRole("link", { name: "Re-review all posts, kept too" }).click();
    await expect(page).toHaveURL(`/review?${scope}&again=1`);
    await expect(page.getByRole("heading", { level: 2, name: "Re-review" })).toBeVisible();
    await openFilters(page);
    await expect(page.getByRole("combobox", { name: "Review status" })).toHaveValue("1");
    await expect(page.locator(".review-progress")).toContainText("left in this pass");
    expect(await reviewLeft(page)).toBe(posts.length);
    await expect(open).toHaveAttribute("href", href(p0));
    await expect(kept).toHaveText("Kept");

    // The newest kept, the next two not.
    await decide([p1.id, p2.id], null);
    await page.reload();
    expect(await reviewLeft(page)).toBe(posts.length);
    await expect(open).toHaveAttribute("href", href(p0));
    await expect(kept).toBeVisible();
    await idle(page);

    await page.keyboard.press("k");
    await expect(session).toHaveText("1 kept · 0 trashed");
    await expect(open).toHaveAttribute("href", href(p1));
    await expect(kept).toHaveCount(0);
    await expect(page.locator(".review-left")).toHaveText(String(posts.length - 1));
    expect(await decisionOf(p0)).toBe("keep");

    await page.keyboard.press("z");
    await expect(session).toHaveText("0 kept · 0 trashed");
    await expect(open).toHaveAttribute("href", href(p0));
    await expect(kept).toBeVisible();
    expect(await decisionOf(p0)).toBe("keep");
    expect(sent).toEqual([]);

    // D trashes p1, and p2 comes; Z brings p1 back. Once p1's media has
    // loaded: a video still loading asks for its file again after it went
    // to the trash, and that 404 is a console error.
    await page.keyboard.press("k");
    await expect(open).toHaveAttribute("href", href(p1));
    await idle(page);
    await page.keyboard.press("d");
    await expect(session).toHaveText("1 kept · 1 trashed");
    await expect(open).toHaveAttribute("href", href(p2));
    await expect(page.locator(".review-left")).toHaveText(String(posts.length - 2));
    await page.keyboard.press("z");
    await expect(session).toHaveText("1 kept · 0 trashed");
    await expect(open).toHaveAttribute("href", href(p1));
    expect(await decisionOf(p0)).toBe("keep");
    expect(await decisionOf(p1)).toBeNull();
    await idle(page);

    // The usual Review of the creator leaves the kept post out.
    await page.goto(`/review?${scope}`);
    await expect(page.getByRole("heading", { level: 2, name: "Review" })).toBeVisible();
    expect(await reviewLeft(page)).toBe((await list("unreviewed")).length);
    await expect(open).toHaveAttribute("href", href(p1));
    await expect(kept).toHaveCount(0);
    await idle(page);

    // The Feed of the creator links to it from its ⋯ menu (#238), and so
    // does a person's page.
    await page.goto(`/?${scope}`);
    await expect(page.getByRole("link", { name: "Re-review", exact: true }), "not a button of the bar").toHaveCount(0);
    const fromFeed = await menuItem(page, page.locator(".feed-filters"), "More for this creator", "Re-review");
    await expect(fromFeed).toHaveAttribute("href", `/review?${scope}&again=1`);
    await page.keyboard.press("Escape");
    await idle(page);
    await page.goto(`/people/${S.person}`);
    await expect(page.getByRole("link", { name: "Re-review", exact: true }), "not a button of the page").toHaveCount(0);
    const again = await menuItem(page, page.locator(".page-head"), /^More for /, "Re-review");
    await expect(again).toHaveAttribute("href", `/review?person=${S.person}&again=1`);
    await page.keyboard.press("Escape");
    await idle(page);
  } finally {
    await decide(posts.filter(p => !was.includes(p.id)).map(p => p.id), null);
    await decide(was, "keep");
  }
});

// #220: a kept post is seen. K on a new post takes it off the sidebar's
// New count at once; Z (the keep undone) puts it back. On the demo's real
// new posts; the Undo clears the decision, and so does the finally.
test("Review: K on a new post drops the New count, Z puts it back", async ({ page, request }) => {
  const newCount = async () => (await (await request.get("/api/jobs", { headers: H })).json()).new;
  const n = await newCount();
  expect(n, "the demo has new posts").toBeGreaterThan(0);
  await page.goto("/review?new=1");
  const open = page.locator(".review-open");
  await expect(open).toHaveAttribute("href", /^\/p\//);
  const href = await open.getAttribute("href");
  const [, platform, postId] = href.split("/").map(decodeURIComponent).slice(1);
  const id = `${platform}:${postId}`;
  const sidebar = page.locator("#main-nav .side-new");
  const session = page.locator(".review-session");
  try {
    await expect(sidebar).toHaveText(`${n} new`);
    await idle(page);
    await page.keyboard.press("k");
    await expect(session).toHaveText("1 kept · 0 trashed");
    if (n > 1) await expect(sidebar).toHaveText(`${n - 1} new`, { timeout: 3_000 });
    else await expect(sidebar).toHaveCount(0, { timeout: 3_000 });
    expect(await newCount()).toBe(n - 1);

    await page.keyboard.press("z");
    await expect(session).toHaveText("0 kept · 0 trashed");
    await expect(open).toHaveAttribute("href", href);
    await expect(sidebar).toHaveText(`${n} new`, { timeout: 3_000 });
    expect(await newCount()).toBe(n);
    await idle(page);
  } finally {
    await request.post("/api/review", { headers: H, data: { posts: [id], decision: null } });
  }
});

// #159's touch sizes are for a touch screen: with a mouse at 1440x900 the
// header, the Post page's carousel and Review's buttons keep their sizes,
// the sidebar shows, a Fullscreen button too, and the stage is as tall.
test("a mouse keeps the desktop's sizes", async ({ page, request }) => {
  await openPage(page, PAGES[0]);
  expect(await page.evaluate(() => matchMedia("(pointer: fine)").matches)).toBe(true);
  await expect(page.locator(".sidebar")).toBeVisible();
  await expect(page.locator("header .nav-menu-btn")).toBeHidden();
  expect((await page.locator("header").boundingBox()).height).toBeCloseTo(57, 0);
  expect((await page.locator("input.header-search").boundingBox()).height).toBeCloseTo(36, 0);

  const r = await request.get("/api/posts?kind=carousel&limit=1", { headers: H });
  const p = (await r.json()).posts[0];
  await page.goto(`/p/${p.platform}/${encodeURIComponent(p.post_id)}`);
  await expect(page.locator(".carousel-stage")).toBeVisible();
  await idle(page);
  expect((await page.locator(".post-page-head .btn-back").boundingBox()).height).toBeCloseTo(34, 0);
  expect((await page.locator(".carousel-stage").boundingBox()).height).toBeCloseTo(Math.min(900 * 0.78, 820), 0);
  const arrow = await page.locator(".carousel-arrow.next").boundingBox();
  expect([arrow.width, arrow.height].map(Math.round)).toEqual([40, 40]);
  const dot = await page.locator(".carousel-dot").first().boundingBox();
  expect([dot.width, dot.height].map(Math.round)).toEqual([22, 22]);

  await openPage(page, { name: "Review", path: "/review" });
  await expect(page.locator(".review-stage").getByRole("button", { name: "Fullscreen" })).toBeVisible();
  for (const b of await page.locator(".review-actions-row button").all()) {
    expect((await b.boundingBox()).height).toBeLessThan(40);
  }
  expect(await page.locator(".review-actions").evaluate(el => getComputedStyle(el).position)).not.toBe("fixed");
});

async function openPerson(page) {
  await page.goto(`/people/${stressData().person}`);
  await expect(page.locator("h2.page-title")).toBeVisible();
  await idle(page);
  return openBioImport(page);
}

test("Person: link-in-bio import is off until Settings allows it", async ({ page }) => {
  let imports = 0;
  await page.route("**/api/people/*/bio-import", route => { imports += 1; return route.abort(); });
  const box = await openPerson(page);
  // Opened (folded until then, the notice with it), focus on its first stop: the link to Settings.
  await expect(box.getByRole("link", { name: "Turn it on in Settings" })).toBeFocused();
  await expect(box.getByRole("textbox", { name: "Link-in-bio page" })).toBeDisabled();
  await expect(box.getByRole("button", { name: "Import" })).toBeDisabled();
  const hint = box.getByRole("link", { name: "Turn it on in Settings" });
  await expect(hint).toHaveAttribute("href", "/settings#bio-import");
  await hint.click();
  const card = page.locator("#bio-import");
  await expect(card).toBeVisible();
  await expect(card.getByRole("checkbox", { name: "Import accounts from a link-in-bio page" })).not.toBeChecked();
  await expect(card).toContainText("once per click");
  expect(imports).toBe(0);
});

test("Person: link-in-bio import lists the accounts and Add uses the usual calls", async ({ page }) => {
  const sent = await fakeBioImport(page);
  const box = await openPerson(page);
  const field = box.getByRole("textbox", { name: "Link-in-bio page" });
  await expect(field).toBeEnabled();
  await field.fill("linktr.ee/somebody");
  expect(sent.imports).toEqual([]);                    // typing fetches nothing
  await box.getByRole("button", { name: "Import" }).click();
  await expect(box.locator(".bio-import-row")).toHaveCount(BIO_ACCOUNTS.length);
  expect(sent.imports).toEqual([{ url: "linktr.ee/somebody" }]);
  await expect(box).toContainText("5 accounts found");
  await expect(box.locator(".bio-import-kept")).toHaveText("4 links saved to their Links · 2 links already there · 1 link dropped (not a web address Links keeps)");

  const row = handle => box.locator(".bio-import-row", { hasText: `@${handle}` });
  await expect(row("fake.linked")).toContainText("Linked to them");
  await expect(row("fake.linked").getByRole("button")).toHaveCount(0);
  await expect(row("a-very-long-handle")).toContainText("Linked to Somebody Else With A Long Name");
  await expect(row("a-very-long-handle").getByRole("button")).toHaveCount(0);

  // Untrusted text stays text; the only outside links are FeedVault's https profile addresses.
  await expect(row("<img src=x onerror=alert(1)>")).toBeVisible();
  expect(await box.locator("img").count()).toBe(0);
  const hrefs = await box.locator("a").evaluateAll(as => as.map(a => a.getAttribute("href")));
  expect(hrefs.filter(h => !h.startsWith("/people/")).sort()).toEqual([
    "https://www.instagram.com/fake.linked/", "https://www.tiktok.com/@fake.new", "https://www.youtube.com/@x",
    "https://x.com/fake_indexed"]);

  await row("fake_indexed").getByRole("button", { name: /^Add/ }).click();
  await expect(row("fake_indexed")).toContainText("Added");
  expect(sent.links).toEqual([{ add: [{ platform: "twitter", id: "990001" }], remove: [] }]);
  await row("fake.new").getByRole("button", { name: /^Add/ }).click();
  await expect(row("fake.new")).toContainText("Added");
  expect(sent.sources).toEqual([{ target: "https://tiktok.com/@fake.new", person: stressData().person }]);
  expect(sent.imports).toHaveLength(1);                // one fetch per click, none after
});

// #123, #124: a failed sync's notification, for a source with no person,
// opens Creators on that source, scrolled into view and lit for a moment.
// The demo's fake tools fail them: mossy.trails is rate limited (an
// account card), demo.hidden is a private TikTok synced with no cookies
// (a row of its own: a few words after its badge, the sentence in its
// title, and a link to Settings → Tools, #235).
const H = { "X-FeedVault": "1" };

async function failedSync(page, target) {
  const { sources } = await (await page.request.get("/api/sources", { headers: H })).json();
  const src = sources.find(s => s.target === target);
  expect(src, target).toBeTruthy();
  const r = await (await page.request.post(`/api/sources/${src.id}/sync`, { headers: H, data: {} })).json();
  expect(r.ok, JSON.stringify(r)).toBe(true);
  await expect.poll(async () => (await (await page.request.get(`/api/jobs/${r.job.id}`, { headers: H })).json()).state,
                    { timeout: 20_000 }).toBe("failed");
  return src.id;
}

test("a failed sync's notification lands on its source, highlighted", async ({ page }) => {
  // No pause between syncs of a tool: a retry runs at once too.
  const cfg = await page.request.post("/api/config", { headers: H, data: { instaloader: { pause: 0 }, "yt-dlp": { pause: 0 } } });
  expect(cfg.ok()).toBe(true);
  const cases = [
    { target: "mossy.trails", lit: ".creator-card.is-flash", name: "@mossy.trails" },
    { target: "https://tiktok.com/@demo.hidden", lit: ".source-row.is-flash", name: "demo.hidden",
      message: "needs browser cookies", title: /^Private profile and no cookies in use: .*Settings → Tools/ },
  ];
  for (const c of cases) c.id = await failedSync(page, c.target);

  for (const c of cases) {
    await openPage(page, PAGES[0]);
    await page.locator(".side-bell > button").click();
    const entry = page.locator(`.notif-panel .notif-entry[href="/creators?source=${c.id}"]`).first();
    await expect(entry).toBeVisible();
    await entry.click();
    await expect(page).toHaveURL(new RegExp(`/creators\\?source=${c.id}$`));
    const lit = page.locator(c.lit);
    await expect(lit).toHaveCount(1);
    await expect(lit).toContainText(c.name);
    await expect(lit).toBeInViewport();
    if (c.message) {
      // One status: the badge, its few words in its title (#294).
      await expect(lit.locator(".source-message")).toHaveCount(0);
      await expect(lit.locator(".source-badge")).toHaveAttribute("title", new RegExp(`: ${c.message}$`));
      await expect(lit.locator(".source-status")).toHaveAttribute("title", c.title);
      await expect(lit.locator(".source-status").getByRole("link", { name: "Settings → Tools" })).toHaveAttribute("href", "/settings#login-yt-dlp");
    }
    // Lit for a moment, then ?source= goes: the same entry can point at it again.
    await expect(page.locator(".is-flash")).toHaveCount(0, { timeout: 6_000 });
    await expect(page).toHaveURL(/\/creators$/);
    await idle(page);
  }
});

// #126: Enter in New person's Name creates the person, as Create does.
test("New person: Enter in Name creates them", async ({ page, request }) => {
  const name = `E2E enter ${Date.now()}`;
  let pid = null;
  try {
    await openPage(page, { name: "Creators", path: "/creators" });
    await page.getByRole("button", { name: "New person" }).click();
    const dialog = page.getByRole("alertdialog");
    const field = dialog.getByRole("textbox", { name: "Name" });
    await expect(field).toBeFocused();
    await field.fill(name);
    await field.press("Enter");
    await expect(dialog).toHaveCount(0);
    await expect(page).toHaveURL(/\/people\/\d+$/);
    pid = page.url().match(/\/people\/(\d+)$/)[1];
    await expect(page.locator("h2.page-title")).toHaveText(name);
    await idle(page);
  } finally {
    if (pid) await request.delete(`/api/people/${pid}`, { headers: H });
  }
});

// #126: a Sync all whose last jobs were cancelled does not count them as
// synced, in its toast and in the summary on Creators. The batch is faked.
test("Sync all's summary counts cancelled syncs apart", async ({ page }) => {
  let done = false;
  await page.route(url => url.pathname === "/api/jobs", async route => {
    const res = await route.fetch();
    const body = await res.json();
    const batch = { id: 990001, started_at: 1727500000, total: 7, ended: done ? 7 : 5, failed: 3, cancelled: done ? 2 : 0,
                    added: 0, profiles: 0, first: null, current: null, jobs: [990001], active: [], done };
    await route.fulfill({ response: res, json: { ...body, running: done ? body.running : 1, sync_all: batch } });
  });
  await openPage(page, { name: "Creators", path: "/creators" });
  await expect(page.locator(".sync-all")).toContainText("Syncing");
  done = true;
  await expect(page.locator(".toast", { hasText: "failed" })).toHaveText(/3 of 5 syncs failed, 2 cancelled/);
  await expect(page.locator(".sync-all > span")).toHaveText("Synced 5 sources: 0 new posts, 3 failed, 2 cancelled. Hide");
  await idle(page);
});

// #126: the new counts (the sidebar's, the Feed's chip) follow a delete at
// once, not with the next idle jobs poll 15 s later. The delete and the
// counts are faked: the demo's posts stay as they are.
test("deleting posts from the Feed updates the new counts at once", async ({ page }) => {
  let deleted = false;
  await page.route(url => url.pathname === "/api/jobs", async route => {
    const res = await route.fetch();
    await route.fulfill({ response: res, json: { ...(await res.json()), new: deleted ? 4 : 5 } });
  });
  await page.route(url => url.pathname === "/api/delete", async route => {
    const ids = route.request().postDataJSON().posts;
    deleted = true;
    await route.fulfill({ json: { ok: true, posts: ids, files: 1, bytes: 1024, errors: [] } });
  });
  await openPage(page, PAGES[0]);
  const sidebar = page.locator("#main-nav .side-new");
  const chip = page.getByRole("button", { name: /^New since last visit/ });
  await expect(sidebar).toHaveText("5 new");
  await openFilters(page);
  await expect(chip).toHaveText("New since last visit (5)");

  await page.getByRole("button", { name: "Select", exact: true }).click();
  await page.locator("article.post-card .select-check").first().click();
  await page.getByRole("button", { name: "Trash…" }).click();
  await page.getByRole("alertdialog").getByRole("button", { name: "Trash 1 post" }).click();
  await expect(page.getByRole("alertdialog")).toBeHidden();
  await expect(sidebar).toHaveText("4 new", { timeout: 3_000 });
  await expect(chip).toHaveText("New since last visit (4)", { timeout: 3_000 });
  await idle(page);
});

/* ── A delete's Undo ─────────────────────────────────────────── */
// "Sometimes I have no clue if the undo even worked": every delete's toast
// has an Undo, which puts back what went and says what came back, with the
// post one click away. Deleted and restored for real on the throwaway
// vault, never the stress creator's posts (the layout checks open them):
// those of small creators, from the end of the list, one each.
const postHref = p => `/p/${encodeURIComponent(p.platform)}/${encodeURIComponent(p.post_id)}`;
async function smallCreatorsPosts(request, nth) {
  const S = stressData();
  const authors = (await (await request.get("/api/authors", { headers: H })).json())
    .filter(a => a.count >= 2 && a.count <= 20 && a.id != null && a.handle && !(a.platform === S.post.platform && a.id === S.author.id));
  const a = authors.at(-nth);
  expect(a, `a small creator (${nth} from the end)`).toBeTruthy();
  const scope = new URLSearchParams({ platform: a.platform, author: a.id });
  const { posts } = await (await request.get(`/api/posts?${scope}&sort=posted&limit=200`, { headers: H })).json();
  return { feed: `/?${scope}`, handle: a.handle, posts };
}

test("Feed: a delete's Undo puts the post back and says what came back", async ({ page, request }) => {
  const { feed, handle, posts } = await smallCreatorsPosts(request, 1);
  const p = posts[0];
  await page.goto(feed);
  const card = page.locator(`article.post-card[data-post-id="${p.id}"]`);
  await expect(card).toBeVisible();
  await idle(page);
  await page.getByRole("button", { name: "Select", exact: true }).click();
  await card.locator(".select-check").click();
  await page.getByRole("button", { name: "Trash…" }).click();
  await page.getByRole("alertdialog").getByRole("button", { name: "Trash 1 post" }).click();
  await expect(card).toHaveCount(0);

  const deleted = page.locator(".toast", { hasText: "1 post moved to the trash" });
  await deleted.getByRole("button", { name: "Undo" }).click();
  const told = page.locator(".toast", { hasText: `Restored @${handle}'s post (` });
  await expect(told).toHaveClass(/toast-ok/);
  await expect(deleted).toHaveCount(0);
  await expect(told.getByRole("link", { name: "Open post" })).toHaveAttribute("href", postHref(p));
  // The Feed read the index again: the post is back.
  await expect(card).toBeVisible();
  await idle(page);
});

// The post's page goes back to the Feed right after its delete: the
// toast's Undo is the app's, not the page's, and works from there.
test("Post page: Trash post goes back, and the toast's Undo still brings it back", async ({ page, request }) => {
  const { feed, handle, posts } = await smallCreatorsPosts(request, 2);
  const p = posts[0];
  await page.goto(feed);
  const card = page.locator(`article.post-card[data-post-id="${p.id}"]`);
  await card.locator("a.post-cover, a.post-textbody").first().click();
  await expect(page).toHaveURL(postHref(p));
  await page.locator(".post-page-head").getByRole("button", { name: "Trash post" }).click();
  await page.getByRole("alertdialog").getByRole("button", { name: "Trash post" }).click();
  await expect(page).toHaveURL(feed);
  await expect(page.locator("article.post-card").first()).toBeVisible();
  await expect(card).toHaveCount(0);

  await page.locator(".toast", { hasText: "Post moved to the trash" }).getByRole("button", { name: "Undo" }).click();
  const told = page.locator(".toast", { hasText: `Restored @${handle}'s post (` });
  await expect(card).toBeVisible();
  await told.getByRole("link", { name: "Open post" }).click();
  await expect(page).toHaveURL(postHref(p));
  await expect(page.locator(".post-byline-handle")).toHaveText(`@${handle}`);
  await idle(page);
});

// #293: Filters open in Review sit beside the panel, at 1280x720 too:
// Keep, Trash post, the author and "Open post page" stay in sight and
// uncovered. Esc folds them.
test.describe("Review at 1280x720", () => {
  test.use({ viewport: { width: 1280, height: 720 } });
  test("Review: open Filters cover nothing of the panel", async ({ page }) => {
    await openPage(page, { name: "Review", path: "/review" });
    await openFilters(page);
    const scope = page.locator(".review-scope");
    await expect(scope).toBeVisible();
    const pop = await scope.boundingBox();
    expect(pop.y + pop.height).toBeLessThanOrEqual(720);
    const side = await page.locator(".review-side").boundingBox();
    expect(pop.x + pop.width).toBeLessThanOrEqual(side.x);
    // Painted, not cut off by the panel: its middle is the popover.
    expect(await page.evaluate(([x, y]) => !!document.elementFromPoint(x, y)?.closest(".review-scope"),
      [pop.x + pop.width / 2, pop.y + 20])).toBe(true);
    for (const sel of [".btn-keep", ".review-actions .btn-danger", ".review-byline", ".review-open"]) {
      await expect(page.locator(sel)).toBeInViewport();
      const b = await page.locator(sel).boundingBox();
      const hit = await page.evaluate(([x, y]) => document.elementFromPoint(x, y)?.closest(".review-side") != null,
        [b.x + b.width / 2, b.y + b.height / 2]);
      expect(hit, sel).toBe(true);
    }
    await scope.getByRole("combobox", { name: "Kind" }).focus();
    await page.keyboard.press("Escape");
    await expect(scope).toBeHidden();
    await idle(page);
  });
});

// #263, #293: a post opened from the Feed steps to its neighbours there
// (the buttons, and Review's J and L), counts the Feed's whole total, and
// Esc goes back to the list, its card in focus.
test("Post page: steps through the Feed's posts, and Esc goes back", async ({ page }) => {
  const feed = "/";
  await page.goto(feed);
  const cards = page.locator("article.post-card");
  await expect(cards.nth(2)).toBeVisible();
  const total = Number((await page.locator(".page-count").first().textContent()).replace(/\D/g, ""));
  const ids = await cards.evaluateAll(els => els.map(e => e.dataset.postId));
  await cards.nth(0).locator("a.post-cover, a.post-textbody").first().click();
  const head = page.locator(".post-page-head");
  const count = n => `${n} / ${total.toLocaleString("en-US")}`;
  await expect(head.locator(".post-step-count")).toHaveText(count(1));
  await expect(head.getByRole("button", { name: "Previous post" })).toBeDisabled();
  await head.getByRole("button", { name: "Next post" }).click();
  await expect(head.locator(".post-step-count")).toHaveText(count(2));
  await page.keyboard.press("l");
  await expect(head.locator(".post-step-count")).toHaveText(count(3));
  await page.keyboard.press("j");
  await expect(head.locator(".post-step-count")).toHaveText(count(2));
  await page.keyboard.press("Shift+ArrowRight");
  await expect(head.locator(".post-step-count")).toHaveText(count(3));
  await page.keyboard.press("Shift+ArrowLeft");
  await expect(head.locator(".post-step-count")).toHaveText(count(2));
  await page.keyboard.press("Escape");
  await expect(page).toHaveURL(feed);
  await expect(page.locator(`article.post-card[data-post-id="${ids[1]}"]`)).toBeVisible();
  await idle(page);
});

// The Feed's grid is a stable masonry: the next page, loaded by scrolling
// down, goes under the cards already there and moves none of them (CSS
// columns rebalanced every column, and everything jumped).
test("Feed: loading the next page moves no card already placed", async ({ page }) => {
  await page.goto("/");
  const cards = page.locator("article.post-card");
  await expect(cards.nth(2)).toBeVisible();
  const before = await cards.count();
  // Every cover loaded first: one of unknown size may still change its own
  // height as it loads, which is not what this checks.
  await page.evaluate(() => document.querySelectorAll(".masonry img").forEach(img => { img.loading = "eager"; }));
  await page.waitForFunction(() => [...document.querySelectorAll(".masonry img")].every(img => img.complete));
  await page.waitForTimeout(100);
  const boxes = () => page.evaluate(() => Object.fromEntries([...document.querySelectorAll(".masonry article.post-card")]
    .map(el => { const r = el.closest(".masonry-item").getBoundingClientRect(); return [el.dataset.postId, [r.x, r.y + scrollY, r.width]]; })));
  const placed = await boxes();
  await page.locator(".feed-more").scrollIntoViewIfNeeded();
  await expect.poll(() => cards.count()).toBeGreaterThan(before);
  const after = await boxes();
  for (const [id, box] of Object.entries(placed)) expect(after[id], `card ${id}`).toEqual(box);
  // Still in feed order in the DOM (Tab, selection ranges).
  const { posts } = await (await page.request.get(`/api/posts?limit=${await cards.count()}`, { headers: H })).json();
  expect(await cards.evaluateAll(els => els.map(e => e.dataset.postId))).toEqual(posts.map(p => p.id));
  await idle(page);
});

// #293: the post page keeps, as Review does (K, or its button), and says
// whether the post is kept. The post's decision is put back after.
test("Post page: K keeps, the chip says so, and the button undoes it", async ({ page, request }) => {
  const { posts } = await (await request.get("/api/posts?review=unreviewed&limit=1", { headers: H })).json();
  const p = posts[0];
  const decisionOf = async () => (await (await request.get(`/api/posts/${p.platform}/${encodeURIComponent(p.post_id)}`, { headers: H })).json()).decision ?? null;
  try {
    await page.goto(`/p/${p.platform}/${encodeURIComponent(p.post_id)}`);
    const head = page.locator(".post-page-head");
    const status = page.locator(".post-status");
    await expect(status).toHaveText("Unreviewed");
    await idle(page);
    await page.keyboard.press("k");
    await expect(status).toHaveText("Kept");
    await expect(head.getByRole("button", { name: "Kept" })).toHaveAttribute("aria-pressed", "true");
    expect(await decisionOf()).toBe("keep");
    await head.getByRole("button", { name: "Kept" }).click();
    await expect(status).toHaveText("Unreviewed");
    expect(await decisionOf()).toBeNull();
    // ? shows the keys, Esc closes it and stays on the post.
    await page.keyboard.press("?");
    const help = page.getByRole("dialog", { name: "Keyboard shortcuts" });
    await expect(help).toContainText("Keep");
    await page.keyboard.press("Escape");
    await expect(help).toHaveCount(0);
    await expect(status).toBeVisible();
    await idle(page);
  } finally {
    await request.post("/api/review", { headers: H, data: { posts: [p.id], decision: null } });
  }
});

// #293: the Feed's grid from the keyboard: J / L and the arrows move focus
// between the cards, Enter opens the one focused.
test("Feed: J, L and the arrows move between cards, Enter opens one", async ({ page }) => {
  await openPage(page, PAGES[0]);
  const cards = page.locator("article.post-card");
  const focused = () => page.evaluate(() => document.activeElement?.closest("article.post-card")?.dataset.postId ?? null);
  const ids = await cards.evaluateAll(els => els.map(e => e.dataset.postId));
  await page.keyboard.press("l");
  expect(await focused()).toBe(ids[0]);
  await page.keyboard.press("l");
  expect(await focused()).toBe(ids[1]);
  await page.keyboard.press("j");
  expect(await focused()).toBe(ids[0]);
  // Right: a card of the next column, not the next one in the list.
  await page.keyboard.press("ArrowRight");
  const right = await focused();
  expect(right).not.toBe(ids[0]);
  const box = id => page.locator(`article.post-card[data-post-id="${id}"]`).boundingBox();
  expect((await box(right)).x).toBeGreaterThan((await box(ids[0])).x + 50);
  await page.keyboard.press("ArrowLeft");
  expect(await focused()).toBe(ids[0]);
  await page.keyboard.press("ArrowDown");
  expect(Math.round((await box(await focused())).x)).toBe(Math.round((await box(ids[0])).x));
  const href = await page.evaluate(() => document.activeElement.getAttribute("href"));
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(href);
  await idle(page);
});

// A restore by post id puts back the post's latest deletion: of two items
// deleted from one post, the first one's Undo would bring back the second,
// so it says so and leaves it to the Trash page; the second's brings its
// own item back.
test("Post page: an item's Undo puts the latest deleted item back", async ({ page, request }) => {
  const S = stressData();
  const { posts } = await (await request.get("/api/posts?kind=carousel&sort=posted&limit=200", { headers: H })).json();
  const p = posts.filter(x => x.media_count >= 3 && x.author?.handle && !(x.platform === S.post.platform && x.author.id === S.author.id)).at(-1);
  expect(p, "a carousel of 3 items or more").toBeTruthy();
  const n = p.media_count;
  const count = page.locator(".carousel-count");
  const items = async () => (await (await request.get(`/api/posts/${p.platform}/${encodeURIComponent(p.post_id)}`, { headers: H })).json()).media.length;
  try {
    await page.goto(postHref(p));
    await expect(count).toHaveText(`1/${n}`);
    for (const left of [n - 1, n - 2]) {
      // In File details, folded, and folded again once the post reloads.
      const trashItem = page.getByRole("button", { name: `Trash item 1 of ${left + 1}…` });
      if (!await trashItem.isVisible()) await page.locator(".post-source > summary").click();
      await trashItem.click();
      await page.getByRole("alertdialog").getByRole("button", { name: "Trash item" }).click();
      await expect(count).toHaveText(`1/${left}`);
    }
    // One toast at a time: the second deletion's toast took the first one's place.
    const deleted = page.locator(".toast", { hasText: "Item moved to the trash" });
    await expect(deleted).toHaveCount(1);

    await deleted.getByRole("button", { name: "Undo" }).click();
    const told = page.locator(".toast", { hasText: `Restored the item to @${p.author.handle}'s post (` });
    await expect(told).toBeVisible();
    await expect(told.getByRole("link")).toHaveCount(0);    // on that post's page already
    await expect(count).toHaveText(`1/${n - 1}`);
    await idle(page);
  } finally {
    // The first item, from the Trash.
    for (let i = 0; i < 2 && await items() < n; i++) {
      await request.post("/api/trash/restore", { headers: H, data: { posts: [p.id] } });
    }
  }
  expect(await items()).toBe(n);
});

test("Overview: a big file's Undo puts it back", async ({ page, request }) => {
  const S = stressData();
  const { largest } = await (await request.get("/api/storage", { headers: H })).json();
  // The grid shows the first 24 until "Show more".
  const f = largest.slice(0, 24).find(x => x.author?.handle && !(x.platform === S.post.platform && x.author.id === S.author.id));
  expect(f, "a big file of another creator than the stress one").toBeTruthy();
  await openPage(page, PAGES.find(x => x.name === "Overview"));
  const big = page.locator(".big-file", { has: page.locator(`a[href="${postHref(f)}"]`) });
  const before = await big.count();
  await big.first().getByRole("button", { name: /to the trash$/ }).click();
  await page.getByRole("alertdialog").getByRole("button", { name: /^Trash / }).click();
  await expect(big).toHaveCount(before - 1);

  await page.locator(".toast", { hasText: "Moved to the trash" }).getByRole("button", { name: "Undo" }).click();
  const told = page.locator(".toast", { hasText: new RegExp(`^Restored (the item to )?@${f.author.handle.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}'s post \\(`) });
  await expect(told.getByRole("link", { name: "Open post" })).toHaveAttribute("href", postHref(f));
  await expect(big).toHaveCount(before);
  await idle(page);
});

// #139: jobs that only wait (queued, pausing between downloads) show a
// still icon, not a spinner, and the pause reads "starts in 13 s" as on
// Creators. The waiting jobs are faked into GET /api/jobs: nothing runs.
test("jobs that only wait: a still icon, and the pause in seconds", async ({ page }) => {
  let running = false;
  await page.route(url => url.pathname === "/api/jobs", async route => {
    const res = await route.fetch();
    const real = await res.json();
    const now = Date.now() / 1000;
    const fake = (id, state, extra) => ({
      id, kind: "instaloader-profile", label: `Sync @e2e.wait${id}`, state, argv: ["instaloader", `e2e.wait${id}`],
      params: {}, created_at: now - 5, started_at: state === "running" ? now - 2 : null, ended_at: null,
      exit_code: null, message: null, result: null, ...extra,
    });
    const jobs = [fake(90002, "queued", { waits_until: now + 13 }), fake(90001, running ? "running" : "queued", {})];
    await route.fulfill({ response: res, json: { ...real, running: running ? 1 : 0, queued: running ? 1 : 2, jobs: [...jobs, ...real.jobs] } });
  });
  await openPage(page, PAGES.find(p => p.name === "Jobs"));
  const badge = page.locator('#main-nav a[href="/jobs"] .side-badge');
  await expect(badge).toHaveText("2");
  await expect(badge.locator(".spin")).toHaveCount(0);
  await expect(page.locator("header .nav-jobs-live .spin")).toHaveCount(0);
  const waiting = page.locator(".job-row", { hasText: "e2e.wait90002" }).locator(".job-when");
  await expect(waiting).toHaveText(/^pausing between downloads, starts in 1[0-3] s$/);
  await expect(waiting).toHaveAttribute("title", /^Starts at /);

  // One running: the spinner is back (on the Feed: Jobs would read the fake's log).
  running = true;
  await openPage(page, PAGES[0]);
  await expect(badge.locator(".spin")).toHaveCount(1);
  await expect(page.locator("header .nav-jobs-live .spin")).toHaveCount(1);
  await idle(page);
});

// #139: renaming a collection keeps its head's height, so the posts stay
// where they are; Esc gives focus back to the head's ⋯ (Rename is in it). The hints name the arrows.
test("renaming a collection keeps the page still", async ({ page, request }) => {
  const H = { "X-FeedVault": "1" };
  const { collection } = await (await request.post("/api/collections", { headers: H, data: { name: `E2E rename ${Date.now()}` } })).json();
  try {
    const ids = (await (await request.get("/api/posts?limit=2", { headers: H })).json()).posts.map(p => p.id);
    await request.post(`/api/collections/${collection.id}/add`, { headers: H, data: { posts: ids } });
    await page.goto(`/collections/${collection.id}`);
    await expect(page.locator(".collection-tile")).toHaveCount(2);
    await expect(page.locator(".collection-hint")).toHaveText("Drag a post onto another to move it there, or use its arrows.");
    await idle(page);
    const where = () => page.evaluate(() => ({
      head: document.querySelector(".page-head").getBoundingClientRect().height,
      grid: document.querySelector(".collection-posts").getBoundingClientRect().top,
    }));
    const before = await where();
    // Within a pixel: fonts differ on CI by a fraction of one (main moved it 10 px).
    const still = async when => {
      const now = await where();
      expect(Math.abs(now.head - before.head), `head height ${when}`).toBeLessThan(1);
      expect(Math.abs(now.grid - before.grid), `grid top ${when}`).toBeLessThan(1);
    };
    // Rename is in the head's ⋯ menu; Esc gives focus back to that button.
    const rename = page.getByRole("button", { name: `More for ${collection.name}`, exact: true });
    await (await menuItem(page, page, `More for ${collection.name}`, "Rename")).click();
    const field = page.getByRole("textbox", { name: "Collection name" });
    await expect(field).toBeFocused();
    await still("with the rename form open");
    // The form sits inside the head, above its bottom line.
    const box = await page.locator(".page-head .tag-rename").boundingBox();
    const head = await page.locator(".page-head").boundingBox();
    expect(box.y + box.height).toBeLessThanOrEqual(head.y + head.height);
    await page.keyboard.press("Escape");
    await expect(rename).toBeFocused();
    await still("after Esc");

    await page.goto("/collections");
    await expect(page.locator(".collection-hint")).toHaveText("Drag a collection onto another to move it there, or use its arrows.");
    await idle(page);
  } finally {
    await request.post(`/api/collections/${collection.id}/delete`, { headers: H });
  }
});

// #139: a source's rename suggestion keeps Accept and Dismiss together
// (the demo's quiet_kiln, now quiet.kiln.studio).
test("a rename suggestion's Accept and Dismiss stay on one line", async ({ page }) => {
  await page.goto("/creators");
  const box = page.locator(".source-rename", { hasText: "quiet.kiln.studio" }).first();
  await expect(box).toBeVisible();
  const accept = await box.getByRole("button", { name: "Accept" }).boundingBox();
  const dismiss = await box.getByRole("button", { name: "Dismiss" }).boundingBox();
  expect(Math.abs(accept.y - dismiss.y), "Dismiss on Accept's line").toBeLessThan(2);
  expect(dismiss.x).toBeGreaterThan(accept.x);
  const outer = await box.boundingBox();
  expect(dismiss.x + dismiss.width).toBeLessThanOrEqual(outer.x + outer.width + 0.5);
  await idle(page);
});

// A cookies session names which browser profile its cookies come from: the
// select beside the browser lists what the browser has (faked here: the
// instance's HOME has no browser), saves it, and keeps a profile the
// browser no longer has, marked. Then the same on a source of its own.
test("Browser profile: picked in Settings and on a source, a missing one stays shown", async ({ page, request }) => {
  let names = ["cotions", "default", "test", "TRND"];
  await page.route(url => url.pathname === "/api/browsers/profiles", route => route.fulfill({
    json: { profiles: { firefox: names, chrome: ["Default", "Profile 1"], chromium: [], brave: [], edge: [] } } }));
  const before = await (await request.get("/api/config", { headers: H })).json();
  const made = await (await request.post("/api/sources", { headers: H, data: { target: `https://x.com/e2e_profile_${Date.now()}` } })).json();
  expect(made.ok, JSON.stringify(made)).toBe(true);
  const inside = async (el, outer, what) => {
    const a = await el.boundingBox();
    const b = await outer.boundingBox();
    expect(a.x, what).toBeGreaterThanOrEqual(b.x - 0.5);
    expect(a.x + a.width, what).toBeLessThanOrEqual(b.x + b.width + 0.5);
  };
  try {
    await page.goto("/settings#tools");
    const card = await openFold(page, "Instagram");
    await card.getByRole("radio", { name: /Use my browser/ }).check();
    const browser = card.getByRole("combobox", { name: "Browser", exact: true });
    const profile = card.getByRole("combobox", { name: "Browser profile" });
    await expect(profile.locator("option")).toHaveText(["Default (the tool picks)", "cotions", "default", "test", "TRND"]);
    await expect(profile).toHaveValue("");
    // Side by side, neither over the other nor out of the card.
    const [b, p] = [await browser.boundingBox(), await profile.boundingBox()];
    expect(p.x, "the profile starts after the browser").toBeGreaterThanOrEqual(b.x + b.width);
    expect(Math.abs(p.y - b.y), "on the browser's line").toBeLessThan(2);
    await inside(profile, card, "the profile select stays in the card");
    // Another browser: its own profiles, back to Default.
    await profile.selectOption("test");
    await browser.selectOption("chrome");
    await expect(profile).toHaveValue("");
    await expect(profile.locator("option")).toHaveText(["Default (the tool picks)", "Default", "Profile 1"]);
    await browser.selectOption("firefox");
    await profile.selectOption("test");
    await card.getByRole("button", { name: "Save" }).click();
    // (The card's "Saved" line does not outlive the reload a save does: the setting is what is checked.)
    await expect.poll(async () => (await (await request.get("/api/config", { headers: H })).json()).instaloader.session)
      .toEqual({ mode: "cookies", browser: "firefox", profile: "test" });
    await expect(card.getByRole("button", { name: "Save" })).toBeDisabled();
    await expect(profile).toHaveValue("test");

    // Renamed in Firefox since: still the stored one, marked, with why.
    names = ["cotions", "default", "TRND"];
    await page.reload();
    await openFold(page, "Instagram");      // a reload folds it again
    await expect(profile).toHaveValue("test");
    await expect(profile.locator("option")).toHaveText(["Default (the tool picks)", "test · not found", "cotions", "default", "TRND"]);
    const note = card.locator(".browser-pick-note");
    await expect(note).toContainText("firefox has no profile named test now");
    await inside(note, card, "the note stays in the card");
    // Nothing changed since it was loaded: leaving does not ask.
    await page.locator(".settings-tabs").getByRole("link", { name: "Library" }).click();
    await expect(page).toHaveURL(/\/settings#library$/);
    await page.goto("/creators");
    await expect(page.getByRole("alertdialog")).toHaveCount(0);

    // A source's own: Custom options… under Advanced in its preset picker, under Login.
    names = ["cotions", "default", "test", "TRND"];
    const row = page.locator(`.source-row[data-source-id="${made.source.id}"]`);
    await pickPreset(page, row, "custom");
    const dialog = page.getByRole("dialog", { name: /^Custom options for / });
    const login = dialog.getByRole("combobox", { name: "Login a sync uses" });
    // Login is under Advanced, folded while nothing there is set.
    await expect(login).toHaveCount(0);
    await dialog.getByRole("button", { name: /^Advanced/ }).click();
    await expect(login).toHaveValue("");
    await expect(dialog.getByRole("combobox", { name: "Browser profile" })).toHaveCount(0);
    await login.selectOption("cookies");
    const own = dialog.getByRole("combobox", { name: "Browser profile" });
    await expect(own.locator("option")).toHaveText(["Default (the tool picks)", "cotions", "default", "test", "TRND"]);
    await inside(own, dialog, "the profile select stays in the dialog");
    await own.selectOption("TRND");
    await dialog.getByRole("button", { name: "Save" }).click();
    await expect(dialog).toHaveCount(0);
    const { sources } = await (await request.get("/api/sources", { headers: H })).json();
    expect(sources.find(s => s.id === made.source.id).options.session)
      .toEqual({ mode: "cookies", browser: "firefox", profile: "TRND" });
    // Custom now: its options are in its ⋯ menu.
    await expect(row.getByRole("button", { name: /^Preset of / })).toHaveAttribute("data-value", "custom");
    await (await menuItem(page, row, /^More for /, "Edit custom…")).click();
    await expect(login).toHaveValue("cookies");
    await expect(own).toHaveValue("TRND");
    await login.selectOption("");
    await dialog.getByRole("button", { name: "Save" }).click();
    await expect(dialog).toHaveCount(0);
    const again = await (await request.get("/api/sources", { headers: H })).json();
    expect(again.sources.find(s => s.id === made.source.id).options.session).toBeNull();
    await idle(page);
  } finally {
    await request.delete(`/api/sources/${made.source.id}`, { headers: H });
    await request.post("/api/config", { headers: H, data: { instaloader: before.instaloader } });
  }
});

// instaloader reads a browser's cookies with its optional browser_cookie3
// module: the Downloaders card says so, with the command that adds it,
// only when the module is known missing and Instagram syncs use cookies
// (GET /api/downloaders faked here: the instance has no such install).
test("Downloaders: instaloader without browser_cookie3 is warned about, with the command", async ({ page }) => {
  const venv = "/home/someone/.local/share/pipx/venvs/instaloader-with-a-long-name-of-its-own";
  const command = `${venv}/bin/python -m pip install browser_cookie3`;
  let module = { found: false, command };
  let login = { mode: "cookies", browser: "firefox" };
  await page.route(url => url.pathname === "/api/downloaders", async route => {
    const json = await (await route.fetch()).json();
    json.tools = json.tools.map(t => (t.tool === "instaloader" ? { ...t, login, browser_cookie3: module } : t));
    return route.fulfill({ json });
  });
  for (const width of [1440, 1280]) {
    await page.setViewportSize({ width, height: 900 });
    await page.goto("/settings#downloaders");
    const row = page.locator(".dl-row", { has: page.locator(".tool-name", { hasText: /^instaloader$/ }) });
    const warn = row.locator(".kv-row", { hasText: "browser_cookie3 is not installed" });
    await expect(warn).toContainText("instaloader cannot read firefox’s cookies without it");
    await expect(warn.locator("code")).toHaveText(command);
    // Nothing of it leaves the row, and the copy button is not under the command.
    const outer = await row.boundingBox();
    const code = await warn.locator("code").boundingBox();
    const copy = await warn.getByRole("button", { name: `Copy ${command}` }).boundingBox();
    for (const [what, b] of [["the command", code], ["its copy button", copy]]) {
      expect(b.x, `${width}: ${what} stays in the row`).toBeGreaterThanOrEqual(outer.x - 0.5);
      expect(b.x + b.width, `${width}: ${what} stays in the row`).toBeLessThanOrEqual(outer.x + outer.width + 0.5);
    }
    expect(copy.x, `${width}: the copy button is after the command`).toBeGreaterThanOrEqual(code.x + code.width - 0.5);
  }
  // Not known (a system install), or no cookies asked for: no warning.
  const warning = page.locator("#downloaders").getByText("browser_cookie3 is not installed");
  module = { found: null, command: "pipx install 'instaloader[browser_cookie3]'" };
  await page.reload();
  await expect(page.locator("#downloaders .dl-row").first()).toBeVisible();
  await expect(warning).toHaveCount(0);
  module = { found: false, command };
  login = { mode: "none" };
  await page.reload();
  await expect(page.locator("#downloaders .dl-row").first()).toBeVisible();
  await expect(warning).toHaveCount(0);
  await idle(page);
});

// Accounts linked to nobody become creators from Creators: one card's Make
// creator (the page stays, for the next card), and "One person each" on a
// selection. The people made are deleted after: their accounts are free again.
async function unlinkedAccounts(request) {
  const authors = await (await request.get("/api/authors", { headers: H })).json();
  return authors.filter(a => !a.person && a.id != null);
}
async function deletePeopleOf(request, accounts) {
  const people = await (await request.get("/api/people", { headers: H })).json();
  const keys = new Set(accounts.map(a => `${a.platform}:${a.id}`));
  for (const p of people) {
    if (p.accounts.some(a => keys.has(`${a.platform}:${a.id}`))) await request.delete(`/api/people/${p.id}`, { headers: H });
  }
}
const isAccount = a => u => u.platform === a.platform && u.id === a.id;

test("Creators: an account's Make a person makes it a person, and the page stays", async ({ page, request }) => {
  const [a] = await unlinkedAccounts(request);
  expect(a).toBeTruthy();
  try {
    await openPage(page, { name: "Creators", path: "/creators" });
    // In the card's ⋯ menu ("More for @handle"), with Review, Preset… and the switches.
    const label = `More for @${a.handle}`;
    const card = page.locator(".creator-card").filter({ has: page.getByRole("button", { name: label, exact: true }) });
    await (await menuItem(page, card, label, "Make a person")).click();
    const dialog = page.getByRole("alertdialog");
    await expect(dialog).toContainText(`Make @${a.handle} a person`);
    const field = dialog.getByRole("textbox", { name: "Name" });
    await expect(field).toBeFocused();
    await expect(field).not.toHaveValue("");
    const name = await field.inputValue();
    await dialog.getByRole("button", { name: "Create person" }).click();
    await expect(dialog).toHaveCount(0);
    await expect(page.locator(".toast", { hasText: new RegExp(`@${a.handle} is now a person|${name} made`) })).toBeVisible();
    await expect(page).toHaveURL(/\/creators$/);
    // Under People now, out of the accounts not linked.
    await expect(card).toHaveCount(0);
    await expect(page.locator(".person-card", { hasText: name })).toHaveCount(1);
    expect((await unlinkedAccounts(request)).some(isAccount(a))).toBe(false);
    await idle(page);
  } finally {
    await deletePeopleOf(request, [a]);
  }
});

// A person with many accounts: their card shows one line of at most four
// platform chips and a "+n" (lib/people accountChips), each the platform's
// icon, "×n" for several, its title naming its accounts: no handle cut to
// "@ju…" (#259). Both views, 1280 and 1440 wide. Two people invented in
// /api/people's answer (page.route: nothing is written).
// #294: the demo's three "Juniper Vale" accounts. Making a person of one
// offers the other two, ticked; one left out says "Link to …?" on its card.
test("Creators: Make a person offers the same-name accounts, ticked; one left out offers Link to them", async ({ page, request }) => {
  const juniper = (await unlinkedAccounts(request)).filter(a => ["juniper.makes", "juni.vale", "junipervale"].includes(a.handle));
  expect(juniper.length, "the demo's three Juniper Vale accounts, linked to nobody").toBe(3);
  try {
    await openPage(page, { name: "Creators", path: "/creators" });
    const cardOf = handle => page.locator(".creator-card").filter({ has: page.getByRole("button", { name: `More for @${handle}`, exact: true }) });
    await (await menuItem(page, cardOf("juniper.makes"), "More for @juniper.makes", "Make a person")).click();
    const dialog = page.getByRole("alertdialog");
    const also = dialog.getByRole("group", { name: "Same name, also link" });
    for (const h of ["juni.vale", "junipervale"]) await expect(also.getByRole("checkbox", { name: new RegExp(`@${h.replace(".", "\\.")}\\b`) })).toBeChecked();
    await expect(dialog).toContainText("3 accounts get linked");
    await also.getByRole("checkbox", { name: /@junipervale\b/ }).uncheck();
    await expect(dialog).toContainText("2 accounts get linked");
    const name = await dialog.getByRole("textbox", { name: "Name" }).inputValue();
    await dialog.getByRole("button", { name: "Create person" }).click();
    await expect(dialog).toHaveCount(0);
    await expect(page.locator(".toast", { hasText: `${name} made, with 2 accounts` })).toBeVisible();
    await expect(cardOf("juni.vale")).toHaveCount(0);

    // The one left out points at them, and links in one click.
    const left = cardOf("junipervale");
    const linkTo = left.getByRole("button", { name: `Link to ${name}?` });
    await expect(linkTo).toBeVisible();
    await linkTo.click();
    await expect(page.locator(".toast", { hasText: `@junipervale linked to ${name}` })).toBeVisible();
    await expect(left).toHaveCount(0);
    expect((await unlinkedAccounts(request)).filter(a => juniper.some(j => isAccount(j)(a)))).toEqual([]);
    await idle(page);
  } finally {
    await deletePeopleOf(request, juniper);
  }
});

// #294: every schedule paused is said once, above the Sources rows, with
// Resume; the rows keep their interval only.
test("Creators: Schedules are paused, said once above Sources, with Resume", async ({ page, request }) => {
  const set = async v => expect((await request.post("/api/config", { headers: H, data: { schedules_paused: v } })).ok()).toBe(true);
  await set(true);
  try {
    await openPage(page, { name: "Creators", path: "/creators" });
    const fold = page.locator(".creators-manage-btn");
    if (await fold.getAttribute("aria-expanded") !== "true") await fold.click();
    const note = page.locator(".sources-paused");
    await expect(note).toHaveCount(1);
    await expect(note).toContainText("Schedules are paused");
    await expect(page.locator(".source-list")).not.toContainText("all schedules paused");
    await note.getByRole("button", { name: "Resume" }).click();
    await expect(note).toHaveCount(0);
    expect((await (await request.get("/api/config", { headers: H })).json()).schedules_paused).toBe(false);
    await idle(page);
  } finally {
    await set(false);
  }
});

test("Creators: a card's accounts stay on one line, one chip per platform, the rest in +n", async ({ page }) => {
  const tag = "E2E accounts";
  const acc = (platform, handle) => ({ platform, id: `e2e-${handle}`, handle, name: handle, count: 1, bytes: 10,
    aliases: [], handles: [], names: [] });
  const many = [
    acc("instagram", "ig.one"), acc("twitter", "tw.one"), acc("instagram", "ig.two"), acc("tiktok", "tt.one"),
    acc("instagram", "ig.three"), acc("youtube", "yt.one"), acc("bluesky", "bs.one"), acc("bluesky", "bs.two"),
  ];
  const three = [acc("instagram", "a.first"), acc("instagram", "a.second"), acc("tiktok", "a.third")];
  const person = (id, name, accounts) => ({ id, name, accounts, count: accounts.length, bytes: 10 * accounts.length,
    avatar: null, country: "", gender: "", labels: [], no_sync: false, notes: "", newest: 1700000000,
    platforms: [...new Set(accounts.map(a => a.platform))] });
  await page.route(url => url.pathname === "/api/people", async route => {
    const res = await route.fetch();
    await route.fulfill({ response: res, json: [...(await res.json()),
      person(990001, `${tag} many`, many), person(990002, `${tag} three`, three)] });
  });
  await openPage(page, { name: "Creators", path: "/creators" });
  await page.getByRole("textbox", { name: "Search creators, accounts and links" }).fill(tag);
  const card = name => page.locator(".person-card", { hasText: `${tag} ${name}` }).locator(".person-chips");
  for (const width of [1440, 1280]) {
    await page.setViewportSize({ width, height: 900 });
    for (const view of ["Portraits", "Compact"]) {
      await page.getByRole("group", { name: "Show people as" }).getByRole("button", { name: view }).click();
      const chips = card("many").locator(".platform-chip");
      await expect(chips).toHaveText(["×3", "", "", "", "+2"]);
      await expect(chips.nth(0)).toHaveAttribute("title", "Instagram: @ig.one, @ig.two, @ig.three");
      await expect(chips.nth(1)).toHaveAttribute("title", "X @tw.one");
      await expect(chips.nth(3)).toHaveAttribute("title", "YouTube @yt.one");
      await expect(chips.nth(4)).toHaveAttribute("title", "Bluesky @bs.one, Bluesky @bs.two");
      await expect(card("three").locator(".platform-chip")).toHaveText(["×2", ""]);
      await expect(card("three").locator(".platform-chip").nth(1)).toHaveAttribute("title", "TikTok @a.third");
      // One line, the "×n" and "+n" whole, inside the card.
      for (const name of ["many", "three"]) {
        const line = await card(name).evaluate(el => {
          const box = el.getBoundingClientRect();
          return [...el.children].map(c => {
            const r = c.getBoundingClientRect();
            return { top: Math.round(r.top), inside: r.left >= box.left - 0.5 && r.right <= box.right + 0.5,
                     whole: c.scrollWidth <= c.clientWidth + 1 || !c.matches(".is-group, .is-more") };
          });
        });
        expect(new Set(line.map(c => c.top)).size, `${name}, ${view} at ${width}`).toBe(1);
        expect(line.every(c => c.inside && c.whole), `${name}, ${view} at ${width}`).toBe(true);
      }
    }
  }
  await idle(page);
});

// Select mode in Portraits: the whole card is one button, its count line
// included (a click there toggles it), with nothing interactive inside it;
// shift-click selects the cards between. Three people made for the test,
// deleted after.
test("Creators: in Portraits, a click anywhere on a card selects it, shift-click a range", async ({ page, request }) => {
  const tag = `E2E select ${Date.now()}`;
  const ids = [];
  try {
    for (const n of ["a", "b", "c"]) {
      const r = await (await request.post("/api/people", { headers: H, data: { name: `${tag} ${n}` } })).json();
      ids.push(r.person.id);
    }
    await openPage(page, { name: "Creators", path: "/creators" });
    const portraits = page.getByRole("group", { name: "Show people as" }).getByRole("button", { name: "Portraits" });
    await portraits.click();
    await expect(portraits).toHaveAttribute("aria-pressed", "true");
    await page.getByRole("textbox", { name: "Search creators, accounts and links" }).fill(tag);
    const cards = page.locator(".person-card.is-portrait", { hasText: tag });
    await expect(cards).toHaveCount(3);
    await page.getByRole("button", { name: "Select", exact: true }).click();
    const mains = cards.locator("> button.creator-main");
    await expect(mains).toHaveCount(3);
    // The count line is inside the card's button, and nothing interactive is.
    await expect(cards.locator("> .person-stats")).toHaveCount(0);
    await expect(mains.locator(".person-stats")).toHaveCount(3);
    await expect(mains.locator("a, button, input, [tabindex]")).toHaveCount(0);
    // A click on the first card's count, then shift on the last one's: all three.
    await cards.nth(0).locator(".person-stats").click();
    await expect(mains.nth(0)).toHaveAttribute("aria-pressed", "true");
    await expect(mains.nth(1)).toHaveAttribute("aria-pressed", "false");
    await cards.nth(2).locator(".person-stats").click({ modifiers: ["Shift"] });
    for (let i = 0; i < 3; i++) await expect(mains.nth(i)).toHaveAttribute("aria-pressed", "true");
    // Again on a count: that card only goes.
    await cards.nth(1).locator(".person-stats").click();
    await expect(mains.nth(1)).toHaveAttribute("aria-pressed", "false");
    await expect(mains.nth(0)).toHaveAttribute("aria-pressed", "true");
    await page.keyboard.press("Escape");
    await expect(cards.locator("> a.creator-main")).toHaveCount(3);
    await idle(page);
  } finally {
    for (const id of ids) await request.delete(`/api/people/${id}`, { headers: H });
  }
});

test("Creators: One person each makes a person per selected account", async ({ page, request }) => {
  const chosen = (await unlinkedAccounts(request)).slice(0, 2);
  expect(chosen).toHaveLength(2);
  try {
    await openPage(page, { name: "Creators", path: "/creators" });
    await page.getByRole("button", { name: "Select", exact: true }).click();
    const bar = page.getByRole("toolbar", { name: "Selection" });
    const each = bar.getByRole("button", { name: "One person each" });
    await expect(each).toBeDisabled();
    const cardOf = a => page.locator(".creator-card:not(.person-card)", { hasText: `@${a.handle}` })
      .locator("button.creator-main");
    await cardOf(chosen[0]).click();
    // One account: the merge button says what it does.
    await expect(bar.getByRole("button", { name: "Make a person" })).toBeEnabled();
    await expect(each).toBeEnabled();
    await cardOf(chosen[1]).click();
    await expect(bar.getByRole("button", { name: "Merge into one person" })).toBeEnabled();
    await each.click();
    const dialog = page.getByRole("alertdialog");
    await expect(dialog).toContainText("Make 2 people?");
    await dialog.getByRole("button", { name: "Create people" }).click();
    await expect(dialog).toHaveCount(0);
    await expect(page.locator(".toast", { hasText: "2 people made." })).toBeVisible();
    await expect(bar).toHaveCount(0);
    const left = await unlinkedAccounts(request);
    const people = await (await request.get("/api/people", { headers: H })).json();
    for (const a of chosen) {
      expect(left.some(isAccount(a))).toBe(false);
      expect(people.filter(p => p.accounts.length === 1 && p.accounts.some(isAccount(a)))).toHaveLength(1);
    }
    await idle(page);
  } finally {
    await deletePeopleOf(request, chosen);
  }
});

// A person's About: a read-only line until Edit; then a gender preset,
// one typed (Enter saves), a country picked from the keyboard, a label
// (Enter on the empty field saves), each save closing the form back to the
// line. Creators then filters by each, and its text box finds the label.
// The person is made for the test and deleted after.
test("Person: gender, country and a label, and Creators filters by them", async ({ page, request }) => {
  const name = `E2E about ${Date.now()}`;
  const label = `e2e-label-${Date.now()}`;
  const r = await (await request.post("/api/people", { headers: H, data: { name } })).json();
  const pid = r.person.id;
  const about = async () => (await (await request.get(`/api/people/${pid}`, { headers: H })).json());
  try {
    await page.goto(`/people/${pid}`);
    await expect(page.locator("h2.page-title")).toHaveText(name);
    await idle(page);
    const section = page.locator(".person-about");
    const save = section.getByRole("button", { name: "Save", exact: true });
    const presets = section.getByRole("group", { name: "Gender presets" });
    const edit = section.getByRole("button", { name: `Edit about ${name}` });
    await expect(section).toContainText("No other names, gender, country or labels yet.");
    await expect(presets).toHaveCount(0);

    await edit.click();
    await presets.getByRole("button", { name: "Female" }).click();
    await expect(presets.getByRole("button", { name: "Female" })).toHaveAttribute("aria-pressed", "true");
    await save.click();
    await expect(save).toHaveCount(0);
    expect((await about()).gender).toBe("Female");
    await expect(section.locator(".about-facts")).toHaveText("Female");
    await expect(edit).toBeFocused();                          // the form closed back to its button

    await edit.click();
    const gender = section.getByLabel("Gender", { exact: true });
    await gender.fill("Genderfluid");
    await expect(presets.getByRole("button", { name: "Female" })).toHaveAttribute("aria-pressed", "false");
    await gender.press("Enter");
    await expect(save).toHaveCount(0);
    expect((await about()).gender).toBe("Genderfluid");

    await edit.click();
    const country = section.getByRole("combobox", { name: "Country" });
    await country.fill("fran");
    await expect(page.getByRole("option").first()).toContainText("France");
    await country.press("Enter");
    await expect(country).toHaveValue(/France/);
    const add = section.getByRole("combobox", { name: "Add a label…" });
    await add.fill(label);
    await add.press("Enter");
    await expect(section.locator(".label-chip", { hasText: label })).toBeVisible();
    await add.press("Enter");                                  // empty: saves the country and the label
    await expect(save).toHaveCount(0);
    const saved = await about();
    expect([saved.country, saved.labels]).toEqual(["FR", [label]]);
    await expect(section.locator(".about-facts")).toHaveText("Genderfluid · 🇫🇷 France");
    // Cancel puts back what was typed.
    await edit.click();
    await section.getByLabel("Gender", { exact: true }).fill("Something else");
    await section.getByRole("button", { name: "Cancel" }).click();
    await expect(section.locator(".about-facts")).toHaveText("Genderfluid · 🇫🇷 France");
    await idle(page);

    // The label's chip opens Creators filtered by it.
    await section.locator(".label-chip a", { hasText: label }).click();
    await expect(page).toHaveURL(new RegExp(`/creators\\?label=${label}$`));
    const cards = page.locator(".person-card");
    await expect(cards).toHaveCount(1);
    await expect(cards.first()).toContainText(name);
    await expect(cards.first().locator(".person-flag")).toHaveAttribute("aria-label", "France");
    await expect(page.locator(".creator-card:not(.person-card)")).toHaveCount(0);   // accounts have no label
    const filters = page.getByRole("group", { name: "Filter people" });
    await filters.getByLabel("Gender").selectOption({ label: "Genderfluid (1)" });
    await filters.getByLabel("Country").selectOption({ label: "🇫🇷 France (1)" });
    await expect(cards).toHaveCount(1);
    await filters.getByLabel("Gender").selectOption("none");
    await expect(cards).toHaveCount(0);
    await expect(page.locator(".empty", { hasText: "No person or account matches." })).toBeVisible();
    await filters.getByRole("button", { name: "Clear filters" }).click();
    await expect(page).toHaveURL(/\/creators$/);
    expect(await cards.count()).toBeGreaterThan(1);

    // The text box matches labels and countries too.
    const box = page.getByRole("textbox", { name: "Search creators, accounts and links" });
    await box.fill(label);
    await expect(cards).toHaveCount(1);
    await box.fill(`france ${name}`);
    await expect(cards).toHaveCount(1);
    await idle(page);
  } finally {
    await request.delete(`/api/people/${pid}`, { headers: H });
  }
});

// A person's picture: one uploaded from the ⋯ menu (a picture drawn in
// the page, framed by a drag), shown as a 112px circle on their page, a 2:3
// portrait on their Creators card (in Portraits), round in Compact, the view kept through
// a reload; then one of their posts' pictures; then Remove, back to the
// letter. The person, made for the test with an account linked to nobody,
// is deleted after (and their picture's files with them).
test("Person: upload a picture, pick one from a post, remove it", async ({ page, request }) => {
  const [a] = (await unlinkedAccounts(request)).filter(x => x.count > 0);
  expect(a).toBeTruthy();
  const name = `E2E picture ${Date.now()}`;
  const r = await (await request.post("/api/people", { headers: H, data: { name, accounts: [{ platform: a.platform, id: a.id }] } })).json();
  const pid = r.person.id;
  const person = async () => (await (await request.get(`/api/people/${pid}`, { headers: H })).json());
  const loaded = img => img.evaluate(el => el.complete && el.naturalWidth > 0);
  // A box 2:3 (to a pixel), at least ``min`` px wide.
  const portrait = async (el, min) => {
    const b = await el.boundingBox();
    expect(b.width).toBeGreaterThanOrEqual(min);
    expect(Math.abs(b.height - b.width * 1.5)).toBeLessThanOrEqual(1.5);
  };
  try {
    await page.goto(`/people/${pid}`);
    await expect(page.locator("h2.page-title")).toHaveText(name);
    await idle(page);
    const bar = page.locator(".person-banner");
    const circle = async el => {
      const b = await el.boundingBox();
      expect([Math.round(b.width), Math.round(b.height)]).toEqual([112, 112]);
    };
    const pictureItem = async label => {
      const menu = await openMenu(page, page.locator(".page-head"), `More for ${name}`);
      await menu.getByRole("menuitem", { name: label }).click();
    };
    await expect(bar.locator(".avatar-letter")).toHaveAttribute("data-letter", "E");
    await circle(bar.locator(".avatar-letter"));                     // the placeholder: a 112px circle
    // Beside the main handle and About, under the title.
    const [pic, about] = [await bar.locator(".avatar-letter").boundingBox(), await bar.locator(".person-about").boundingBox()];
    expect(pic.x + pic.width).toBeLessThan(about.x);
    expect((await page.locator("h2.page-title").boundingBox()).y).toBeLessThan(pic.y);

    // Upload: a 600x400 picture, half red, half blue, made by a canvas.
    await pictureItem("Add picture");
    const dialog = page.getByRole("alertdialog");
    await expect(dialog).toContainText(`${name}'s picture`);
    const png = await page.evaluate(() => {
      const c = document.createElement("canvas");
      c.width = 600; c.height = 400;
      const g = c.getContext("2d");
      g.fillStyle = "#d01010"; g.fillRect(0, 0, 300, 400);
      g.fillStyle = "#1010d0"; g.fillRect(300, 0, 300, 400);
      return c.toDataURL("image/png").split(",")[1];
    });
    await dialog.getByLabel("Picture file").setInputFiles({ name: "me.png", mimeType: "image/png", buffer: Buffer.from(png, "base64") });
    const view = dialog.getByRole("group", { name: /^Crop/ });
    await expect(view.locator("img")).toBeVisible();
    // Measured once the dialog's rise (a 0.98 scale at first) has ended.
    const frame = async () => { const b = await view.boundingBox(); return [Math.round(b.width), Math.round(b.height)]; };
    await expect.poll(frame).toEqual([200, 300]);                                      // the frame is 2:3
    const box = await view.boundingBox();
    await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
    await page.mouse.down();
    await page.mouse.move(box.x + box.width / 2 + 60, box.y + box.height / 2, { steps: 4 });   // towards the red half
    await page.mouse.up();
    await dialog.getByRole("button", { name: "Save picture" }).click();
    await expect(dialog).toHaveCount(0);
    await expect(page.locator(".toast", { hasText: "Picture saved." })).toBeVisible();
    const uploaded = (await person()).avatar;
    expect(uploaded).toMatch(/^[0-9a-f]{20}$/);
    const big = bar.locator("img.avatar-img");
    await expect(big).toHaveAttribute("src", `/media/avatars/${uploaded}-300.webp`);
    await expect.poll(() => loaded(big)).toBe(true);
    await circle(big);
    // The full-size file: 2:3, never enlarged.
    expect((await request.get(`/media/avatars/${uploaded}.webp`)).status()).toBe(200);
    await idle(page);

    // On their Creators card: a portrait in Portraits, the letter's round
    // place in Compact; the view kept through a reload. (Not chosen yet,
    // the view follows how many people have a picture, #259: chosen here.)
    const filtered = async () => {
      await page.getByRole("textbox", { name: "Search creators, accounts and links" }).fill(name);
      await expect(page.locator(".person-card", { hasText: name })).toHaveCount(1);
    };
    await page.goto("/creators");
    await filtered();
    const card = page.locator(".person-card", { hasText: name });
    const views = page.getByRole("group", { name: "Show people as" });
    await views.getByRole("button", { name: "Portraits" }).click();
    await expect(views.getByRole("button", { name: "Portraits" })).toHaveAttribute("aria-pressed", "true");
    const tall = card.locator("img.avatar-img");
    await expect(tall).toHaveAttribute("src", `/media/avatars/${uploaded}-300.webp`);
    await expect(tall).toHaveAttribute("loading", "lazy");
    await expect.poll(() => loaded(tall)).toBe(true);
    await portrait(tall, 150);
    // The card's buttons sit clear of its count.
    const count = await card.locator(".creator-count").boundingBox();
    for (const b of await card.locator(".portrait-actions .icon-btn").all()) {
      const r = await b.boundingBox();
      expect(r.x >= count.x + count.width || r.y >= count.y + count.height || r.y + r.height <= count.y).toBe(true);
    }
    await views.getByRole("button", { name: "Compact" }).click();
    const small = card.locator("img.avatar-img");
    await expect(small).toHaveAttribute("src", `/media/avatars/${uploaded}-96.webp`);
    await expect.poll(() => loaded(small)).toBe(true);
    const size = await small.boundingBox();
    expect([Math.round(size.width), Math.round(size.height)]).toEqual([36, 36]);
    await page.reload();
    await filtered();
    await expect(views.getByRole("button", { name: "Compact" })).toHaveAttribute("aria-pressed", "true");
    await expect(small).toHaveAttribute("src", `/media/avatars/${uploaded}-96.webp`);
    await views.getByRole("button", { name: "Portraits" }).click();
    await page.reload();
    await filtered();
    await expect(views.getByRole("button", { name: "Portraits" })).toHaveAttribute("aria-pressed", "true");
    await expect(tall).toHaveAttribute("src", `/media/avatars/${uploaded}-300.webp`);
    await idle(page);

    // One of their posts' pictures, cropped in the middle.
    await page.goto(`/people/${pid}`);
    await expect(page.locator("h2.page-title")).toHaveText(name);
    await pictureItem("Change picture");
    await dialog.locator(".avatar-media").first().click();
    await expect(view.locator("img")).toBeVisible();
    await dialog.getByRole("button", { name: "Save picture" }).click();
    await expect(dialog).toHaveCount(0);
    await expect.poll(async () => (await person()).avatar).not.toBe(uploaded);
    const picked = (await person()).avatar;
    expect(picked).toMatch(/^[0-9a-f]{20}$/);
    await expect(big).toHaveAttribute("src", `/media/avatars/${picked}-300.webp`);
    // The uploaded one is no one's now: gone.
    expect((await request.get(`/media/avatars/${uploaded}.webp`)).status()).toBe(404);
    await idle(page);

    // Remove: the letter again.
    await pictureItem("Change picture");
    await dialog.getByRole("button", { name: "Remove picture" }).click();
    await expect(dialog).toHaveCount(0);
    await expect(page.locator(".toast", { hasText: "Picture removed." })).toBeVisible();
    await expect(bar.locator(".avatar-letter")).toBeVisible();
    await expect(bar.locator("img.avatar-img")).toHaveCount(0);
    expect((await person()).avatar).toBeNull();
    await idle(page);
  } finally {
    await request.delete(`/api/people/${pid}`, { headers: H });
  }
});
