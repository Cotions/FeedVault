// Always same-origin: the backend serves the built dashboard, and in dev the
// Vite server proxies /api and /media to it (see vite.config.js).
const BASE = "";

// The backend refuses any API request that lacks this header, GET included. A
// hostile page in another tab cannot add a custom header without a CORS
// preflight, which the backend never grants, nor through an <img> or <video>.
// Same-origin fetch adds it freely. /media URLs are the exception: they load
// via src and the backend exempts them.
const CSRF_HEADERS = { "X-FeedVault": "1" };

// The profile (a library of its own, docs/API.md "Profiles") this page was
// loaded in, sent with every request once known. The backend refuses a
// change from a tab left open across a profile switch (409,
// profile_switched): every id on the page is the other library's, so the
// page starts again from the feed. The first id told stays: a later one
// would be the new profile's, and would let the old page write into it.
export function setPageProfile(id) {
  if (id && !CSRF_HEADERS["X-FeedVault-Profile"]) CSRF_HEADERS["X-FeedVault-Profile"] = String(id);
}
// Replaced by the tests; a page has window.
export const page = { restart: () => globalThis.window?.location.assign("/") };

/* Connection state, shared by every call. A fetch that never reaches the
   backend (network error, or the dev proxy answering 5xx with a non-JSON body
   because the backend is down) flips it offline; any answer flips it back. */
const listeners = new Set();
let online = null;
function setOnline(v) {
  if (online === v) return;
  online = v;
  for (const fn of listeners) fn(v);
}
export function onConnectionChange(fn) {
  listeners.add(fn);
  return () => listeners.delete(fn);
}

export class ApiError extends Error {
  constructor(message, status, body) {
    super(message);
    this.status = status;
    this.body = body;
  }
}

// Whether the browser would send this path as it is. Route ids come from the
// page's own URL, which any site can link to: /people/..%2Fbrowse gives the id
// "../browse", and /api/people/../browse would go out as GET /api/browse, with
// the header above. A path with a "." or ".." segment (or %2e forms) is refused.
// An id as one path segment: "/", "?" and "#" in it stay in it.
const seg = id => encodeURIComponent(String(id));

