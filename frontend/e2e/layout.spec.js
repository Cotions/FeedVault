// Desktop layout checks: every page in the nav, a post, a creator, a person
// and a collection page, each Settings tab and the dialogs reachable without
// a real tool, at 1024x768, 1280x800, 1440x900 and 1920x1080 (project
// "layout"), and at 1440x900 zoomed to 125% (project "layout-zoom": a
// 1152x720 CSS viewport at a device pixel ratio of 1.25, which is what the
// browser's own zoom gives a page). The rules (fixtures.js's
// findLayoutProblems): no overlap, no clipped text without a title, no
// control off screen, no sideways page scroll, no button or link under
// 24x24 px. The demo has the stress cases of make_demo.py --stress and
// stress.js: a 60-character creator, 15 tags, long names and paths.
import fs from "node:fs";
import { test, expect, PAGES, openPage, stressData, stillPage, checkLayout, formatFindings, settle, idle, fakeBioImport,
  openBioImport, openAddLink, openFilters, fakeOpenLinks, fakeVideoLengths } from "./fixtures.js";
import { STRESS_PERSON } from "./stress.js";

const SIZES = [
  { label: "1024x768", width: 1024, height: 768 },
  { label: "1280x800", width: 1280, height: 800 },
  { label: "1440x900", width: 1440, height: 900 },
  { label: "1920x1080", width: 1920, height: 1080 },
];
const ZOOMED = [{ label: "1440x900@125%", width: 1152, height: 720 }];
const sizesFor = testInfo => (testInfo.project.name === "layout-zoom" ? ZOOMED : SIZES);

// FEEDVLT_E2E_SHOTS=<dir>: a screenshot of each view at 1440x900, no
// outline, for before / after comparisons (a page in full, a dialog as seen).
const SHOTS = process.env.FEEDVLT_E2E_SHOTS;

// Checks the view at every size of the project (or at ``sizes``); fails once, with every finding.
async function checkSizes(page, testInfo, view, { scope = null, sizes = sizesFor(testInfo) } = {}) {
  const found = [];
  for (const s of sizes) {
    await page.setViewportSize({ width: s.width, height: s.height });
    await settle(page);
    if (SHOTS && s.label === "1440x900") {
      await page.evaluate(() => window.scrollTo(0, 0));
      await page.screenshot({ path: `${SHOTS}/${view.replace(/[^\w-]+/g, "_")}.png`, fullPage: !scope });
    }
    found.push(...await checkLayout(page, testInfo, { view, size: s.label, scope }));
  }
  if (found.length) {
    const file = testInfo.outputPath("findings.json");
    fs.writeFileSync(file, JSON.stringify(found, null, 1));
    await testInfo.attach("findings.json", { path: file, contentType: "application/json" });
  }
  expect(found.length, `layout findings:\n${formatFindings(found)}`).toBe(0);
}

// A page that is not in the nav: loaded once ``ready`` shows and no request is left.
async function openUrl(page, url, ready) {
  await page.goto(url);
  await expect(ready(page)).toBeVisible();
  await idle(page);
}

const S = stressData();

