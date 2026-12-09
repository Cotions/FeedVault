// Phone, 375x812 with touch: no page scrolls sideways, the menu drawer,
// Review's bar, the Feed's folded filters, Storage's cards, and a person's
// rating stars.
import { test, expect, PAGES, openPage, keepTrashUndo, fakeDecisions, underToasts, stressData } from "./fixtures.js";

test.describe("no page scrolls sideways", () => {
  for (const p of PAGES) {
    test(p.name, async ({ page }) => {
      await openPage(page, p);
      // Against the emulated width too: a mobile viewport can widen to fit
      // what overflows, and innerWidth with it.
      const width = page.viewportSize().width;
      const m = await page.evaluate(() => ({ scrollWidth: document.documentElement.scrollWidth,
        clientWidth: document.documentElement.clientWidth, innerWidth: window.innerWidth }));
      expect(m.innerWidth).toBe(width);
      expect(m.scrollWidth).toBeLessThanOrEqual(m.clientWidth);
      expect(m.scrollWidth).toBeLessThanOrEqual(width);
    });
  }
});

test("the menu drawer opens, takes focus, closes on Escape and on a link", async ({ page }) => {
  await openPage(page, PAGES[0]);
  const menu = page.locator(".nav-menu-btn");
  const nav = page.locator("#main-nav");
  const focusInNav = () => page.evaluate(() => document.getElementById("main-nav").contains(document.activeElement));

  await expect(menu).toHaveAttribute("aria-expanded", "false");
  await menu.tap();
  await expect(menu).toHaveAttribute("aria-expanded", "true");
  await expect(nav).toHaveClass(/\bis-open\b/);
  await expect(nav.getByRole("link", { name: "Feed", exact: true })).toBeInViewport();
  await expect.poll(focusInNav).toBe(true);

  await page.keyboard.press("Escape");
  await expect(menu).toHaveAttribute("aria-expanded", "false");
  await expect(nav).not.toHaveClass(/\bis-open\b/);
  await expect(menu).toBeFocused();

  await menu.tap();
  await expect(nav).toHaveClass(/\bis-open\b/);
  await nav.getByRole("link", { name: "Overview", exact: true }).tap();
  await expect(page).toHaveURL(/\/storage$/);
  await expect(nav).not.toHaveClass(/\bis-open\b/);
  await expect(menu).toHaveAttribute("aria-expanded", "false");
  await expect(page.getByRole("heading", { level: 2, name: "Overview", exact: true })).toBeVisible();
});

// #149: no keyboard to press "/" on: the search box shows no "/" hint.
test("the header search shows no \"/\" hint on a touch screen", async ({ page }) => {
  await openPage(page, PAGES[0]);
  expect(await page.evaluate(() => matchMedia("(hover: none)").matches)).toBe(true);
  await expect(page.locator("input.header-search")).toBeVisible();
  await expect(page.locator("kbd.search-kbd")).toBeHidden();
});

test("Review: Keep is on screen without a scroll; keep, trash and undo by tap", async ({ page }) => {
  await openPage(page, { name: "Review", path: "/review" });
  const bar = page.locator(".review-actions");
  const keep = bar.getByRole("button", { name: /^Keep/ });
  expect(await page.evaluate(() => window.scrollY)).toBe(0);
  await expect(keep).toBeInViewport({ ratio: 1 });
  await keepTrashUndo(page, {
    keep: () => keep.tap(),
    trash: () => bar.getByRole("button", { name: /^Trash post/ }).tap(),
    undo: () => bar.getByRole("button", { name: /^Undo/ }).tap(),
  });
});

// #121: a toast after a bulk action shows above the selection bar.
test("Feed: a toast after Keep leaves the selection bar's buttons free", async ({ page }) => {
  await fakeDecisions(page);
  await openPage(page, PAGES[0]);
  await page.locator(".page-head .select-toggle").tap();
  await page.locator("article.post-card").first().tap();
  await page.locator(".select-bar").getByRole("button", { name: "Keep", exact: true }).tap();
  await expect(page.locator(".toast")).toBeVisible();
  expect(await underToasts(page, ".select-bar button")).toEqual([]);
  await expect(page.locator(".toast")).toBeVisible();   // checked while it showed
});

test("the Feed's filters fold behind their toggle, and count what is set", async ({ page }) => {
  await openPage(page, PAGES[0]);
  const toggle = page.locator(".feed-filters .filters-toggle");
  const scope = page.locator("#feed-scope");
  await expect(toggle).toBeVisible();
  await expect(toggle).toHaveAttribute("aria-expanded", "false");
  await expect(scope).toBeHidden();
  await expect(toggle.locator(".chip")).toHaveCount(0);

  // Folded, the first post starts high on the screen.
  const post = page.locator("article.post-card").first();
  await expect(post).toBeVisible();
  expect((await post.boundingBox()).y).toBeLessThan(300);

  await toggle.tap();
  await expect(toggle).toHaveAttribute("aria-expanded", "true");
  await expect(scope).toBeVisible();

  await scope.locator("label.filter", { hasText: "Kind" }).locator("select").selectOption("video");
  await expect(page).toHaveURL(/[?&]kind=video\b/);
  await expect(toggle.locator(".chip")).toHaveText("1");
  await expect(toggle).toHaveAttribute("aria-expanded", "true");
  await expect(scope).toBeVisible();
});

