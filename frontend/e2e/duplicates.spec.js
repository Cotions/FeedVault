// Desktop, 1440x900: "Not a duplicate" can be taken back (#122), from the
// Undo toast or the Dismissed list, and Unmatched points a dismissed copy
// at that list instead of a group Duplicates no longer shows. The group is
// the --stress vault's STRESSpost01 and its copy in a deep folder; every
// test leaves it listed, as it found it.
import { test, expect, openPage, idle, menuItem } from "./fixtures.js";
import { STRESS_POST } from "./stress.js";

const H = { "X-FeedVault": "1" };

// The copies group of STRESSpost01, through the instance's own API.
async function stressGroup(page) {
  const r = await page.request.get("/api/duplicates?kind=copies&limit=500", { headers: H });
  const g = (await r.json()).groups.find(x => x.members.some(m => m.type === "post" && m.post_id === STRESS_POST.id));
  expect(g, "the --stress vault has a copy of STRESSpost01").toBeTruthy();
  return { id: g.id, copy: g.members.find(m => m.type === "copy").meta_path };
}

async function dismissedIds(page) {
  const r = await page.request.get("/api/duplicates/dismissed", { headers: H });
  return (await r.json()).dismissed.map(d => d.id);
}

// Whatever a failed test left dismissed is listed again.
async function cleanUp(page, id) {
  await page.request.delete("/api/duplicates/dismiss", { headers: H, data: { group: id } });
}

const groupOf = (page, copy) => page.locator("section.dup-group", { has: page.locator(`.dup-folder[title="${copy}"]`) });

test("Duplicates: Not a duplicate, then Undo from the toast", async ({ page }) => {
  const g = await stressGroup(page);
  try {
    await openPage(page, { name: "Duplicates", path: "/duplicates" });
    const group = groupOf(page, g.copy);
    await expect(group).toHaveCount(1);
    await expect(page.locator("#dismissed")).toHaveCount(0);

    await (await menuItem(page, group, /^More for group /, "Not a duplicate")).click();
    await expect(group).toHaveCount(0);
    expect(await dismissedIds(page)).toEqual([g.id]);
    const toast = page.locator(".toast", { hasText: "Marked not a duplicate." });
    await toast.getByRole("button", { name: "Undo" }).click();
    await expect(toast).toHaveCount(0);
    await expect(page.locator(".toast", { hasText: "Restored" })).toBeVisible();
    await expect(group).toHaveCount(1);
    await expect(page.locator("#dismissed")).toHaveCount(0);
    expect(await dismissedIds(page)).toEqual([]);
    await idle(page);
  } finally {
    await cleanUp(page, g.id);
  }
});