const VIEWS = [
  ...PAGES.map(p => ({ name: p.name, open: page => openPage(page, p) })),
  { name: "Review, stress post", open: page => openUrl(page, `/review?platform=${S.post.platform}&author=${encodeURIComponent(S.author.id)}`,
    pg => pg.locator(".review-open")) },
  // A re-review of the 60-character creator, its posts all shown as kept
  // before (the answers only: nothing is decided), for the "Kept" chip.
  { name: "Re-review, kept stress post", open: async page => {
    await page.route(url => url.pathname === "/api/posts", async route => {
      const response = await route.fetch();
      const json = await response.json();
      for (const p of json.posts || []) p.decision = "keep";
      await route.fulfill({ response, json });
    });
    await openUrl(page, `/review?platform=${S.post.platform}&author=${encodeURIComponent(S.author.id)}&again=1`,
      pg => pg.locator(".review-kept"));
  } },
  { name: "Post", open: page => openUrl(page, `/p/${S.post.platform}/${S.post.post_id}`, pg => pg.locator(".post-page-head")) },
  // Videos with their lengths (faked: the instance has no ffprobe): the
  // badge in each cover's corner, and on the first one's post page.
  { name: "Feed, video lengths", open: async page => {
    await fakeVideoLengths(page);
    await openUrl(page, "/?kind=video", pg => pg.locator(".post-length-badge").first());
  } },
  { name: "Post, video length", open: async page => {
    await fakeVideoLengths(page);
    await openUrl(page, "/?kind=video", pg => pg.locator(".post-length-badge").first());
    await page.locator("article.post-card:has(.post-length-badge) .post-cover").first().click();
    await expect(page.locator(".post-length")).toBeVisible();
    await idle(page);
  } },
  { name: "Creator", open: page => openUrl(page, `/?platform=${S.post.platform}&author=${encodeURIComponent(S.author.id)}`,
    pg => pg.locator("article.post-card").first()) },
  // Link rows: Copy and their ⋯ menu; the person's Links and Downloads sections.
  { name: "Person", open: async page => { await fakeOpenLinks(page); await openUrl(page, `/people/${S.person}`, pg => pg.locator("h2.page-title")); } },
  { name: "Collection", open: page => openUrl(page, `/collections/${S.collection}`, pg => pg.locator("h2.page-title")) },
  // One person's duplicates (#287): the long-named stress person, their
  // STRESSpost01 and its copy; the picker and Keep one in the head.
  { name: "Duplicates, one person", open: page => openUrl(page, `/duplicates?person=${S.person}`, pg => pg.locator("section.dup-group").first()) },
  { name: "Links, Unsorted", open: async page => {
    await fakeOpenLinks(page);
    await openUrl(page, "/links?person=none", pg => pg.locator(".link-menu").first());
  } },
  // The stress person's downloads, to do and done: the tab's two switches, each row's check.
  { name: "Links, Downloads", open: page => openUrl(page, "/links?download=all", pg => pg.locator(".link-done").first()) },
  { name: "Trash › History", open: page => openUrl(page, "/trash?view=history", pg => pg.locator(".trash-event, .trash-page .empty:not(:has-text('Loading'))").first()) },
  ...["profiles", "sync", "tools", "appearance", "about"].map(tab => ({
    name: `Settings › ${tab}`,
    open: page => openUrl(page, `/settings#${tab}`, pg => pg.locator(`.settings-tab[aria-current="page"][href$="#${tab}"]`)),
  })),
  // Its fold open, every field shown: a default in what /api/config answers (nothing is saved).
  { name: "Settings › Open links in", open: async page => {
    await fakeOpenLinks(page);
    await page.route(url => url.pathname === "/api/config", async route => {
      if (route.request().method() !== "GET") return route.fallback();
      const response = await route.fetch();
      await route.fulfill({ response, json: { ...(await response.json()), open_links: { browser: "firefox", profile: "work", private: true } } });
    });
    await openUrl(page, "/settings#open-links", pg => pg.locator("#open-links input[type=checkbox]:checked"));
  } },
];

test.describe("pages", () => {
  for (const v of VIEWS) {
    test(v.name, async ({ page }, testInfo) => {
      await v.open(page);
      await stillPage(page);
      await checkSizes(page, testInfo, v.name);
    });
  }
});

