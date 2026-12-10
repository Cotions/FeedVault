// Desktop: profile-only sources (#218) on the stress person (its 60-character
// name), at 1024x768, 1280x800, 1440x900 and 1920x1080: a Spotify profile
// (no downloader takes it) and an X source set to Download: never show among
// their profiles, marked Profile only, with no preset to pick on the row and
// never synced; Add account takes an unrouted link as a profile only and
// offers "Profile only" in its preset select for a routed one; the Spotify profile's Download
// options ask for a folder, the X one's Preset… downloads it again;
// Settings → Sync has the Profile only card. Sources are
// added to the throwaway instance and removed after; nothing is synced.
import { test, expect, idle, checkLayout, dismissToasts, formatFindings, stressData, settle, menuItem, pickPreset } from "./fixtures.js";

const H = { "X-FeedVault": "1" };
const S = stressData();
const SIZES = [
  { label: "1024x768", width: 1024, height: 768 },
  { label: "1280x800", width: 1280, height: 800 },
  { label: "1440x900", width: 1440, height: 900 },
  { label: "1920x1080", width: 1920, height: 1080 },
];

async function checkSizes(page, testInfo, view, scope = null) {
  await dismissToasts(page);
  const found = [];
  for (const s of SIZES) {
    await page.setViewportSize({ width: s.width, height: s.height });
    await settle(page);
    found.push(...await checkLayout(page, testInfo, { view, size: s.label, scope }));
  }
  await page.setViewportSize({ width: 1440, height: 900 });
  await settle(page);
  await page.screenshot({ path: testInfo.outputPath(`${view.replace(/[^\w-]+/g, "_")}.png`), fullPage: false });
  expect(found, `layout findings:\n${formatFindings(found)}`).toEqual([]);
}