test("Overview › Per creator: one card per row, none scrolls sideways", async ({ page }) => {
  await openPage(page, { name: "Overview", path: "/storage" });
  const rows = page.locator(".storage-table tbody tr");
  await expect(rows.first()).toBeVisible();
  const cards = await rows.evaluateAll(trs => trs.map(tr => ({
    display: getComputedStyle(tr).display,
    label: getComputedStyle(tr.querySelector("td:not(.cell-main)"), "::before").content,
    scrollWidth: tr.scrollWidth,
    clientWidth: tr.clientWidth,
    cells: [...tr.querySelectorAll("td")].map(td => ({ scrollWidth: td.scrollWidth, clientWidth: td.clientWidth })),
  })));
  expect(cards.length).toBeGreaterThan(1);
  for (const c of cards) {
    expect(c.display).not.toBe("table-row");
    expect(c.label).not.toBe("none");               // its label / value pairs
    expect(c.scrollWidth).toBeLessThanOrEqual(c.clientWidth);
    for (const cell of c.cells) expect(cell.scrollWidth).toBeLessThanOrEqual(cell.clientWidth);
  }
  const wrap = await page.locator(".storage-table").evaluate(t => {
    const w = t.closest(".table-wrap");
    return { scrollWidth: w.scrollWidth, clientWidth: w.clientWidth };
  });
  expect(wrap.scrollWidth).toBeLessThanOrEqual(wrap.clientWidth);
});

test("a person's rating on a phone (390 and 375 wide): the stars fit, a tap rates", async ({ page, request }) => {
  const H = { "X-FeedVault": "1" };
  const S = stressData();
  try {
    await request.post(`/api/people/${S.person}`, { headers: H, data: { rating: 7 } });
    for (const width of [390, 375]) {
      await page.setViewportSize({ width, height: 844 });
      await page.goto(`/people/${S.person}`);
      const stars = page.getByRole("slider", { name: "Rating: 3.5 of 5" });
      await stars.scrollIntoViewIfNeeded();
      await expect(stars).toBeInViewport({ ratio: 1 });
      const m = await page.locator(".about-rating").evaluate(el => {
        const line = el.querySelector(".about-rating-line");
        const s = el.querySelector(".rating-input").getBoundingClientRect();
        const t = line.querySelector(".creator-sub").getBoundingClientRect();
        return {
          line: [line.scrollWidth, line.clientWidth],
          page: [document.documentElement.scrollWidth, document.documentElement.clientWidth],
          starsRight: s.right, starsHeight: s.height, textLeft: t.left, textRight: t.right,
          field: el.getBoundingClientRect().right,
        };
      });
      expect(m.line[0]).toBeLessThanOrEqual(m.line[1]);              // nothing wider than its row
      expect(m.page[0]).toBeLessThanOrEqual(m.page[1]);              // no sideways scroll
      expect(m.textLeft).toBeGreaterThanOrEqual(m.starsRight);       // "3.5 of 5" beside the stars, not over them
      expect(m.textRight).toBeLessThanOrEqual(m.field + 0.5);
      expect(m.starsHeight).toBeGreaterThanOrEqual(24);
    }
    // A tap on the right half of the fifth star: five stars.
    const box = await page.locator(".rating-input").boundingBox();
    await page.touchscreen.tap(box.x + box.width - 6, box.y + box.height / 2);
    await expect(page.getByRole("slider", { name: "Rating: 5 of 5" })).toBeVisible();
  } finally {
    await request.post(`/api/people/${S.person}`, { headers: H, data: { rating: null } });
  }
});

// #238: on a phone, Mark all seen and Select share the title's row (Mark
// all seen as its icon, named for screen readers), and Sort reads "Newest
// posted" beside Filters. On a creator's feed Sort takes a row of its own
// rather than being cut to a letter. The new count is faked.
test("Feed: one row for the title and its buttons, Sort never cut off", async ({ page }) => {
  await page.route(url => url.pathname === "/api/jobs", async route => {
    const res = await route.fetch();
    await route.fulfill({ response: res, json: { ...(await res.json()), new: 3, new_until: 1700000000 } });
  });
  await openPage(page, PAGES[0]);
  const head = page.locator(".page-head");
  const seen = head.getByRole("button", { name: "Mark all seen" });
  await expect(seen).toBeVisible();
  const top = async loc => Math.round((await loc.boundingBox()).y);
  expect(await top(seen)).toBe(await top(head.getByRole("button", { name: "Select", exact: true })));
  expect((await seen.boundingBox()).y).toBeLessThan((await head.locator(".page-title").boundingBox()).y + 20);
  const sort = page.locator(".feed-filters .filter-sort select");
  await expect(sort.locator("option:checked")).toHaveText("Newest posted");
  const fits = () => sort.evaluate(el => el.scrollWidth <= el.clientWidth + 1 && el.getBoundingClientRect().width >= 140);
  expect(await fits()).toBe(true);

  const S = stressData();
  await page.goto(`/?platform=${S.post.platform}&author=${encodeURIComponent(S.author.id)}`);
  await expect(page.locator("article.post-card").first()).toBeVisible();
  await expect(head.getByRole("link", { name: "All posts" })).toBeVisible();
  expect(await fits()).toBe(true);
});