const DIALOGS = [
  {
    name: "Post › Trash post (confirm)",
    open: async page => {
      await openUrl(page, `/p/${S.post.platform}/${S.post.post_id}`, pg => pg.locator(".post-page-head"));
      await page.getByRole("button", { name: "Trash post" }).click();
    },
    scope: ".modal-overlay",
  },
  {
    name: "Post › Add to collection",
    open: async page => {
      await openUrl(page, `/p/${S.post.platform}/${S.post.post_id}`, pg => pg.locator(".post-page-head"));
      await page.getByRole("button", { name: /^Add to collection/ }).click();
      await expect(page.locator(".collection-pick-list")).toBeVisible();
    },
    scope: ".modal-overlay",
  },
  {
    name: "Feed › Tag selected posts",
    open: async page => {
      await openUrl(page, `/?platform=${S.post.platform}&author=${encodeURIComponent(S.author.id)}`, pg => pg.locator("article.post-card").first());
      await page.locator(".page-head .select-toggle").click();
      await page.locator("article.post-card").first().click();
      await page.getByRole("button", { name: /^Tag…/ }).click();
    },
    scope: ".modal-overlay",
  },
  {
    name: "Review › Keyboard shortcuts",
    open: async page => {
      await openPage(page, { name: "Review", path: "/review" });
      await page.keyboard.press("?");
    },
    scope: ".review-help",
  },
  {
    // The suggestions hang over the panel's buttons, cut off by no scrolling
    // box (Review's info panel scrolls): the last one the list shows without
    // scrolling is what a click there hits.
    name: "Review › Tag suggestions",
    open: async page => {
      await openPage(page, { name: "Review", path: "/review" });
      await page.keyboard.press("t");
      await page.getByRole("combobox", { name: "Tag this post…" }).fill("a");
      const list = page.locator(".tag-suggest");
      await expect(list.locator("li").first()).toBeVisible();
      expect(await list.evaluate(ul => {
        const bottom = ul.getBoundingClientRect().bottom;
        const li = [...ul.children].filter(x => x.getBoundingClientRect().bottom <= bottom).pop();
        const r = li.getBoundingClientRect();
        return li.contains(document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2));
      }), "the last suggestion in sight is on top, not cut off").toBe(true);
    },
    scope: ".tag-suggest",
  },
  {
    // Faked (fixtures.js): nothing is fetched. A long handle and a long name in the list.
    name: "Person › Link-in-bio import results",
    open: async page => {
      await fakeBioImport(page);
      await openUrl(page, `/people/${S.person}`, pg => pg.locator("h2.page-title"));
      await openBioImport(page);
      await page.getByRole("textbox", { name: "Link-in-bio page" }).fill("https://linktr.ee/somebody");
      await page.locator(".bio-import").getByRole("button", { name: "Import" }).click();
      await expect(page.locator(".bio-import-row").first()).toBeVisible();
      await idle(page);
    },
    scope: ".bio-import",
  },
  {
    // The demo's people (the stress person's long name among them) under
    // "Recent" and "Everyone else"; the clipboard is not read (refused).
    name: "Quick-add a link",
    open: async page => {
      await page.addInitScript(() => Object.defineProperty(navigator, "clipboard",
        { configurable: true, value: { readText: () => Promise.reject(new Error("refused")) } }));
      await openPage(page, { name: "Links", path: "/links" });
      await page.locator("body").press("Alt+l");
      await expect(page.locator(".person-pick-option").nth(1)).toBeVisible();
      await idle(page);
    },
    scope: ".modal-overlay",
  },
  {
    // #165 B: a card's picker, over the page under its Assign… (#261), on the demo's Unsorted links.
    name: "Links › Assign an Unsorted link",
    open: async page => {
      const assign = pg => pg.locator(".link-assign:not(.is-suggested)").first();
      await openUrl(page, "/links?person=none", assign);
      await assign(page).click();
      await expect(page.locator(".link-row.is-assigning .person-pick-option").first()).toBeVisible();
      await idle(page);
    },
    scope: ".link-assign-pop",
  },
  {
    name: "Links › Selection bar",
    open: async page => {
      await openUrl(page, "/links?person=none", pg => pg.locator(".link-menu").first());
      await page.locator(".page-head .select-toggle").click();
      await page.locator(".link-check input").first().click();
      await page.locator(".link-check input").nth(2).click({ modifiers: ["Shift"] });
      await expect(page.locator(".select-bar .select-count")).toHaveText("3 selected");
    },
    scope: ".select-bar",
  },
  {
    name: "Links › Assign the selected links",
    open: async page => {
      await openUrl(page, "/links?person=none", pg => pg.locator(".link-menu").first());
      await page.locator(".page-head .select-toggle").click();
      await page.locator(".link-check input").first().click();
      await page.locator(".select-bar").getByRole("button", { name: "Assign to…" }).click();
      await expect(page.locator(".assign-modal .person-pick-option").first()).toBeVisible();
      await idle(page);
    },
    scope: ".modal-overlay",
  },
  {
    // A URL dragged in from another window, not dropped yet.
    name: "Drop a URL overlay",
    open: async page => {
      await openPage(page, { name: "Collections", path: "/collections" });
      await page.evaluate(() => {
        const dt = new DataTransfer();
        dt.setData("text/uri-list", "https://example.org/");
        document.querySelector("main").dispatchEvent(new DragEvent("dragover", { bubbles: true, cancelable: true, dataTransfer: dt }));
        // Kept up while it is measured: no dragover follows to keep it.
        setInterval(() => document.querySelector("main")
          .dispatchEvent(new DragEvent("dragover", { bubbles: true, cancelable: true, dataTransfer: dt })), 100);
      });
    },
    scope: ".drop-overlay",
  },
  {
    name: "Notifications panel",
    open: async page => {
      await openPage(page, PAGES[0]);
      await page.locator(".side-bell > button").click();
    },
    scope: ".notif-panel",
  },
  {
    // An account card's ⋯ menu (Review, Preset…, Make a person, the
    // switches), in the top layer over the cards around it.
    name: "Creators › An account's ⋯ menu",
    open: async page => {
      await openPage(page, { name: "Creators", path: "/creators" });
      await page.locator(".creator-card:not(.person-card) .action-menu-btn").first().click();
      await expect(page.getByRole("menu")).toBeVisible();
    },
    scope: ".action-menu",
  },
  {
    // The stress person's (a 60-character name): Review … Trash, Rename, Mute, Don't sync, Delete person.
    name: "Person › The head's ⋯ menu",
    open: async page => {
      await openUrl(page, `/people/${S.person}`, pg => pg.locator("h2.page-title"));
      await page.locator(".page-head .action-menu-btn").click();
      await expect(page.getByRole("menuitem", { name: "Delete person" })).toBeVisible();
    },
    scope: ".action-menu",
  },
  {
    // A link row's one ⋯ menu, at its longest: Open, the Open in group
    // (fakeOpenLinks: two browsers "installed"), then the row's own actions.
    name: "Links › A row's ⋯ menu",
    open: async page => {
      await fakeOpenLinks(page);
      await openUrl(page, "/links?download=all", pg => pg.locator(".link-menu").first());
      await page.locator(".link-menu .action-menu-btn").first().click();
      await expect(page.getByRole("menuitem", { name: "Delete" })).toBeVisible();
    },
    scope: ".action-menu",
  },
  {
    name: "Feed › Creator picker open",
    open: async page => {
      await openPage(page, PAGES[0]);
      await openFilters(page);
      await page.locator(".feed-filters .picker-input").first().click();
      await expect(page.locator(".picker-list").first()).toBeVisible();
    },
    scope: ".picker",
  },
];