test("Profile only: shown with the accounts, never synced, Add account, Download, Settings, no overlap", async ({ page, request, pageErrors }, testInfo) => {
  // The backend refuses a profile only source's sync: 409, asked for below.
  pageErrors.allow(/^api: POST \S+\/api\/sources\/\d+\/sync → 409$/);
  pageErrors.allow(/^console: .*status of 409 .*\/api\/sources\/\d+\/sync\)$/);
  const made = [];
  const add = async data => {
    const r = await (await request.post("/api/sources", { headers: H, data: { person: S.person, ...data } })).json();
    expect(r.ok, r.error).toBe(true);
    made.push(r.source.id);
    return r.source;
  };
  try {
    const spotify = await add({ target: "https://open.spotify.com/artist/e2eProfileOnly", tool: "none" });
    expect(spotify).toMatchObject({ tool: "none", folder: "", profile_only: true, needs_tool: false });
    const x = await add({ target: "https://x.com/e2e_profile_only", options: { download: "off" } });
    expect(x.profile_only).toBe(true);
    const sync = await request.post(`/api/sources/${x.id}/sync`, { headers: H });
    expect(sync.status()).toBe(409);
    expect((await sync.json()).profile_only).toBe(true);

    // The person page: both among the profiles, marked, with no preset to
    // pick on the row and no Sync.
    await page.goto(`/people/${S.person}`);
    const accounts = page.locator(".person-profile-list");
    for (const s of [spotify, x]) {
      const row = accounts.locator(`.person-profile[data-source-id="${s.id}"]`);
      await expect(row).toBeVisible();
      await expect(row.locator(".profile-only-chip")).toBeVisible();
      await expect(row.locator(".preset-pick")).toHaveCount(0);
      await expect(row.getByRole("button", { name: /^Sync / })).toHaveCount(0);
    }
    await idle(page);
    await checkSizes(page, testInfo, "person, profile only accounts");

    // Its Options: Download only, for a profile no downloader takes.
    const row = accounts.locator(`.person-profile[data-source-id="${spotify.id}"]`);
    await (await menuItem(page, row, /^More for /, "Download options…")).click();
    const dialog = page.getByRole("alertdialog", { name: /^Download / });
    await expect(dialog.getByRole("group", { name: "Download this account" })).toBeVisible();
    await expect(dialog.getByRole("radio", { name: /Never/ })).toBeChecked();
    await dialog.getByRole("radio", { name: /Always/ }).check();
    await expect(dialog.locator(".source-give-tool")).toContainText("not in the routing table");
    await idle(page);
    await checkSizes(page, testInfo, "profile only, Download", ".modal-overlay");
    await dialog.getByRole("button", { name: "Cancel" }).click();
    // Always was picked: Cancel asks before it goes.
    const discard = page.getByRole("alertdialog", { name: "Discard unsaved changes?" });
    await discard.getByRole("button", { name: "Discard" }).click();
    await expect(page.getByRole("alertdialog")).toHaveCount(0);

    // One a downloader takes: Preset… says Profile only; a preset downloads it again.
    const xRow = accounts.locator(`.person-profile[data-source-id="${x.id}"]`);
    await (await menuItem(page, xRow, /^More for /, "Preset…")).click();
    const preset = page.getByRole("alertdialog", { name: /^Preset of / });
    const pick = preset.getByRole("radiogroup", { name: /^Preset of / });
    await expect(pick.getByRole("radio", { name: /^Profile only/ })).toBeChecked();
    // Custom waits behind the Advanced disclosure.
    await expect(pick.getByRole("radio", { name: /^Custom options/ })).toHaveCount(0);
    await idle(page);
    await checkSizes(page, testInfo, "profile only, Preset", ".modal-overlay");
    await pick.getByRole("radio", { name: /^Default/ }).check();
    await preset.getByRole("button", { name: "Save" }).click();
    await expect(preset).toHaveCount(0);
    const back = (await (await request.get(`/api/sources/${x.id}`, { headers: H })).json());
    expect(back).toMatchObject({ profile_only: false, preset: null, custom: false, options: { download: "platform" } });
    // It downloads: the picker and Sync on its row now, no chip.
    await expect(xRow.getByRole("button", { name: /^Preset of / })).toHaveAttribute("data-value", "");
    await expect(xRow.getByRole("button", { name: /^Sync / })).toBeVisible();
    await expect(xRow.locator(".profile-only-chip")).toHaveCount(0);

    // Add account: an unrouted profile link is offered as a profile only.
    const field = page.getByRole("textbox", { name: "Account link, or an Instagram name" });
    await field.fill("https://letterboxd.com/e2e_profile_only");
    await expect(page.getByRole("button", { name: "Add account" })).toBeEnabled();
    await expect(page.locator(".source-add .profile-only-chip, .source-resolved .profile-only-chip").first()).toBeVisible();
    await idle(page);
    await checkSizes(page, testInfo, "Add account");
    // A routed one: one resolved line and the preset select, no options
    // form; Profile only picked drops its folder.
    await field.fill("https://x.com/e2e_profile_only_add");
    const line = page.locator(".source-add .source-resolved");
    await expect(line).toContainText("x.com/e2e_profile_only_add");
    await expect(line.locator(".source-folder")).toBeVisible();
    const choose = line.getByRole("button", { name: "Preset", exact: true });
    await expect(choose).toHaveAttribute("data-value", "");
    await expect(page.locator(".source-add .source-options")).toHaveCount(0);
    await expect(page.getByRole("button", { name: "Add account" })).toBeEnabled();
    await pickPreset(page, line, "Profile only", /^Preset$/);
    await expect(line.locator(".source-folder")).toHaveCount(0);
    await idle(page);
    await checkSizes(page, testInfo, "Add account, a link resolved");
    await page.getByRole("button", { name: "Add account" }).click();
    await expect(field).toHaveValue("");
    const added = (await (await request.get("/api/sources", { headers: H })).json()).sources
      .find(s => s.target === "https://x.com/e2e_profile_only_add");
    made.push(added.id);
    expect(added).toMatchObject({ profile_only: true, options: { download: "off" } });

    // Settings → Sync: a switch per platform.
    await page.goto("/settings#profile-only");
    const card = page.locator("#profile-only");
    await expect(card).toBeVisible();
    await expect(card.getByRole("checkbox", { name: /Spotify/ })).not.toBeChecked();
    await idle(page);
    await checkSizes(page, testInfo, "Settings, Profile only", "#profile-only");
  } finally {
    for (const id of made) await request.delete(`/api/sources/${id}`, { headers: H });
    await request.post("/api/config", { headers: H, data: { profile_only_platforms: [] } });
  }
});