test("Duplicates: Not a duplicate, then Restore from the Dismissed list", async ({ page }) => {
  const g = await stressGroup(page);
  try {
    await openPage(page, { name: "Duplicates", path: "/duplicates" });
    const group = groupOf(page, g.copy);
    await (await menuItem(page, group, /^More for group /, "Not a duplicate")).click();
    await expect(group).toHaveCount(0);
    // The toast's Undo is not used here: close it, the list is the other way back.
    await page.locator(".toast", { hasText: "Marked not a duplicate." }).getByRole("button", { name: "Dismiss" }).click();

    const list = page.locator("details#dismissed");
    await expect(list.locator("summary")).toHaveText("Dismissed (1)");
    await expect(list).not.toHaveAttribute("open", "");               // compact until opened
    await list.locator("summary").click();
    const row = list.locator(".dup-dismissed-row");
    await expect(row).toHaveCount(1);
    await expect(row.locator(".dup-dismissed-who")).toHaveAttribute("title", new RegExp(g.copy.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")));
    await row.getByRole("button", { name: /^Restore / }).click();
    await expect(group).toHaveCount(1);
    await expect(list).toHaveCount(0);
    expect(await dismissedIds(page)).toEqual([]);
    await idle(page);
  } finally {
    await cleanUp(page, g.id);
  }
});

// #126: two copies in folders of one name, under different parents: each
// card's label shows the parent that tells them apart. The folders are
// renamed in the answer only: the vault is as it was.
test("Duplicates: copies in folders of one name show their parents", async ({ page }) => {
  const g = await stressGroup(page);
  const folders = ["/vault/2023/instagram/same.name", "/vault/2024/instagram/same.name"];
  await page.route(url => url.pathname === "/api/duplicates" && url.searchParams.get("kind") === "copies", async route => {
    const res = await route.fetch();
    const body = await res.json();
    for (const x of body.groups) if (x.id === g.id) x.members.forEach((m, i) => { m.folder = folders[i % 2]; });
    await route.fulfill({ response: res, json: body });
  });
  await openPage(page, { name: "Duplicates", path: "/duplicates" });
  const labels = groupOf(page, g.copy).locator(".dup-member-foot .dup-folder");
  await expect(labels).toHaveText(["2023/instagram/same.name/", "2024/instagram/same.name/"]);
  // Whole, not cut by the card's ellipsis.
  for (const w of await labels.evaluateAll(els => els.map(e => e.scrollWidth - e.clientWidth))) expect(w).toBeLessThanOrEqual(0);
  await idle(page);
});

test("Unmatched: a dismissed copy links to the Dismissed list, not to compare", async ({ page }) => {
  const g = await stressGroup(page);
  // A row's ⋯ menu (#267): its items, the menu shut again after.
  const itemsOf = async row => {
    await row.getByRole("button", { name: /^More for / }).click();
    const menu = page.getByRole("menu");
    const items = (await menu.getByRole("menuitem").allTextContents()).map(t => t.trim());
    return { menu, items };
  };
  try {
    await openPage(page, { name: "Unmatched", path: "/unmatched" });
    const row = page.locator("tr", { has: page.locator(`td.path[title="${g.copy}"]`) });
    // Shown inside its media root, the whole path in the title; the reason
    // short, without the other file's path.
    await expect(row.locator("td.path")).not.toHaveText(g.copy);
    expect(g.copy.endsWith(await row.locator("td.path").innerText())).toBe(true);
    await expect(row.locator("td.reason")).toHaveText("Duplicate of a post");
    // "a post" opens the post it copies (#296).
    await expect(row.locator("td.reason a")).toHaveAttribute("href", /^\/p\/[^/]+\/[^/]+$/);
    let { menu, items } = await itemsOf(row);
    expect(items).toEqual(["Copy path", "Compare in Duplicates"]);
    await expect(menu.getByRole("menuitem", { name: "Compare in Duplicates" })).toHaveAttribute("href", "/duplicates");
    await page.keyboard.press("Escape");

    const r = await page.request.post("/api/duplicates/dismiss", { headers: H, data: { group: g.id } });
    expect(await r.json()).toEqual({ ok: true });
    await page.reload();
    await expect(row.locator("td.reason")).toContainText("marked not a duplicate");
    ({ menu, items } = await itemsOf(row));
    expect(items).toEqual(["Copy path", "Restore in Duplicates"]);
    const link = menu.getByRole("menuitem", { name: "Restore in Duplicates" });
    await expect(link).toHaveAttribute("href", "/duplicates#dismissed");

    await link.click();
    const list = page.locator("details#dismissed");
    await expect(list).toHaveAttribute("open", "");                    // opened for us
    await expect(list.locator("summary")).toBeInViewport();
    await list.getByRole("button", { name: /^Restore / }).click();
    await expect(groupOf(page, g.copy)).toHaveCount(1);

    await page.goto("/unmatched");
    ({ menu, items } = await itemsOf(row));
    expect(items).toEqual(["Copy path", "Compare in Duplicates"]);
    await page.keyboard.press("Escape");
    await idle(page);
  } finally {
    await cleanUp(page, g.id);
  }
});

// QA pass 3: while hashing runs, the groups listed are pending and the few
// identical ones are further down; the summary said "Select leaves reposts
// out" with no repost anywhere. It says what is going on instead. The
// answer is changed in the browser only.
test("Duplicates: while files are hashed, the summary says so, not that reposts are left out", async ({ page }) => {
  await page.route(url => url.pathname === "/api/duplicates" && (url.searchParams.get("kind") || "copies") === "copies", async route => {
    const res = await route.fetch();
    const body = await res.json();
    for (const g of body.groups) { g.identical = null; g.pending = true; g.repost = false; }
    await route.fulfill({ response: res, json: { ...body, identical: 4, identical_frees: 0, pending: body.groups.length, reposts: 0 } });
  });
  await openPage(page, { name: "Duplicates", path: "/duplicates" });
  const summary = page.locator(".dup-summary");
  await expect(summary).toContainText("4 identical groups would free 0 B. Load more to reach them.");
  await expect(summary).toContainText("still being hashed: Select takes");
  await expect(summary).not.toContainText("repost");
  await idle(page);
});

// #149: copies groups are settled once the byte hashes are; the pass then
// fingerprints pictures for a long time. The page reloads its groups when
// the pass goes on to its next phase, not only when it ends, so Trash selected
// is offered as soon as it can be. Status and pending are changed in the
// browser only.
test("Duplicates: a group hashed during a pass can be kept before the pass ends", async ({ page }) => {
  const g = await stressGroup(page);
  let phase = "full";
  const status = { running: true, paused: false, done: 3, total: 9, bytes: 0, hashed: 9, fingerprinted: 0, errors: [] };
  await page.route(url => url.pathname === "/api/duplicates/status", route => route.fulfill({ json: { ...status, phase } }));
  await page.route(url => url.pathname === "/api/duplicates" && (url.searchParams.get("kind") || "copies") === "copies", async route => {
    const res = await route.fetch();
    const body = await res.json();
    if (phase === "full") for (const x of body.groups) { x.identical = null; x.pending = true; }
    await route.fulfill({ response: res, json: body });
  });
  await openPage(page, { name: "Duplicates", path: "/duplicates" });
  const keep = groupOf(page, g.copy).getByRole("button", { name: /^Trash selected/ });
  await expect(keep).toBeDisabled();
  await expect(keep).toHaveAttribute("title", "Wait until every file is hashed");
  phase = "dhash";                                   // whole files done: fingerprints next, still running
  await expect(keep).toBeEnabled({ timeout: 8_000 });
  await expect(page.locator(".dup-status")).toContainText("Fingerprinting pictures");
  await idle(page);
});

// A similar group of four carousels where one picture each matches and
// every other item is found nowhere else: by default only the matching
// pictures go, the posts and their other items stay. Trashing a post whole
// says what it loses and asks first. The group and the resolve are made up
// in the browser: nothing is trashed.
function carousels() {
  const members = [0, 1, 2, 3].map(n => ({
    id: `instagram:SIM${n}`, type: "post", post_id: `instagram:SIM${n}`,
    post: { id: `instagram:SIM${n}`, platform: "instagram", shortcode: `SIM${n}`, author: { handle: `poster${n}` } },
    folder: `/vault/poster${n}`, meta_path: `/vault/poster${n}/p.json`, thumb_url: null,
    items: Array.from({ length: 6 + n }, (_, i) => ({ idx: i + 1, kind: "image", size: 1_000_000, path: `/vault/poster${n}/p_${i + 1}.jpg`,
      hash: null, width: 1080, height: 1350, url: null, thumb_url: null })),
    files: 6 + n, bytes: (6 + n) * 1_000_000, saved_at: 1727500000, posted_at: 1727400000 + n, match: 2, kept: false,
    paths: [], author: `poster${n}`,
  }));
  const differs = members.flatMap(m => m.items.filter(i => i.idx !== 2).map(i => ({ member: m.id, idx: i.idx, reason: "only here" })));
  return { id: "f".repeat(20), kind: "similar", key: "k", members, identical: false, pending: false, differs, distance: 2,
    suggested: members[0].id, frees: 0, bytes: 0, repost: true };
}

test("Duplicates: trash just the matching pictures of a similar group, or a whole post after a warning", async ({ page }) => {
  const g = carousels();
  let sent = null;
  await page.route(url => url.pathname === "/api/duplicates" && url.searchParams.get("kind") === "similar", route =>
    route.fulfill({ json: { kind: "similar", threshold: 6, total: 1, reposts: 1, identical: 0, pending: 0, frees: 0,
      identical_frees: 0, dismissed: 0, groups: [g] } }));
  await page.route(url => url.pathname === "/api/duplicates/resolve", route => {
    sent = route.request().postDataJSON();
    return route.fulfill({ json: { ok: true, resolved: [g.id], skipped: [], posts: [], copies: [], media: [1, 2], files: 2,
      bytes: 2_000_000, errors: [] } });
  });
  await openPage(page, { name: "Duplicates", path: "/duplicates" });
  await page.getByRole("tab", { name: "Looks the same" }).click();
  const group = page.locator("section.dup-group");
  const cards = group.locator(".dup-member");
  await expect(cards).toHaveCount(4);
  await expect(cards.nth(0)).toHaveClass(/is-keep/);
  for (const n of [1, 2, 3]) await expect(cards.nth(n)).toHaveClass(/is-picture/);
  await expect(cards.nth(1).locator(".dup-badge-trash")).toHaveText("Trash picture");
  const plan = group.locator(".dup-plan");
  await expect(plan).toHaveText("Trashes 3 pictures · 2.9 MB · another copy stays");
  const button = group.getByRole("button", { name: /^Trash selected/ });
  await expect(button).toHaveText("Trash selected · 2.9 MB");

  // the second post whole: 8 files, 7 of them found nowhere else
  await cards.nth(2).getByRole("button", { name: "Whole post" }).click();
  await expect(cards.nth(2)).toHaveClass(/is-post/);
  await expect(cards.nth(2).locator(".dup-badge-trash")).toHaveText("Trash · 8 files");
  await expect(plan).toHaveClass(/is-lossy/);
  await expect(plan).toHaveText("Trashes 2 pictures + 1 post · 9.5 MB · loses 7 items found nowhere else");
  await button.click();
  const dialog = page.getByRole("alertdialog");
  await expect(dialog).toContainText("7 items found nowhere else");
  await dialog.getByRole("button", { name: "Cancel" }).click();
  expect(sent).toBeNull();

  // every post whole: allowed, with a warning, and it asks first. Ticking the
  // kept one leaves no kept post for the pictures to match, so they read as
  // kept until ticked again, whole this time.
  await cards.nth(0).getByRole("checkbox").check();
  for (const n of [1, 3]) await cards.nth(n).getByRole("checkbox").check();
  for (const n of [0, 1, 2, 3]) await expect(cards.nth(n)).toHaveClass(/is-post/);
  await expect(plan).toHaveClass(/is-lossy/);
  await expect(plan).toHaveText("Every member is marked for the trash: the whole group goes · 4 posts · 28.6 MB");
  await expect(button).toBeEnabled();
  await expect(button).toHaveAttribute("title", /^Move 4 posts to the trash/);
  await button.click();
  await expect(dialog).toContainText("No member is kept: the whole group goes.");
  await dialog.getByRole("button", { name: "Cancel" }).click();
  expect(sent).toBeNull();

  // The head's tick-all box, on with every member going: a click unticks
  // them all, nothing to send
  const tickAll = group.locator(".dup-group-head").getByRole("checkbox", { name: "Tick every member" });
  await expect(tickAll).toBeChecked();
  await tickAll.click();
  for (const n of [0, 1, 2, 3]) await expect(cards.nth(n).getByRole("checkbox")).not.toBeChecked();
  await expect(tickAll).not.toBeChecked();
  await expect(button).toBeDisabled();
  await expect(button).toHaveAttribute("title", "Tick the members to trash first");
  await expect(plan).toHaveText("Nothing marked for the trash: tick a member to trash it.");
  // Ticked again: every post whole, then back to none
  await tickAll.click();
  for (const n of [0, 1, 2, 3]) await expect(cards.nth(n)).toHaveClass(/is-post/);
  await expect(plan).toHaveText("Every member is marked for the trash: the whole group goes · 4 posts · 28.6 MB");
  await tickAll.click();
  await expect(button).toBeDisabled();

  // two pictures: they go after the similar group's confirmation
  for (const n of [1, 3]) await cards.nth(n).getByRole("checkbox").check();
  await button.click();
  await page.getByRole("alertdialog").getByRole("button", { name: /^Move .* to the trash$/ }).click();
  await expect.poll(() => sent).not.toBeNull();
  expect(sent.groups).toEqual([{ group: g.id, trash: [{ member: "instagram:SIM1", items: [2] }, { member: "instagram:SIM3", items: [2] }] }]);
  expect(sent.threshold).toBe(6);
  await idle(page);
});

// #287: one creator's duplicates, cleared in one go. Every kind is listed
// for that creator only (the scope stays in the URL), "Keep one in every
// group" keeps each group's suggested member, sends copies, then similar (with the
// threshold), then content, and one Undo puts back every trash entry they
// made. A group's box leaves it out. The groups, the resolve and the
// restore are made up in the browser: nothing is trashed.
function fakeGroup(kind, name, n) {
  const members = Array.from({ length: n }, (_, i) => {
    const id = kind === "copies" && i > 0 ? `copy:${name}${i}` : `instagram:${name}${i}`;
    return {
      id, type: id.startsWith("copy:") ? "copy" : "post", post_id: `instagram:${name}0`,
      post: id.startsWith("copy:") ? null : { id, platform: "instagram", shortcode: `${name}${i}`, author: { handle: "bulkfan" } },
      folder: `/vault/bulkfan${i}`, meta_path: `/vault/bulkfan${i}/${name}.json`, thumb_url: null, paths: [],
      items: [{ idx: 1, kind: "image", size: 1_000_000, path: `/vault/bulkfan${i}/${name}.jpg`, hash: "h", width: 1080,
        height: 1350, url: null, thumb_url: null }],
      files: 1, bytes: 1_000_000, saved_at: 1727500000, posted_at: id.startsWith("copy:") ? null : 1727400000 + i,
      match: kind === "copies" ? null : 1, kept: false,
    };
  });
  return { id: `${kind}-${name}`.padEnd(20, "0"), kind, members, identical: kind !== "similar", pending: false, differs: [],
    distance: kind === "similar" ? 2 : undefined, suggested: members[0].id,
    frees: (n - 1) * 1_000_000, bytes: n * 1_000_000, repost: false };
}

test("Duplicates: one creator's groups, every kind kept one in one go, and one Undo", async ({ page }) => {
  const groups = {
    copies: [fakeGroup("copies", "CA", 2), fakeGroup("copies", "CB", 3)],
    similar: [fakeGroup("similar", "SA", 2), fakeGroup("similar", "SB", 4)],
    content: [fakeGroup("content", "TA", 50)],
  };
  const asked = [], sent = [];
  let restored = null;
  await page.route(url => url.pathname === "/api/duplicates", route => {
    const url = new URL(route.request().url());
    const kind = url.searchParams.get("kind") || "copies";
    asked.push(Object.fromEntries(url.searchParams));
    const gs = groups[kind];
    return route.fulfill({ json: { kind, threshold: kind === "similar" ? 6 : null, total: gs.length, reposts: 0,
      identical: kind === "similar" ? 0 : gs.length, pending: 0, frees: gs.reduce((n, g) => n + g.frees, 0),
      identical_frees: 0, dismissed: 0, groups: gs.slice(+(url.searchParams.get("offset") || 0)) } });
  });
  await page.route(url => url.pathname === "/api/duplicates/resolve", route => {
    const body = route.request().postDataJSON();
    sent.push(body);
    const posts = body.groups.flatMap(c => [...groups.copies, ...groups.similar, ...groups.content]
      .find(g => g.id === c.group).members.filter(m => m.id !== c.keep).map(m => m.id));
    return route.fulfill({ json: { ok: true, resolved: body.groups.map(c => c.group), skipped: [],
      posts: posts.filter(id => !id.startsWith("copy:")), copies: posts.filter(id => id.startsWith("copy:")).map((_, i) => i),
      media: [], files: posts.length, bytes: posts.length * 1_000_000, errors: [], keys: posts.map(id => `key-${id}`) } });
  });
  await page.route(url => url.pathname === "/api/trash/restore", route => {
    restored = route.request().postDataJSON();
    return route.fulfill({ json: { ok: true, posts: [], files: 0, errors: [], moved: [], recreated: [], decision_unknown: [] } });
  });

  await page.setViewportSize({ width: 1280, height: 720 });
  await page.goto("/duplicates?platform=instagram&author=bulkfan");
  await expect(page.getByRole("heading", { level: 2, name: "Duplicates", exact: true })).toBeVisible();
  await expect(page.locator("section.dup-group")).toHaveCount(2);
  expect(asked.at(-1)).toMatchObject({ kind: "copies", platform: "instagram", author: "bulkfan" });
  await expect(page.locator(".dup-scope")).toContainText("own duplicates");
  // The head holds the picker and the action, inside the window.
  const action = page.getByRole("button", { name: "Keep one in every group…" });
  await expect(action).toBeVisible();
  for (const el of [action, page.getByRole("combobox", { name: "Creator" })]) {
    const box = await el.boundingBox();
    expect(box.x + box.width).toBeLessThanOrEqual(1280);
  }
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(1280);

  // Leave the second copies group out; a tab keeps the creator in the URL.
  const second = page.locator("section.dup-group").nth(1);
  await second.getByRole("checkbox", { name: "In Keep one" }).uncheck();
  await page.getByRole("tab", { name: "Looks the same" }).click();
  await expect(page).toHaveURL(/kind=similar/);
  await expect(page).toHaveURL(/author=bulkfan/);
  await expect(page.locator("section.dup-group")).toHaveCount(2);
  await expect(page.locator(".dup-scope")).toContainText("1 group left out");

  await action.click();
  const dialog = page.getByRole("alertdialog");
  // 1 copy + (1 + 3) similar + 49 content posts, from 4 groups: 54 MB
  await expect(dialog).toContainText("Trash 54 posts from 4 groups · 51.5 MB?");
  await expect(dialog).toContainText("1 group left out.");
  await dialog.getByRole("button", { name: /^Move .* to the trash$/ }).click();
  await expect(dialog).toHaveCount(0);
  expect(sent.map(b => [b.groups.map(c => c.group), b.threshold])).toEqual([
    [[groups.copies[0].id], undefined],
    [[groups.similar[0].id, groups.similar[1].id], 6],
    [[groups.content[0].id], undefined],
  ]);
  expect(sent.flatMap(b => b.groups.map(c => c.keep))).toEqual(["instagram:CA0", "instagram:SA0", "instagram:SB0", "instagram:TA0"]);

  const toast = page.locator(".toast", { hasText: "Moved 54 duplicates to the trash" });
  await toast.getByRole("button", { name: "Undo" }).click();
  await expect.poll(() => restored).not.toBeNull();
  expect(restored.from).toBe("undo");
  expect(restored.keys).toHaveLength(54);
  await expect(page.locator(".toast", { hasText: "Put back 54 duplicates." })).toBeVisible();
  await idle(page);
});

test("Duplicates: a group of 60 reposts shows a few, the suggested one among them, until Show all", async ({ page }) => {
  const g = fakeGroup("similar", "BIG", 60);
  g.suggested = g.members[59].id;                     // past the first ones: still shown
  Object.assign(g.members[0].items[0], { kind: "video", duration: 42.4 });
  const long = "a.much.longer.handle.for.the.duplicates.page";
  g.members[1].post.author.handle = long;
  await page.route(url => url.pathname === "/api/duplicates" && url.searchParams.get("kind") === "similar", route =>
    route.fulfill({ json: { kind: "similar", threshold: 6, total: 1, reposts: 0, identical: 0, pending: 0, frees: g.frees,
      identical_frees: 0, dismissed: 0, groups: [g] } }));
  await page.setViewportSize({ width: 1280, height: 720 });
  await openPage(page, { name: "Duplicates", path: "/duplicates" });
  await page.getByRole("tab", { name: "Looks the same" }).click();
  const group = page.locator("section.dup-group");
  const cards = group.locator(".dup-member");
  await expect(cards).toHaveCount(8);
  await expect(cards.nth(7)).toHaveClass(/is-keep/);
  await expect(cards.nth(0)).toContainText("0:42 · 1080×1350");     // a video's length, next to its size
  // The measures' title starts with them, for when the line is cut.
  await expect(cards.nth(0).locator(".dup-member-sub.mono")).toHaveAttribute("title", /^0:42 · 1080×1350 · /);
  // A long handle is cut on one line, named in full by its title: it broke
  // mid-word over two lines and pushed "· 1 file" to a third.
  const handle = cards.nth(1).locator(".dup-member-sub.is-meta > .text-link");
  await expect(handle).toHaveAttribute("title", `@${long}`);
  const cut = await handle.evaluate(e => { const cs = getComputedStyle(e); const lh = parseFloat(cs.lineHeight) || parseFloat(cs.fontSize) * 1.3;
    return { lines: e.getBoundingClientRect().height / lh, cut: e.scrollWidth > e.clientWidth }; });
  expect(cut.lines).toBeLessThan(1.5);
  expect(cut.cut).toBe(true);
  await expect(group.locator(".dup-more")).toContainText("52 more not shown");
  // The hidden ones keep their marks: the trash button counts all 59, as
  // it does with every card shown.
  const trash = group.getByRole("button", { name: /^Trash selected/ });
  const collapsed = await trash.textContent();
  await group.getByRole("button", { name: "Show all 60 posts" }).click();
  await expect(cards).toHaveCount(60);
  await expect(cards.locator(".dup-badge-trash")).toHaveCount(59);
  await expect(trash).toHaveText(collapsed);
  const box = await group.boundingBox();
  for (const n of [0, 3, 59]) {
    const c = await cards.nth(n).boundingBox();
    expect(c.x).toBeGreaterThanOrEqual(box.x);
    expect(c.x + c.width).toBeLessThanOrEqual(box.x + box.width);
  }
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(1280);
  await group.getByRole("button", { name: "Show fewer" }).click();
  await expect(cards).toHaveCount(8);
  await idle(page);
});