test.describe("dialogs", () => {
  for (const d of DIALOGS) {
    test(d.name, async ({ page }, testInfo) => {
      await d.open(page);
      await stillPage(page);
      await expect(page.locator(d.scope).first()).toBeVisible();
      await checkSizes(page, testInfo, d.name, { scope: d.scope });
    });
  }
});

// /links/add (#165 C) in the bookmarklet's 480x640 window and in a whole
// one, prefilled with a long address and title (the stress person is a
// recent one, with a long name), then saved.
const ADD_SIZES = [{ label: "480x640", width: 480, height: 640 }, SIZES[1]];

test("/links/add, popup and window", async ({ page }, testInfo) => {
  test.skip(testInfo.project.name === "layout-zoom", "the popup's own size");
  const url = `https://e2e-layout-${Date.now()}.example/${"long-path/".repeat(12)}?q=${"x".repeat(60)}`;
  await openUrl(page, `/links/add#${new URLSearchParams({ url, title: "A long page title ".repeat(10) })}`,
    pg => pg.getByRole("combobox", { name: "Person" }));
  await stillPage(page);
  await checkSizes(page, testInfo, "/links/add", { sizes: ADD_SIZES });
  await page.setViewportSize({ width: 480, height: 640 });
  const save = page.locator(".quick-add-save");
  await expect(save).toBeInViewport();
  await save.click();
  await expect(page.getByRole("status")).toBeVisible();
  try {
    await stillPage(page);
    await checkSizes(page, testInfo, "/links/add, saved", { sizes: ADD_SIZES });
  } finally {
    const { links } = await (await page.request.get(`/api/links?q=${new URL(url).host}`, { headers: { "X-FeedVlt": "1" } })).json();
    for (const l of links) await page.request.delete(`/api/links/${l.id}`, { headers: { "X-FeedVlt": "1" } });
  }
});

// One page shell (#93): every page opens on the same head, above its cards.
// The title (h2) starts at the same x and y on each page, to 1px, and the
// head ends above whatever follows it and above the first card. Review,
// head included, fits the window.
const SHELL_SIZES = [SIZES[1], SIZES[2]];   // 1280x800, 1440x900
const SHELL_VIEWS = [
  ...VIEWS.filter(v => !v.name.startsWith("Settings ›")),
  { name: "Tag", open: page => openUrl(page, `/?tag=${encodeURIComponent("ceramics")}`, pg => pg.locator("article.post-card").first()) },
];

test("every page's title is in the same place", async ({ page }, testInfo) => {
  test.skip(testInfo.project.name === "layout-zoom", "the zoomed project checks the resting layout only");
  test.setTimeout(90_000);
  const problems = [];
  const first = {};                                   // per size: the first page's title
  // Each page opens once and is measured at both sizes.
  for (const v of SHELL_VIEWS) {
    await v.open(page);
    await stillPage(page);
    for (const s of SHELL_SIZES) {
      await page.setViewportSize({ width: s.width, height: s.height });
      await settle(page);
      const m = await page.evaluate(() => {
        window.scrollTo(0, 0);
        const head = document.querySelector("main .page-head");
        const h2 = head?.querySelector("h2");
        if (!head || !h2) return null;
        const hb = head.getBoundingClientRect(), tb = h2.getBoundingClientRect();
        const next = head.nextElementSibling?.getBoundingClientRect();
        const card = [...document.querySelectorAll("main .card")].find(c => c.getBoundingClientRect().height > 0)?.getBoundingClientRect();
        return { x: tb.x, y: tb.y, bottom: hb.bottom, right: hb.right, next: next?.top ?? null, card: card?.top ?? null,
          tall: document.documentElement.scrollHeight - innerHeight };
      });
      const at = `${v.name} at ${s.label}`;
      if (!m) { problems.push(`${at}: no .page-head with an h2 in <main>`); continue; }
      const f = first[s.label] ??= { ...m, name: v.name };
      if (Math.abs(m.x - f.x) > 1 || Math.abs(m.y - f.y) > 1) {
        problems.push(`${at}: title at (${m.x}, ${m.y}), ${f.name} has it at (${f.x}, ${f.y})`);
      }
      // The head's rule as long on every page: Settings' ended 88px short (#149).
      if (Math.abs(m.right - f.right) > 1) problems.push(`${at}: the head ends at x=${m.right}, ${f.name}'s at x=${f.right}`);
      if (m.next != null && m.next < m.bottom - 0.5) problems.push(`${at}: the head (bottom ${m.bottom}) overlaps what follows it (top ${m.next})`);
      // Review fits the window with its head: the media never sets its height.
      if (v.name.startsWith("Review") && m.tall > 1) problems.push(`${at}: Review is ${m.tall}px taller than the window`);
      if (m.card != null && m.card < m.bottom - 0.5) problems.push(`${at}: the head (bottom ${m.bottom}) overlaps the first card (top ${m.card})`);
    }
  }
  expect(problems, problems.join("\n")).toEqual([]);
});