export function sentAsIs(path) {
  const raw = path.split(/[?#]/, 1)[0];
  return new URL(raw, "http://feedvault.invalid").pathname === raw;
}

async function request(method, path, body, { signal } = {}) {
  if (!sentAsIs(path)) throw new ApiError("no such page", 404, { ok: false, error: "no such page" });
  const opts = { method, headers: { ...CSRF_HEADERS }, signal };
  // A Blob (a picture uploaded) goes as it is, typed as itself.
  if (typeof Blob !== "undefined" && body instanceof Blob) {
    opts.headers["Content-Type"] = body.type || "application/octet-stream";
    opts.body = body;
  } else if (body !== undefined) {
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(body);
  }
  let r;
  try {
    r = await fetch(`${BASE}${path}`, opts);
  } catch (e) {
    if (e.name === "AbortError") throw e;      // cancelled by the caller, not a lost backend
    setOnline(false);
    throw new ApiError(`backend unreachable (${e.message})`, 0, null);
  }
  const isJson = (r.headers.get("content-type") || "").includes("application/json");
  if (!isJson && r.status >= 500) {
    setOnline(false);
    throw new ApiError("backend unreachable", r.status, null);
  }
  setOnline(true);
  const data = isJson ? await r.json() : null;
  if (r.status === 409 && data?.profile_switched) page.restart();
  if (!r.ok) {
    throw new ApiError((data && data.error) || `${method} ${path} → ${r.status}`, r.status, data);
  }
  return data;
}

const get  = (path, opts) => request("GET", path, undefined, opts);
// POST endpoints answer { ok: false, error } for refusals the UI should show
// (bad config, scan already running), so those come back as data, not throws.
async function post(path, body = {}) {
  try {
    return await request("POST", path, body);
  } catch (e) {
    if (e.body && typeof e.body === "object") return e.body;
    throw e;
  }
}

// DELETE (a JSON body when given), with the error body returned as post() returns it.
async function del(path, body) {
  try {
    return await request("DELETE", path, body);
  } catch (e) {
    if (e.body && typeof e.body === "object") return e.body;
    throw e;
  }
}

function qs(params) {
  const s = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    // A list repeats the parameter (tag=a&tag=b).
    if (Array.isArray(v)) v.forEach(x => s.append(k, String(x)));
    // A flag (untagged, new) is on as 1, which the server reads; off is left out.
    else if (v === true) s.set(k, "1");
    else if (v !== undefined && v !== null && v !== "" && v !== false) s.set(k, String(v));
  }
  const str = s.toString();
  return str ? `?${str}` : "";
}

/* ── Endpoints (docs/API.md) ─────────────────────────────── */

// { total, posts: [summary] }. params: q, platform, author, person, kind, review,
// tag (a list: every one must match), untagged, sort, order, offset, limit
export function getPosts(params = {}) { return get(`/api/posts${qs(params)}`); }
// Full post. Throws ApiError with status 404 when it is not in the index.
export function getPost(platform, postId) {
  return get(`/api/posts/${encodeURIComponent(platform)}/${encodeURIComponent(postId)}`);
}
// { posts, media, bytes } over every post the filters match. params: q,
// platform, author, person, kind, review, tag, untagged (the /api/posts filters; paging is ignored).
export function getPostsSummary(params = {}, opts) { return get(`/api/posts/summary${qs(params)}`, opts); }
// [account], most posts first; see docs/API.md "People".
export function getAuthors()   { return get("/api/authors"); }

// New posts since the last "Mark all seen" (docs/API.md "New posts").
export function getNew()       { return get("/api/new"); }
// at: unix seconds, posts first seen after it stay new; default now.
// whom: {} for every post, { person: id } or { account: { platform, id } } for theirs only.
export function markSeen(at, whom = {}) { return post("/api/new/seen", at == null ? whom : { at, ...whom }); }
// whom: { person: id } or { account: { platform, id } } (one linked to nobody).
// → { ok, muted: { people: [ids], accounts: [{ platform, id }] } }
export function muteNew(whom, muted) { return post("/api/new/mute", { ...whom, muted }); }
// Don't sync (docs/API.md "Don't sync"). whom: { person: id } or
// { account: { platform, id } }. Turned on for one whose sources would stop
// syncing, it answers { ok: false, confirm: true, sources: n } until sent
// again with confirm. → { ok, no_sync: { people: [ids], accounts: [{ platform, id }] } }
export function setNoSync(whom, noSync, confirm = false) {
  return post("/api/no-sync", { ...whom, no_sync: noSync, ...(confirm ? { confirm: true } : {}) });
}
// Syncs that brought new posts or failed (docs/API.md "Notifications"):
// { unread, latest, entries: newest first }.
export function getNotifications() { return get("/api/notifications"); }
// upto: an entry's id, those up to it are read; default all.
export function readNotifications(upto) { return post("/api/notifications/read", upto == null ? {} : { upto }); }
export function getStats(person) { return get(`/api/stats${qs({ person })}`); }
// { totals, by_author, by_kind, by_year, largest, trash }, see docs/API.md "Storage".
// person: an id, to cover that person's posts only.
export function getStorage(person) { return get(`/api/storage${qs({ person })}`); }
export function getUnmatched() { return get("/api/unmatched"); }
export function getScan()      { return get("/api/scan"); }
export function startScan()    { return post("/api/scan"); }
export async function getConfig() {
  const c = await get("/api/config");
  setPageProfile(c?.profile?.id);
  return c;
}
export function saveConfig(mediaRoots) { return post("/api/config", { media_roots: mediaRoots }); }
// Opens a native folder picker on the backend machine; { path } or { path: null }.
export function browse()       { return get("/api/browse"); }
export function getSaved(ids)  { return post("/api/saved", { ids }); }
export function quitApp()      { return post("/api/quit"); }

/* ── Profiles (see docs/API.md "Profiles") ───────────────── */

// { active, profiles: [{ id, name, data_directory, media_roots, active, posts, people }] }
export async function getProfiles() {
  const r = await get("/api/profiles");
  setPageProfile(r?.active);
  return r;
}
// { name, data_directory, media_roots } → { ok, profile, active, profiles } or { ok: false, error }
export function createProfile(body) { return post("/api/profiles", body); }
export function renameProfile(id, name) { return post(`/api/profiles/${seg(id)}`, { name }); }
// Forgets the profile; its files stay on disk.
export function deleteProfile(id) { return del(`/api/profiles/${seg(id)}`); }
// → { ok, active, profiles }, or { ok: false, error, busy } (409) while a job or a scan runs.
export function activateProfile(id) { return post(`/api/profiles/${seg(id)}/activate`); }

/* ── Deleting (files move to <root>/.feedvault-trash/) ───── */

// body { posts: [id], media: [mediaId] }; either list may be omitted. `from`: the page
// asking ("review", "feed", "post", "storage"), for the Trash page's History.
// → { ok, posts, media, files, bytes, errors: [{ path, error }] }
export function deleteItems({ posts, media, from } = {}) {
  const body = {};
  if (posts?.length) body.posts = posts;
  if (media?.length) body.media = media;
  if (from) body.from = from;
  return post("/api/delete", body);
}
export function getTrash()   { return get("/api/trash"); }
export function emptyTrash() { return post("/api/trash/empty"); }
// Trashed entries, newest deletion first → { total, files, bytes, upto, trash, authors,
// entries }. params: platform, author, person, since, before, upto, offset, limit. See docs/API.md "Trash contents".
export function getTrashItems(params = {}) { return get(`/api/trash/items${qs(params)}`); }
// Looks at every trashed file now → { ok, entries, files, bytes, missing }.
export function checkTrash() { return post("/api/trash/check"); }
// Permanently deletes entries' files: { keys } or { filter: { platform, author, person, since, before, upto } }
// → { ok, entries, keys, files, bytes, dropped, errors }
export function purgeTrash(body) { return post("/api/trash/purge", body); }
// Puts exactly those entries back (partial deletes too) → { ok, posts, files, errors }
export function restoreEntries(keys) { return post("/api/trash/restore", { keys, from: "trash" }); }
// What was deleted, restored and deleted for good, newest first → { total, upto, events }.
// params: offset, limit, post, upto. See docs/API.md "Trash history".
export function getTrashHistory(params = {}) { return get(`/api/trash/history${qs(params)}`); }

/* ── Review (keep or trash) ──────────────────────────────── */

// decision: "keep" or null to clear → { ok, posts }
export function setDecision(posts, decision) { return post("/api/review", { posts, decision }); }
// Moves posts' files back out of the trash → { ok, posts, files, errors }.
// `from`: "undo" for a toast's or Review's Undo, for the Trash page's History.
export function restorePosts(posts, { from } = {}) {
  return post("/api/trash/restore", from ? { posts, from } : { posts });
}

/* ── Duplicates (see docs/API.md "Duplicates") ───────────── */

// kind: "copies" | "content" | "similar" (+ threshold) → { kind, threshold, total, reposts, identical, pending, frees, identical_frees, dismissed, groups }
export function getDuplicates(params = {}) { return get(`/api/duplicates${qs(params)}`); }
// The background hashing worker → { running, paused, phase, done, total, bytes, hashed, fingerprinted, finished_at, errors }
export function getDuplicatesStatus() { return get("/api/duplicates/status"); }
// [{ group, keep }] → keeps one member per group, trashes the others
// → { ok, resolved, skipped: [{ group, error }], posts, copies, files, bytes, errors }
// A similar group goes alone, with the threshold it was listed at.
export function resolveDuplicates(groups, threshold) { return post("/api/duplicates/resolve", { groups, threshold }); }
// One creator's duplicate groups of every kind, for the person page's menu:
// scope { person } or { platform, author } → the number of groups.
export async function getCreatorDuplicateCount(scope) {
  const all = await Promise.all(["copies", "content", "similar"].map(kind => getDuplicates({ kind, ...scope, limit: 1 })));
  return all.reduce((n, r) => n + (r.total || 0), 0);
}
// Puts back exactly the trash entries a resolve made (its `keys`): an Undo.
export function restoreTrashKeys(keys) { return post("/api/trash/restore", { keys, from: "undo" }); }
// "Not a duplicate", stored until restored → { ok }
export function dismissDuplicate(group, threshold) { return post("/api/duplicates/dismiss", { group, threshold }); }
// Forgets a dismissal (Undo, Restore): the group shows again → { ok }
export function undismissDuplicate(group) { return del("/api/duplicates/dismiss", { group }); }
// kind (optional) → { dismissed: [{ id, kind, at, members: [{ type, id, post, path, thumb_url }] }] }
export function getDismissedDuplicates(kind) { return get(`/api/duplicates/dismissed${qs({ kind })}`); }

/* ── Tags (see docs/API.md "Tags") ───────────────────────── */

// [{ name, color, count, unused }], most used first
export function getTags() { return get("/api/tags"); }
// color: "#rrggbb" or null → { ok, color }
export function setTagColor(name, color) { return post("/api/tags/color", { name, color }); }
// Deletes those of `names` on no post at all (not even a trashed one) → { ok, deleted: [names] }
export function deleteUnusedTags(names) { return post("/api/tags/delete-unused", { names }); }
// → { ok, posts, added, removed, created }
export function applyTags(posts, { add = [], remove = [] } = {}) {
  return post("/api/tags/apply", { posts, add, remove });
}
// Merges into `to` when that tag exists → { ok, name, merged }
export function renameTag(from, to) { return post("/api/tags/rename", { from, to }); }
// → { ok, posts }
export function deleteTag(name) { return post("/api/tags/delete", { name }); }

/* ── Collections (see docs/API.md "Collections") ─────────── */

// [{ id, name, count, created_at, cover_post, cover }]
export function getCollections() { return get("/api/collections"); }
// The given collections take the places they held, in this order → { ok, collections }
export function reorderCollections(ids) { return post("/api/collections/reorder", { ids }); }
// → { ok, collection } or { ok: false, error } (bad or taken name)
export function createCollection(name) { return post("/api/collections", { name }); }
// → { collection, total, posts: [summary] }, in the collection's order
export function getCollection(id, params = {}) { return get(`/api/collections/${seg(id)}${qs(params)}`); }
export function renameCollection(id, name) { return post(`/api/collections/${seg(id)}/rename`, { name }); }
export function deleteCollection(id) { return post(`/api/collections/${seg(id)}/delete`); }
// → { ok, added: [ids] }
export function addToCollection(id, posts) { return post(`/api/collections/${seg(id)}/add`, { posts }); }
export function removeFromCollection(id, posts) { return post(`/api/collections/${seg(id)}/remove`, { posts }); }
// The given posts take the places they held, in this order.
export function orderCollection(id, posts) { return post(`/api/collections/${seg(id)}/order`, { posts }); }
// post: an id in the collection, or null for the first post
export function setCollectionCover(id, postId) { return post(`/api/collections/${seg(id)}/cover`, { post: postId }); }

/* ── People (see docs/API.md "People") ───────────────────── */

// [{ id, name, notes, created_at, gender, country, labels, avatar, accounts: [account], platforms, count, bytes, newest }], by name
export function getPeople() { return get("/api/people"); }
// { labels: [{ name, count }], genders: [{ name, count }], presets: [gender], countries: [code] }
export function getPeopleAttributes() { return get("/api/people/attributes"); }
// Throws ApiError with status 404 for an unknown id.
export function getPerson(id) { return get(`/api/people/${seg(id)}`); }
// accounts: [{ platform, id }] → { ok, person } or { ok: false, error }
export function createPerson(name, accounts = [], profiles) {
  return post("/api/people", profiles ? { name, accounts, profiles } : { name, accounts });
}
export function syncPerson(id) { return post(`/api/people/${seg(id)}/sync`); }
// changes: any of { name, notes, gender, country, labels, aliases, rating } → { ok, person }
export function updatePerson(id, changes) { return post(`/api/people/${seg(id)}`, changes); }
// Unlinks every account; posts are never touched → { ok, unlinked }
export function deletePerson(id) { return del(`/api/people/${seg(id)}`); }
// { add: [{ platform, id }], remove: [...] } → { ok, added, removed, person }
export function linkAccounts(id, { add = [], remove = [] } = {}) {
  return post(`/api/people/${seg(id)}/accounts`, { add, remove });
}
// Folds ids[1..] (and accounts) into ids[0] → { ok, person }. One of them
// set to Don't sync, whose switch would stop sources that sync now, answers
// { ok: false, confirm: true, sources: n } until sent again with confirm.
export function mergePeople(ids, { name, accounts = [], confirm = false } = {}) {
  return post("/api/people/merge", { ids, accounts, ...(name ? { name } : {}), ...(confirm ? { confirm: true } : {}) });
}
// What a person's picture can be made from (docs/API.md "Profile pictures"):
// { profile_pics: [{ key, name, at, account, url }], media: [{ id, post, kind, posted_at, thumb }] }
export function getAvatarChoices(id) { return get(`/api/people/${seg(id)}/avatar/choices`); }
// source: { media: id } or { profile_pic: key }; crop: { x, y, size }, a 2:3 portrait, or null (the
// default: the middle across, the upper part of a tall picture) → { ok, person }
export function setAvatar(id, source, crop) {
  return post(`/api/people/${seg(id)}/avatar`, crop ? { ...source, crop } : source);
}
// A picture file (a Blob) as the body, the crop in the query → { ok, person }
export function uploadAvatar(id, blob, crop) {
  return post(`/api/people/${seg(id)}/avatar${crop ? qs(crop) : ""}`, blob);
}
// → { ok, person }, without a picture
export function removeAvatar(id) { return del(`/api/people/${seg(id)}/avatar`); }
// { suggestions: [{ id, score, reason, reasons: [{ reason, detail }], accounts, person }], dismissed }
export function getSuggestions() { return get("/api/people/suggestions"); }
// Fetches that one link-in-bio page (when Settings allows it), lists the accounts it links to (adding none)
// and saves the page's address and the links it shows to the person's Links, those they do not have yet
// (one saved for someone else becomes theirs too: shared)
// → { ok, url, accounts: [{ platform, handle, url, profile_url, status, account, person, source }],
//     links: { saved, already, shared, dropped, over } }
export function bioImport(id, url) { return post(`/api/people/${seg(id)}/bio-import`, { url }); }
export function dismissSuggestion(id) { return post("/api/people/suggestions/dismiss", { id }); }

/* ── Links (any web address, any number of people's; never fetched) ── */

// { links: [link], sites: [{ site, count }] }. params: person (an id,
// "none": no creator, or "any": with one), kind ("social" | "other"), site,
// q, download ("todo" | "done" | "all": the downloads still to do, done or
// both; "none": the links that are not downloads), sort ("newest" |
// "oldest" | "site").
export function getLinks(params = {}, opts) { return get(`/api/links${qs(params)}`, opts); }
// body { url, title, notes, person, download (true: saved as a download, to do) } (or people: [ids]) → { ok, link }; a saved URL is
// { ok: false, error, id, link } (409), ``link`` the saved one, with its people.
export function createLink(body) { return post("/api/links", body); }
// Many links to no one (Unsorted), insert-only: pasted addresses or an exported bookmarks
// file's text (HTML, Firefox JSON) → { ok, saved, already, skipped, over }. `download`: the new
// ones are saved as downloads, to do.
export function importManyLinks(text, download = false) {
  return post("/api/links/import-many", download ? { text, download: true } : { text });
}
// The people most recently given a link, latest first → { people: [{ id, name, at }] }.
export function getRecentLinkPeople(limit = 10) { return get(`/api/people/recent-links${qs({ limit })}`); }
// changes: any of url, title, notes, person (one id or null: replaces every person), people ([ids]),
// download (true: a download, to do; false: not a download) or downloaded (true: it is downloaded,
// a link that is not a download becoming one; false: to download again).
export function updateLink(id, changes) { return post(`/api/links/${id}`, changes); }
export function deleteLink(id) { return del(`/api/links/${id}`); }
// Many links to one person (null: no one) or, `person` a list of ids, to
// those people: every other person of theirs goes. All or none → { ok,
// moved, links }; an id no link has is { ok: false, error, missing } (404).
// `ifPerson` (an id or null; for Undo): only the links that are that person's
// alone now move, the others come back in `skipped`.
export function assignLinks(ids, person, ifPerson) {
  const to = Array.isArray(person) ? { ids, people: person } : { ids, person };
  return post("/api/links/assign", ifPerson === undefined ? to : { ...to, if_person: ifPerson });
}
// Also to this person, their other people kept; all or none → { ok, added, links },
// `added` the ids that were not theirs yet. An id no link has: { ok: false, error, missing } (404).
export function addLinkPerson(ids, person) { return post("/api/links/add-person", { ids, person }); }
// Taken from this person, their other people kept → { ok, removed, links }; ids no link has are passed over.
export function removeLinkPerson(ids, person) { return post("/api/links/remove-person", { ids, person }); }
// `marks`: { download (true: downloads, to do; false: not downloads) and/or
// downloaded (true: downloaded; false: to download again) }, as updateLink's,
// their people kept; all or none → { ok, changed, missing, links }, `changed`
// the ids something changed for. An id no link has: { ok: false, error,
// missing } (404), unless `skipMissing` (for Undo): then passed over, listed
// in `missing`.
export function markLinksDownload(ids, marks, skipMissing = false) {
  return post("/api/links/to-download", skipMissing ? { ids, ...marks, skip_missing: true } : { ids, ...marks });
}
// → { ok, deleted }; ids no link has are passed over.
export function deleteLinks(ids) { return post("/api/links/delete", { ids }); }
// The ids take the places they held among the person's links → { ok, links }.
export function orderPersonLinks(personId, ids) { return post(`/api/people/${personId}/links/order`, { ids }); }

/* ── Jobs (see docs/API.md "Jobs") ───────────────────────── */

// { running, queued, jobs: [job] }, newest first
// desktop: this tab tells of new entries itself (visible, or desktop notifications): notify-send waits.
export function getJobs(desktop = false) { return get(`/api/jobs${desktop ? "?desktop=1" : ""}`); }
// [{ kind, label, params }]
export function getJobKinds() { return get("/api/jobs/kinds"); }
export function getJob(id) { return get(`/api/jobs/${seg(id)}`); }
// → { ok, job } or { ok: false, error }
export function startJob(kind, params = {}) { return post("/api/jobs", { kind, params }); }
// Lines numbered above `after` → { state, first, next, more, lines: [{ n, text }] }
export function getJobLog(id, after = 0, opts) { return get(`/api/jobs/${seg(id)}/log${qs({ after })}`, opts); }
// → { ok, job }; 409 { ok: false } once it has ended
export function cancelJob(id) { return post(`/api/jobs/${seg(id)}/cancel`); }
// { tool: "/abs/path" or "" for PATH } → { ok, config } or { ok: false, error }
export function saveToolPaths(tools) { return post("/api/config", { tools }); }

// Downloaders (docs/API.md "Downloaders"): found, version, latest, login, update.
export function getDownloaders()   { return get("/api/downloaders"); }
export function checkDownloaders() { return post("/api/downloaders/check"); }
// { profiles: { firefox: [names], chrome: [...], … } }: what a cookies session's "profile" can be.
export function getBrowserProfiles() { return get("/api/browsers/profiles"); }

// Opening a link in another browser (docs/API.md "Opening a link elsewhere").
// { browsers: [{ id, name, flatpak, profiles: [names] }], default: { browser, profile, private } | null }
export function getOpenBrowsers() { return get("/api/open/browsers"); }
// { url, browser?, profile?, private? } (no browser: the saved default's)
// → { ok, browser, profile, private } or { ok: false, error }
export function openLink(body) { return post("/api/open", body); }

/* ── Scripts (see docs/API.md "Scripts") ─────────────────── */

// Files on disk, read-only here: nothing in the API writes one.
// { dir, dir_refused, shell_template, scripts: [script] }, built-ins first
export function getScripts() { return get("/api/scripts"); }
// script with its content (the file's text, or a built-in's JSON)
export function getScript(id) { return get(`/api/scripts/${encodeURIComponent(id)}`); }
// { target?, url?, folder? } → { ok, job } or { ok: false, error }
export function runScript(id, inputs) { return post(`/api/scripts/${encodeURIComponent(id)}/run`, inputs); }

/* ── Sources (see docs/API.md "Sources") ─────────────────── */

// { sources: [source], suggestions: [suggestion] }
export function getSources() { return get("/api/sources"); }
// What adding a pasted link (or, with tool "instaloader", a profile name) would make:
// { ok, tool, platform, target, folder, source, choices, session }
// or { ok: false, error } (a link that is not accepted, see docs/API.md "Link routing").
export function resolveSource(url, opts, tool) { return get(`/api/sources/resolve${qs({ url, tool })}`, opts); }
// { tool?, target (a profile link, or an Instagram name with tool "instaloader"; any site's profile
//   link with tool "none": a profile only, no folder), folder?, person?, account?, preset? (a named
//   preset's id; none: Default), options? (with a preset: download only) } → { ok, source }
export function createSource(body) { return post("/api/sources", body); }
// What a source follows (docs/API.md "Presets"), one of:
//   { preset: id | null (Default), options?: { download?, full_history? } }: its own options go;
//   { custom: true, options }: every option sent is its own from then on;
//   { options: { download?, full_history? } }: those two are each source's, whatever it follows.
// → { ok, source }; 409 while its sync is queued or running
export function updateSource(id, body) { return post(`/api/sources/${seg(id)}`, body); }
// The person a source is added to (an id), or null for none; one tied to an account takes it along
// (docs/API.md "Sources") → { ok, source }
export function setSourcePerson(id, person) { return post(`/api/sources/${seg(id)}`, { person }); }
// A profile with no downloader (tool "none") made a source that downloads: the tool the routing table
// picks, ``folder`` (null: the default one), options with download on (docs/API.md "Profile only")
export function giveSourceTool(id, options, folder) {
  return post(`/api/sources/${seg(id)}`, { options, folder: folder || null });
}
// Settings → Profile only: the platforms never downloaded unless a source says otherwise
export function saveProfileOnlyPlatforms(platforms) { return post("/api/config", { profile_only_platforms: platforms }); }
// One platform's Default preset ({ option: value }; {} for none) → { ok, config } or { ok: false, error }
export function saveSourceDefaults(tool, platform, defaults) {
  return post("/api/config", { source_defaults: { [tool]: { [platform]: defaults } } });
}
// A named preset of one tool and platform: { tool, platform, name, options? } → { ok, preset }
export function createPreset(body) { return post("/api/presets", body); }
// { name?, options? } → { ok, preset }
export function updatePreset(id, body) { return post(`/api/presets/${seg(id)}`, body); }
// The sources following it go back to Default → { ok, sources: how many }
export function deletePreset(id) { return del(`/api/presets/${seg(id)}`); }
// The folder, files and posts stay → { ok }; 409 while its sync is queued or running
export function deleteSource(id) { return del(`/api/sources/${seg(id)}`); }
// → { ok, job } or { ok: false, error } (already queued, cannot be synced)
export function syncSource(id) { return post(`/api/sources/${seg(id)}/sync`); }
// Accept the new name its tool reported (the target changes, never the folder) → { ok, source }
export function acceptRename(id, to) { return post(`/api/sources/${seg(id)}/rename`, { to }); }
// Forget that suggestion → { ok, source }
export function dismissRename(id) { return del(`/api/sources/${seg(id)}/rename`); }
// → { ok, jobs, skipped, errors: [{ source, error }] }
export function syncAllSources() { return post("/api/sources/sync-all"); }
// { session?, pause? } → { ok, config } or { ok: false, error }
export function saveInstaloaderSettings(settings) { return post("/api/config", { instaloader: settings }); }
// Any of { "gallery-dl": { session }, "yt-dlp": { session }, youtube_max_seconds, routes } → { ok, config }
export function saveSettings(changes) { return post("/api/config", changes); }
// Cookies out of every yt-dlp info JSON under the media roots; apply false only counts.
// → { ok, applied, checked, files, failures, failed: [{ path, error }] } or { ok: false, error }
export function cleanInfoJsonCookies(apply) { return post("/api/yt-dlp/info-json-cookies", { apply }); }