// The person page and the Links page line up, with the stress person (no
// source, two links with a long title, address, notes and name), at
// 1280x800, 1440x900 and 1920x1080:
//  - The muted marker (the person reported muted) is on the line of the
//    rating, at the right edge of the sections.
//  - Every section after the first is set apart by a rule, below the one
//    before it.
//  - The link-in-bio import, opened (under "More ways to add"), is a box
//    inside Profiles, as wide as the opened Add a link box, and both have
//    the sub-heading style of "Add account".
//  - Add a link's title field and its buttons (Add link, Cancel) end at the
//    same x (a person's page).
//  - A long person name on the Links page ends in an ellipsis inside its chip.
const LINE_SIZES = [SIZES[1], SIZES[2], SIZES[3]];

test("the person page and the Links page line up", async ({ page }, testInfo) => {
  test.skip(testInfo.project.name === "layout-zoom", "measured at three desktop sizes");
  const problems = [];
  const near = (a, b, px = 1) => Math.abs(a - b) <= px;
  // Muted in what /api/new answers (nothing is changed): its marker shows.
  await page.route(url => url.pathname === "/api/new", async route => {
    const res = await route.fetch();
    const body = await res.json();
    const muted = body.muted || {};
    await route.fulfill({ response: res, json: { ...body, muted: { ...muted, people: [...(muted.people || []), S.person] } } });
  });
  await openUrl(page, `/people/${S.person}`, pg => pg.locator(".person-state .state-chip"));
  await openBioImport(page);
  await openAddLink(page);
  await stillPage(page);
  for (const s of LINE_SIZES) {
    await page.setViewportSize({ width: s.width, height: s.height });
    await settle(page);
    const at = `person page at ${s.label}`;
    const m = await page.evaluate(() => {
      const box = e => e.getBoundingClientRect();
      const nav = box(document.querySelector(".person-banner-handle"));
      const topEl = document.querySelector(".person-banner-top");
      const top = box(topEl);
      // With a profile effect the head sits on a padded glass plate: line the
      // marker up with the plate's content, not its outer edge.
      const topCs = getComputedStyle(topEl);
      const topContentRight = top.right - parseFloat(topCs.paddingRight) - parseFloat(topCs.borderRightWidth);
      const mute = box(document.querySelector(".person-state .state-chip"));
      const sections = [...document.querySelectorAll(".person-section")];
      const accounts = sections.find(x => x.querySelector(".card-title")?.textContent.startsWith("Accounts"));
      const style = e => getComputedStyle(e);
      const bio = document.querySelector(".bio-import"), add = document.querySelector(".person-link-add");
      const title = box(add.querySelector(".link-form-title input")), button = box(add.querySelector(".link-form-actions > :last-child"));
      return {
        nav: nav.top + nav.height / 2, mute: mute.top + mute.height / 2, muteRight: mute.right, sectionRight: topContentRight,
        rules: sections.slice(1).map((x, i) => ({ border: parseFloat(style(x).borderTopWidth), top: box(x).top, above: box(sections[i]).bottom })),
        bioInAccounts: accounts.contains(bio), bio: box(bio), add: box(add),
        dashed: [style(bio).borderTopStyle, style(add).borderTopStyle],
        heads: [...document.querySelectorAll(".person-profile-add-title, .bio-import-title, .link-group-title")].map(h => `${style(h).fontSize} ${style(h).fontWeight} ${style(h).color}`),
        headCount: document.querySelectorAll(".person-profile-add-title").length,
        titleRight: title.right, buttonRight: button.right,
      };
    });
    if (!near(m.nav, m.mute, 2)) problems.push(`${at}: the muted marker is centred at y=${m.mute}, the main handle at y=${m.nav}`);
    if (!near(m.muteRight, m.sectionRight)) problems.push(`${at}: the muted marker ends at x=${m.muteRight}, the banner's content at x=${m.sectionRight}`);
    m.rules.forEach((r, i) => {
      if (r.border < 1) problems.push(`${at}: section ${i + 2} has no rule above it`);
      if (r.top < r.above - 0.5) problems.push(`${at}: section ${i + 2} (top ${r.top}) overlaps the one before it (bottom ${r.above})`);
    });
    if (!m.bioInAccounts) problems.push(`${at}: the link-in-bio import is not inside Profiles`);
    if (!near(m.bio.left, m.add.left) || !near(m.bio.right, m.add.right)) {
      problems.push(`${at}: the import box spans x=${m.bio.left}…${m.bio.right}, Add a link x=${m.add.left}…${m.add.right}`);
    }
    if (m.dashed.some(d => d !== "dashed")) problems.push(`${at}: the import and Add a link boxes are ${m.dashed.join(" and ")}, not dashed`);
    if (new Set(m.heads).size !== 1) problems.push(`${at}: the sub-headings differ: ${[...new Set(m.heads)].join(" | ")}`);
    if (m.headCount !== 1) problems.push(`${at}: ${m.headCount} "Add account" sub-headings, not one`);
    if (!near(m.titleRight, m.buttonRight)) problems.push(`${at}: Add a link's title ends at x=${m.titleRight}, its last button (Cancel) at x=${m.buttonRight}`);
  }

  await openPage(page, { name: "Links", path: "/links" });
  await stillPage(page);
  for (const s of LINE_SIZES) {
    await page.setViewportSize({ width: s.width, height: s.height });
    await settle(page);
    const at = `Links at ${s.label}`;
    const m = await page.evaluate(person => {
      const chip = [...document.querySelectorAll(".link-person")].find(c => c.title === `Person: ${person}`);
      const text = chip?.querySelector(".chip-text");
      return {
        chip: chip ? chip.getBoundingClientRect().right : null,
        text: text ? { right: text.getBoundingClientRect().right, cut: text.scrollWidth > text.clientWidth, overflow: getComputedStyle(text).textOverflow } : null,
      };
    }, STRESS_PERSON);
    if (!m.text) problems.push(`${at}: no person chip with a .chip-text for ${STRESS_PERSON}`);
    else {
      if (!m.text.cut || m.text.overflow !== "ellipsis") problems.push(`${at}: the long person name is not cut with an ellipsis (${JSON.stringify(m.text)})`);
      if (m.text.right > m.chip + 0.5) problems.push(`${at}: the name runs past its chip (${m.text.right} > ${m.chip})`);
    }
  }
  expect(problems, problems.join("\n")).toEqual([]);
});

// The sidebar fits short desktop windows: at 1280x800, 1366x768 and
// 1280x720, More open, every entry shows without scrolling it (#262), the last whole and clear of the
// sidebar's bottom edge by its focus ring, and each entry stays a 24px target.
// Its links come in three named groups (Browse, Library, and More, folded
// by default; the fixtures open it), and end there: Rescan and Quit are in
// the header (its Rescan button and its ⋯ menu).
const SIDEBAR_SIZES = [SIZES[1], { label: "1366x768", width: 1366, height: 768 }, { label: "1280x720", width: 1280, height: 720 }];
const SIDEBAR_GROUPS = {
  Browse: ["Feed", "Review", "Creators", "Collections", "Tags", "Links"],
  Library: ["Trash", "Notifications", "Settings"],
  More: ["Overview", "Duplicates", "Unmatched", "Jobs", "Scripts"],
};

test("the sidebar fits without scrolling", async ({ page }, testInfo) => {
  test.skip(testInfo.project.name === "layout-zoom", "measured at the two short desktop sizes only");
  await openPage(page, PAGES[0]);
  const nav = page.locator("#main-nav");
  const groups = nav.getByRole("group");
  await expect(groups).toHaveCount(3);
  for (const [i, [name, entries]] of Object.entries(SIDEBAR_GROUPS).entries()) {
    const group = groups.nth(i);
    await expect(group).toHaveAccessibleName(name);
    await expect(group.locator(".side-link")).toHaveText(entries.map(e => new RegExp(`^${e}`)));
  }
  // No foot: Rescan and Quit are in the header.
  await expect(nav.getByRole("button", { name: /^(Rescan|Quit)/ })).toHaveCount(0);
  await expect(page.locator("header .header-scan")).toHaveAttribute("title", /^(Rescan the media folders|Scanning)/);
  await page.locator("header .header-more .action-menu-btn").click();
  await expect(page.getByRole("menuitem", { name: "Quit FeedVlt" })).toBeVisible();
  await page.keyboard.press("Escape");
  const problems = [];
  for (const s of SIDEBAR_SIZES) {
    await page.setViewportSize({ width: s.width, height: s.height });
    await settle(page);
    // Measured with More open, its tallest state, as the fixtures leave it.
    const more = page.locator("#side-more-btn");
    if (await more.getAttribute("aria-expanded") !== "true") await more.click();
    await settle(page);
    const m = await page.evaluate(() => {
      const nav = document.querySelector("#main-nav");
      const box = nav.getBoundingClientRect();
      const items = [...nav.children].filter(e => e.getBoundingClientRect().height > 0);
      const last = items.at(-1).getBoundingClientRect();
      const small = [...nav.querySelectorAll(".side-link")].filter(e => e.getBoundingClientRect().height && e.getBoundingClientRect().height < 24)
        .map(e => e.textContent.trim());
      // The groups scroll on their own before Quit would leave the window.
      const groups = nav.querySelector(".side-groups");
      return { scroll: Math.max(nav.scrollHeight - nav.clientHeight, groups.scrollHeight - groups.clientHeight) + nav.clientHeight, client: nav.clientHeight, lastBottom: last.bottom, navBottom: box.bottom, small,
               lastText: items.at(-1).textContent.trim() };
    });
    const at = `sidebar at ${s.label}`;
    if (m.scroll > m.client) problems.push(`${at}: content ${m.scroll}px in ${m.client}px (overflows by ${m.scroll - m.client})`);
    // 3px: room for the focus ring (box-shadow var(--ring)) below the last entry.
    if (m.lastBottom > m.navBottom - 3) problems.push(`${at}: "${m.lastText}" ends at ${m.lastBottom}, the sidebar at ${m.navBottom}`);
    if (m.small.length) problems.push(`${at}: entries under 24px: ${m.small.join(", ")}`);
  }
  expect(problems, problems.join("\n")).toEqual([]);
});

// The Feed's filters (Feed.jsx): the Filters toggle and Sort are in the
// page's head, on the title's row with Mark all seen and Select (one panel
// head, as in Creators). With the filters a vault without collections
// shows (New since last visit, Platform, Kind, Creator, Tags, Review:
// /api/collections answered empty, so no Collection filter) the opened
// filters are one row at 1440x900; with the stress vault's collection too,
// or at 1280x800, two rows at most.
async function feedBar(page) {
  return page.evaluate(() => {
    const tools = document.querySelector(".page-head .feed-tools");
    const rowsOf = els => new Set(els.filter(e => e.getBoundingClientRect().width > 0)
      .map(e => Math.round(e.getBoundingClientRect().bottom))).size;
    const title = document.querySelector(".page-head .page-title").getBoundingClientRect();
    const items = [...document.querySelectorAll("#feed-scope > *")];
    const sort = tools.querySelector(".filter-sort").getBoundingClientRect();
    return {
      headRows: rowsOf([...tools.children]), rows: rowsOf(items),
      sortTop: sort.top, titleBottom: title.bottom,
      select: [...tools.querySelectorAll("button")].some(x => /^(Select|Done)$/.test(x.textContent.trim())),
    };
  });
}

test("the Feed's toggle and Sort are in the head, the opened filters one row at 1440", async ({ page }, testInfo) => {
  test.skip(testInfo.project.name === "layout-zoom", "measured at 1280x800 and 1440x900");
  const problems = [];
  const noCollections = url => url.pathname === "/api/collections";
  for (const collections of [false, true]) {
    if (!collections) await page.route(noCollections, route => route.fulfill({ json: [] }));
    else await page.unroute(noCollections);
    await openPage(page, PAGES[0]);
    await openFilters(page);
    await expect(page.locator(".filter-collection")).toHaveCount(collections ? 1 : 0);
    await expect(page.locator(".page-head-actions").getByRole("button", { name: "Select", exact: true })).toBeVisible();
    for (const s of [SIZES[2], SIZES[1]]) {
      await page.setViewportSize({ width: s.width, height: s.height });
      await settle(page);
      const m = await feedBar(page);
      const at = `Feed${collections ? " with a collection" : ""} at ${s.label}`;
      if (m.select) problems.push(`${at}: Select is among the filter tools`);
      const most = !collections && s === SIZES[2] ? 1 : 2;
      // The toggle and Sort are one row, the title's; the filters, opened, take the rows under the head.
      if (m.headRows !== 1) problems.push(`${at}: the toggle and Sort take ${m.headRows} rows (1)`);
      if (m.sortTop > m.titleBottom) problems.push(`${at}: Sort is under the title (y=${m.sortTop}, title ends at ${m.titleBottom})`);
      if (m.rows > most) problems.push(`${at}: the opened filters take ${m.rows} rows (${most} at most)`);
    }
  }
  expect(problems, problems.join("\n")).toEqual([]);
});

// Desktop audit (2026-12): what each fix keeps fixed, at 1440x900.
//  - A page's head is as tall with buttons as without (49px), and while it
//    loads as once loaded: Tags, Trash, a person, a collection and the
//    Overview grew 8px when their buttons came with the data, and the
//    pages without buttons started their cards 8px higher.
test("a page's head is as tall loading as loaded, with or without buttons", async ({ page }, testInfo) => {
  test.skip(testInfo.project.name === "layout-zoom", "measured at 1440x900");
  const views = [
    ["Feed", "/"], ["Tags", "/tags"], ["Trash", "/trash"], ["Person", `/people/${S.person}`],
    ["Collection", `/collections/${S.collection}`], ["Overview", "/storage"], ["Settings", "/settings"],
    ["Jobs", "/jobs"], ["Unmatched", "/unmatched"], ["Review", "/review"],
  ];
  // Every /api answer waits while ``hold`` is set: the page as it loads.
  let hold = null;
  await page.route(url => url.pathname.startsWith("/api/") && !!hold, async route => {
    await hold;
    await route.fallback().catch(() => {});
  });
  const height = () => page.locator("main .page-head").first().evaluate(e => e.getBoundingClientRect().height);
  const problems = [];
  let want = null;
  for (const [name, path] of views) {
    let release;
    hold = new Promise(r => { release = r; });
    await page.goto(path);
    await expect(page.locator("main .page-head h2").first()).toBeVisible();
    await settle(page);
    const loading = await height();
    release();
    hold = null;
    await idle(page);
    await settle(page);
    const loaded = await height();
    want ??= loaded;
    if (Math.abs(loading - loaded) > 0.5) problems.push(`${name}: the head is ${loading}px loading, ${loaded}px loaded`);
    // Review's head is compact: it never holds buttons, and its panel
    // needs every pixel of a 720px window.
    if (name !== "Review" && Math.abs(loaded - want) > 0.5) problems.push(`${name}: the head is ${loaded}px, the Feed's ${want}px`);
  }
  expect(problems, problems.join("\n")).toEqual([]);
});

//  - Creators: an account card beside one with a warning line (as tall as
//    it, in the grid's row) keeps its name on its neighbours' line instead
//    of centring it lower. And "Sync these?"'s Add all keeps its distance
//    from the first suggestion (it was 2px above it).
test("Creators: cards in a row line up, Add all clear of the suggestions", async ({ page }, testInfo) => {
  test.skip(testInfo.project.name === "layout-zoom", "measured at 1440x900");
  await page.addInitScript(() => localStorage.setItem("feedvlt.creatorsSources", "1"));
  await openPage(page, PAGES.find(p => p.name === "Creators"));
  await stillPage(page);
  const rows = await page.evaluate(() => {
    const byRow = new Map();
    for (const c of document.querySelectorAll(".creator-grid > .creator-card:not(.is-portrait)")) {
      const r = c.getBoundingClientRect();
      const main = c.querySelector(".creator-main").getBoundingClientRect();
      const key = Math.round(r.top);
      if (!byRow.has(key)) byRow.set(key, []);
      byRow.get(key).push({ main: main.top - r.top, warn: !!c.querySelector(".creator-card-warn"), text: c.innerText.split("\n")[0] });
    }
    return [...byRow.values()];
  });
  expect(rows.some(r => r.some(c => c.warn) && r.some(c => !c.warn)), "a row mixes cards with and without a warning").toBe(true);
  for (const r of rows) {
    for (const c of r) expect(Math.abs(c.main - r[0].main), `${c.text} vs ${r[0].text}`).toBeLessThanOrEqual(0.5);
  }
  const head = page.locator(".suggestions-head").first();
  const addAll = await head.getByRole("button", { name: "Add all" }).boundingBox();
  const first = await page.locator(".suggestions .suggestion-list > li").first().boundingBox();
  expect(first.y - (addAll.y + addAll.height), "gap under Add all").toBeGreaterThanOrEqual(6);
});

//  - The post page: the pin of a place that wraps is on its first line.
test("Post: the location pin is on the place's first line", async ({ page }, testInfo) => {
  test.skip(testInfo.project.name === "layout-zoom", "measured at 1440x900");
  await openUrl(page, `/p/${S.post.platform}/${S.post.post_id}`, pg => pg.locator(".post-location"));
  await stillPage(page);
  const loc = await page.locator(".post-location").evaluate(dd => {
    const icon = dd.querySelector(".icon").getBoundingClientRect(), box = dd.getBoundingClientRect();
    const cs = getComputedStyle(dd), line = parseFloat(cs.lineHeight) || parseFloat(cs.fontSize) * 1.3;
    return { lines: box.height / line, top: icon.top - box.top, line, icon: icon.height };
  });
  expect(loc.lines, "the stress post's place wraps").toBeGreaterThan(1.5);
  expect(loc.top + loc.icon, "the pin within the first line").toBeLessThanOrEqual(loc.line + 0.5);
});
