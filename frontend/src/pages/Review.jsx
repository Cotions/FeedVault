import { useCallback, useEffect, useLayoutEffect, useMemo, useReducer, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { getPosts, getPost, getAuthors, getPeople, getTags, getCollections, applyTags, deleteItems, setDecision, restorePosts } from "../lib/api";
import { setTagColors } from "../lib/tagColors";
import { useApi } from "../lib/useApi";
import { useClearToast, useToast } from "../lib/toast";
import { useJobs } from "../lib/jobs";
import { KINDS, albumLabel, excerpt, fmtBytes, fmtFullDate, fmtIso, fmtShortDate, platformLabel, authorFeedPath } from "../lib/fmt";
import { sameTag, tagsMatch, withTags } from "../lib/tags";
import RichText from "../components/RichText";
import TagChips from "../components/TagChips";
import TagInput from "../components/TagInput";
import CollectionDialog from "../components/CollectionDialog";
import Icon from "../components/Icon";
import PlatformIcon from "../components/PlatformIcon";
import CreatorPicker from "../components/CreatorPicker";
import { PHONE, restoreFocus, trapTab } from "../lib/layout";
import { useSwipe } from "../lib/swipe";
import { useFiltersOpen } from "../lib/useFiltersOpen";
import FiltersToggle from "../components/FiltersToggle";
import PageHeader from "../components/PageHeader";
import PageFrame from "../components/PageFrame";
import { PAGE, initial, listPlace, nextUndecided, reducer, undoLabel, undoneToast } from "../lib/reviewQueue";
import { forgetDeletion, noteDeletion, restoreNotes, restoredToast } from "../lib/restore";
import Video from "../components/Video";

/* Review: one unreviewed post at a time, decided from the keyboard.

   Queue model. The server's `review=unreviewed` list shrinks as posts are
   decided, so plain offset paging would skip posts. The queue keeps every post
   fetched in this session, in server order, with a local status (keep/trash).
   The server's unreviewed list is then exactly "our undecided posts, in order,
   followed by the ones not fetched yet", so the next page starts at
   offset = number of undecided posts we hold. Ids already held are filtered
   out as a guard against a rescan shifting things. Tagging can take a post
   out of a tag scope (or the untagged one) on the server too, so those are
   not counted either.

   Re-review (`again=1`): the same queue over every post in the scope, kept
   ones too, to go through a creator again. A keep leaves a post on that
   list and only a trash takes it off, so the offset counts every post held
   but the trashed ones (lib/reviewQueue.js's listPlace has both rules). A
   post kept before the session says so ("Kept"); K on it moves on and
   leaves it as it is, and so does undoing that K.

   A keep is a post seen: it stops counting as new (db.NEW, #220), and a
   new-only re-review drops it from its list like a first review does.
   Undoing the keep makes it new again.

   Undo (Z) goes back one decision at a time, this session only (the Trash
   page has the rest). The line beside the title says what it undoes next,
   and the post it brings back is marked ("Restored", "Back, undecided")
   until it is left. A toast only for what those do not say: a failure, or
   a note from the restore. Each decision closes the toast showing, so its
   hint ("Press K to keep it") never goes stale. */

const TOP_UP_BELOW = 10;
const PRELOAD_AHEAD = 2;
// Full posts kept in memory: past this many, those more than
// FULL_KEPT_BEHIND places behind the current one are dropped.
const FULL_KEPT = 80;
const FULL_KEPT_BEHIND = 30;
const MUTE_KEY = "feedvault.review.muted";
// "More from @author": thumbnails of their other posts, under the panel.
const MORE_SHOWN = 5;

/* The current author's other posts, unreviewed first (recent ones when
   none is left), from /api/posts: one request per author, kept for the
   session. Not on a phone, where the strip is not shown (no room). */
function useMoreFrom(cur) {
  const [more, setMore] = useState({});   // "platform:authorId" -> { posts, unreviewed }
  const asked = useRef(new Set());
  const platform = cur?.platform, authorId = cur?.author?.id;
  const key = platform && authorId ? `${platform}:${authorId}` : null;
  useEffect(() => {
    if (!key || asked.current.has(key) || window.matchMedia(PHONE).matches) return;
    asked.current.add(key);
    const base = { platform, author: authorId, sort: "posted", limit: MORE_SHOWN + 2 };
    const done = v => setMore(m => ({ ...m, [key]: v }));
    getPosts({ ...base, review: "unreviewed" })
      .then(r => (r.posts || []).length > 1 ? { posts: r.posts, unreviewed: true }
        : getPosts(base).then(a => ({ posts: a.posts || [], unreviewed: false })))
      .then(done, () => done({ posts: [], unreviewed: false }));
  }, [key, platform, authorId]);
  return key ? more[key] : undefined;
}

function readMuted() {
  try { return localStorage.getItem(MUTE_KEY) !== "0"; } catch { return true; }
}

function errorText(r, fallback) {
  const errs = r?.errors || [];
  if (errs.length) {
    const first = errs[0];
    return `${errs.length} file${errs.length === 1 ? "" : "s"} could not be moved: ${first.error} (${first.path})`;
  }
  return r?.error || fallback;
}

// The mark on the post an undo brought back, by what was undone.
const BACK_LABEL = { restored: "Restored", item: "Item restored", undecided: "Back, undecided", back: "Back" };

const SHORTCUTS = [
  ["K / Enter", "Keep, next post"],
  ["D / Delete", "Trash the whole post, next post"],
  ["X", "Trash only this item (the post stays)"],
  ["← / →", "Previous / next item in the post"],
  ["↑ / J", "Previous post (no decision)"],
  ["↓ / L", "Next post (skip, no decision)"],
  ["Space", "Play / pause video"],
  ["M", "Mute on / off (remembered)"],
  ["T", "Tag this post (Enter applies, Esc closes)"],
  ["C", "Add this post to a collection"],
  ["Z / Ctrl+Z", "Undo the last decision"],
  ["F", "Fullscreen"],
  ["?", "This help"],
];

// The Fullscreen API on the page (not on an iPhone).
const canFullscreen = typeof document !== "undefined" && document.fullscreenEnabled === true;

function Kbd({ children }) {
  return <kbd className="kbd">{children}</kbd>;
}

function ReviewSession({ scope, scopeControls, againTo }) {
  const toast = useToast();
  const clearToast = useClearToast();
  const { started } = useJobs();
  const [state, dispatch] = useReducer(reducer, initial);
  const { queue, status, pos, left, exhausted } = state;
  const [full, setFull] = useState({});           // id -> full post | { error }
  const [item, setItem] = useState(0);
  const [itemFor, setItemFor] = useState(null);
  const [undo, setUndo] = useState([]);
  const [back, setBack] = useState(null);         // { id, kind, n }: the post an undo brought back
  const backN = useRef(0);
  const [session, setSession] = useState({ kept: 0, trashed: 0, items: 0 });
  const [busy, setBusy] = useState(false);
  const [help, setHelp] = useState(false);
  const [muted, setMuted] = useState(readMuted);
  const [tagging, setTagging] = useState(false);
  const [collecting, setCollecting] = useState(false);
  const [tagsOf, setTagsOf] = useState({});      // id -> tags changed this session
  const tagsApi = useApi(getTags, 0);
  useEffect(() => { if (tagsApi.data) setTagColors(tagsApi.data); }, [tagsApi.data]);
  const busyRef     = useRef(false);
  const fetchingRef = useRef(false);
  const requested   = useRef(new Set());
  const videoRef    = useRef(null);
  const rootRef     = useRef(null);
  const stageRef    = useRef(null);
  const barRef      = useRef(null);

  const cur = pos < queue.length ? queue[pos] : null;
  const post = cur ? full[cur.id] : null;
  const media = post?.media || [];

  // A new current post starts on its first item.
  if ((cur?.id ?? null) !== itemFor) {
    setItemFor(cur?.id ?? null);
    setItem(0);
    setTagging(false);
  }
  // An undo's mark stays on its post until another one is current.
  if (back && back.id !== cur?.id) setBack(null);
  const safeItem = Math.min(item, Math.max(0, media.length - 1));
  const m = media[safeItem];

  // Upcoming undecided posts, for full-post fetches and media preloading.
  const upcoming = useMemo(() => {
    const out = [];
    for (let i = pos + 1; i < queue.length && out.length < PRELOAD_AHEAD; i++) {
      if (!status[queue[i].id]) out.push(queue[i]);
    }
    return out;
  }, [queue, status, pos]);
  const undecidedAhead = useMemo(() => {
    let n = 0;
    for (let i = pos; i < queue.length; i++) if (!status[queue[i].id]) n++;
    return n;
  }, [queue, status, pos]);
  const undecidedHeld = useMemo(() => queue.filter(p => !status[p.id]).length, [queue, status]);
  // A keep is a post seen (#220): it leaves the new-only list even on a
  // re-review, which then reads like a first one.
  const place = useMemo(() => listPlace(queue, status, {
    again: scope.again && !scope.new,
    outOfScope: p => !!tagsOf[p.id] && !tagsMatch(tagsOf[p.id], scope.tag, scope.untagged),
  }), [queue, status, tagsOf, scope]);
  // A re-review's total counts the posts kept this session: taken off it
  // as the answer comes, a K pressed while it was on its way included.
  const decidedRef = useRef(0);
  useEffect(() => { decidedRef.current = place.decided; });

  // Top up the queue when it runs low.
  useEffect(() => {
    if (exhausted || fetchingRef.current || undecidedAhead >= TOP_UP_BELOW) return;
    fetchingRef.current = true;
    const { again, ...filters } = scope;
    getPosts({ ...filters, ...(again ? {} : { review: "unreviewed" }), sort: "posted", offset: place.offset, limit: PAGE })
      .then(
        r => dispatch({ type: "loaded", posts: r.posts || [], total: Math.max(0, (r.total ?? 0) - decidedRef.current) }),
        e => dispatch({ type: "error", error: e }),
      )
      .finally(() => { fetchingRef.current = false; });
  }, [exhausted, undecidedAhead, place.offset, scope]);

  // Full posts (media lists) for the current one and the next few. Those
  // well behind the current one are let go as new ones come: a long session
  // no longer holds every post it went through. Going back that far fetches
  // the post again, as for one never shown.
  const placeRef = useRef({ queue, pos });
  useEffect(() => { placeRef.current = { queue, pos }; });
  const fetchFull = useCallback(p => {
    requested.current.add(p.id);
    const add = value => setFull(f => {
      const n = { ...f, [p.id]: value };
      if (Object.keys(n).length <= FULL_KEPT) return n;
      const { queue, pos } = placeRef.current;
      const near = new Set(queue.slice(Math.max(0, pos - FULL_KEPT_BEHIND)).map(q => String(q.id)));
      near.add(String(p.id));
      for (const id of Object.keys(n)) if (!near.has(id)) delete n[id];
      for (const id of requested.current) if (!near.has(String(id))) requested.current.delete(id);
      return n;
    });
    getPost(p.platform, p.post_id).then(add, e => add({ error: e }));
  }, []);
  useEffect(() => {
    for (const p of [cur, ...upcoming]) {
      if (p && !requested.current.has(p.id)) fetchFull(p);
    }
  }, [cur, upcoming, fetchFull]);

  // Preload: the next item of this post, and the first item of the next posts.
  const preloadVideos = [];
  const preloadImages = [];
  const nextInPost = media[safeItem + 1];
  if (nextInPost && !nextInPost.missing) (nextInPost.kind === "video" ? preloadVideos : preloadImages).push(nextInPost.url);
  for (const p of upcoming) {
    const first = full[p.id]?.media?.[0];
    if (first && !first.missing) (first.kind === "video" ? preloadVideos : preloadImages).push(first.url);
  }
  const imgKey = preloadImages.join("|");
  useEffect(() => {
    for (const url of imgKey ? imgKey.split("|") : []) { const im = new Image(); im.src = url; }
  }, [imgKey]);

  useEffect(() => {
    try { localStorage.setItem(MUTE_KEY, muted ? "1" : "0"); } catch { /* private mode */ }
    if (videoRef.current) videoRef.current.muted = muted;
  }, [muted]);

  /* ── Actions ───────────────────────────────────────────── */

  const run = useCallback(async fn => {
    if (busyRef.current) return;
    busyRef.current = true;
    setBusy(true);
    try { await fn(); }
    catch (e) { toast(e.message, "err"); }
    finally { busyRef.current = false; setBusy(false); }
  }, [toast]);

  // A post kept before this session (a re-review's) is not sent again: it
  // stays kept as it was, and its undo has nothing to clear.
  const keep = () => cur && run(async () => {
    clearToast();
    const already = cur.decision === "keep";
    if (!already) {
      const r = await setDecision([cur.id], "keep");
      if (!r?.ok) { toast(r?.error || "Could not mark as kept.", "err"); return; }
      started();   // a kept post is seen: the New count (jobs poll) follows now
    }
    setUndo(u => [...u, { type: "keep", post: cur, index: pos, already }]);
    setSession(s => ({ ...s, kept: s.kept + 1 }));
    dispatch({ type: "decide", id: cur.id, decision: "keep" });
  });

  // Each trash notes its deletion (lib/restore.js): an Undo of a delete
  // elsewhere (a toast's) must not put back one made here since.
  // The next post shows as D is pressed, before the server answers; a post
  // it could not trash comes back, with the error. The next key still
  // waits for the answer (run), so an Undo always has its entry.
  const trashPost = () => cur && run(async () => {
    clearToast();
    const target = cur, index = pos;
    dispatch({ type: "decide", id: target.id, decision: "trash" });
    let r;
    try {
      r = await deleteItems({ posts: [target.id], from: "review" });
    } catch (e) {
      dispatch({ type: "undecide", id: target.id, index });
      throw e;
    }
    if (!r?.posts?.includes(target.id)) {
      dispatch({ type: "undecide", id: target.id, index });
      toast(errorText(r, "The post could not be trashed."), "err");
      return;
    }
    started();   // the new counts (jobs poll) follow now
    if (r.errors?.length) toast(errorText(r, ""), "err");
    setUndo(u => [...u, { type: "trash", post: target, index, token: noteDeletion([target.id]) }]);
    setSession(s => ({ ...s, trashed: s.trashed + 1 }));
  });

  const trashItem = () => cur && m && run(async () => {
    clearToast();
    const r = await deleteItems({ media: [m.id], from: "review" });
    if (!r?.media?.includes(m.id)) { toast(errorText(r, "The item could not be trashed."), "err"); return; }
    if (r.errors?.length) toast(errorText(r, ""), "err");
    const token = noteDeletion([cur.id]);
    let postGone = false;
    try {
      const fp = await getPost(cur.platform, cur.post_id);
      setFull(f => ({ ...f, [cur.id]: fp }));
      setItem(i => Math.min(i, Math.max(0, (fp.media?.length || 1) - 1)));
    } catch (e) {
      if (e.status !== 404) throw e;
      postGone = true;
    }
    setUndo(u => [...u, { type: "item", post: cur, index: pos, itemIndex: safeItem, postGone, token }]);
    setSession(s => ({ ...s, items: s.items + 1, trashed: s.trashed + (postGone ? 1 : 0) }));
    if (postGone) {
      toast("That was the last item: the post is gone.");
      dispatch({ type: "decide", id: cur.id, decision: "trash" });
    }
  });

  // Back on the post of the decision undone, marked ("Restored", "Back,
  // undecided"), and the line beside the title moves on: a toast too only
  // when something went wrong or the restore has a note.
  const undoLast = () => undo.length && run(async () => {
    clearToast();
    const e = undo[undo.length - 1];
    const id = e.post.id;
    const whole = e.type === "trash" || e.postGone;
    let r = null;
    if (e.type === "keep") {
      if (!e.already) {
        const d = await setDecision([id], null);
        if (!d?.ok) { toast(d?.error || "Undo failed.", "err"); return; }
        started();   // new again: the New count follows now
      }
      setSession(s => ({ ...s, kept: s.kept - 1 }));
      dispatch({ type: "undecide", id, index: e.index });
    } else {
      r = await restorePosts([id], { from: "undo" });
      if (!r?.posts?.includes(id)) {
        const t = restoredToast(r, [e.post], whole ? "post" : "item");
        toast(t.text, t.kind, t.link);
        return;
      }
      forgetDeletion([id], e.token);
      started();   // the new counts (jobs poll) follow now
      // Restoring re-indexes the post and gives its media new ids (#90): it
      // is read again before the session goes back to it, so the stage shows
      // it at once rather than "Loading…", and its queue cover is the new one.
      let fp;
      try { fp = await getPost(e.post.platform, e.post.post_id); } catch (err) { fp = { error: err }; }
      requested.current.add(id);
      setFull(f => ({ ...f, [id]: fp }));
      dispatch({ type: "restored", id, cover: fp.cover });
      if (whole) {
        setSession(s => ({ ...s, trashed: s.trashed - 1, items: s.items - (e.type === "item" ? 1 : 0) }));
        dispatch({ type: "undecide", id, index: e.index });
      } else {
        setSession(s => ({ ...s, items: s.items - 1 }));
        dispatch({ type: "goto", index: e.index });
      }
      // On the item that came back, not the post's first.
      setItemFor(id);
      setItem(e.type === "item" ? e.itemIndex : 0);
      setTagging(false);
    }
    setUndo(u => u.slice(0, -1));
    setBack({ id, kind: e.type === "keep" ? (e.already ? "back" : "undecided") : whole ? "restored" : "item", n: ++backN.current });
    const t = undoneToast(e, r, { keys: !window.matchMedia(PHONE).matches });
    if (t.kind === "err" || restoreNotes(r)) toast(t.text, t.kind, t.link);
  });

  const curTags = cur ? tagsOf[cur.id] ?? post?.tags ?? cur.tags ?? [] : [];
  // Not through run(): a tag typed while a keep or trash is on its way still
  // goes out, for the post it was typed on.
  const tagPost = async ({ add = [], remove = [] }) => {
    if (!cur) return;
    const id = cur.id, base = curTags;
    try {
      const r = await applyTags([id], { add, remove });
      if (!r?.ok) { toast(r?.error || "Could not change the tags.", "err"); return; }
      if (!r.posts?.includes(id)) { toast("This post is no longer in the index.", "err"); return; }
      const known = tagsApi.data || [];
      const names = add.map(a => known.find(t => sameTag(t.name, a))?.name || a);
      setTagsOf(t => ({ ...t, [id]: withTags(t[id] ?? base, names, remove) }));
      tagsApi.reload();
    } catch (e) {
      toast(e.message, "err");
    }
  };

  const stepItem = d => media.length > 1 && setItem(i => (Math.min(i, media.length - 1) + d + media.length) % media.length);
  // A swipe across the stage pages the post's items, as ← and → do. Not a
  // decision: the same move pages, and a stray one would trash files (#159).
  const swipe = useSwipe(stepItem);

  function togglePlay() {
    const v = videoRef.current;
    if (!v) return;
    if (v.paused) v.play().catch(() => {}); else v.pause();
  }

  // Fullscreen: Review's own, where the browser has the API. An iPhone has
  // it for a <video> only (document.fullscreenEnabled is not there, #159):
  // the video's own fullscreen then, and on any other item no button.
  const videoFullscreen = !canFullscreen && m?.kind === "video" && !m.missing
    && typeof HTMLVideoElement !== "undefined" && "webkitEnterFullscreen" in HTMLVideoElement.prototype;
  function toggleFullscreen() {
    if (canFullscreen) {
      if (document.fullscreenElement) document.exitFullscreen?.();
      else rootRef.current?.requestFullscreen?.().catch(() => {});
    } else if (videoFullscreen) {
      try { videoRef.current?.webkitEnterFullscreen(); } catch { /* not ready yet */ }
    }
  }

  // Latest handlers for the one window listener.
  const openTags = () => cur && !post?.error && setTagging(true);
  const openCollections = () => cur && post && !post.error && setCollecting(true);
  // After a collection change: the post's list of collections, without a reload flash.
  const collectionsChanged = () => {
    const p = cur;
    getPost(p.platform, p.post_id).then(fp => setFull(f => ({ ...f, [p.id]: fp })), () => {});
  };
  const keys = { keep, trashPost, trashItem, undoLast, stepItem, togglePlay, toggleFullscreen, openTags,
                 openCollections, blocked: collecting };
  const keysRef = useRef(keys);
  useEffect(() => { keysRef.current = keys; });

  useEffect(() => {
    function onKey(e) {
      const t = e.target;
      if (/^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName) || t.isContentEditable) return;
      // A focused button or link handles its own Enter/Space: Enter on the
      // author's link opens it, it does not keep the post.
      if (t.closest?.("button, a[href], summary") && (e.key === "Enter" || e.key === " ")) return;
      const k = keysRef.current;
      if (k.blocked) return;                    // a dialog has the keyboard
      const key = e.key.length === 1 ? e.key.toLowerCase() : e.key;
      if ((e.ctrlKey || e.metaKey) && key === "z") { e.preventDefault(); k.undoLast(); return; }
      if (e.ctrlKey || e.metaKey || e.altKey) return;
      let handled = true;
      switch (key) {
        case "?":          setHelp(h => !h); break;
        case "Escape":     if (document.fullscreenElement) handled = false; else setHelp(false); break;
        case "k": case "Enter":      k.keep(); break;
        case "d": case "Delete":     k.trashPost(); break;
        case "x":          k.trashItem(); break;
        case "ArrowLeft":  k.stepItem(-1); break;
        case "ArrowRight": k.stepItem(1); break;
        case "ArrowUp": case "j":    dispatch({ type: "prev" }); break;
        case "ArrowDown": case "l":  dispatch({ type: "next" }); break;
        case " ":          k.togglePlay(); break;
        case "m":          setMuted(v => !v); break;
        case "z":          k.undoLast(); break;
        case "f":          k.toggleFullscreen(); break;
        case "t":          k.openTags(); break;
        case "c":          k.openCollections(); break;
        default:           handled = false;
      }
      if (handled) e.preventDefault();
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  // Mouse clicks on the action buttons must not leave focus there, or the next
  // Enter would press the button again instead of meaning "keep".
  function act(e, fn) { e.currentTarget.blur(); fn(); }

  // The shortcuts dialog keeps Tab inside it (#159), and on closing gives
  // focus back to what had it, or, when that was nothing (the buttons let
  // go of it, see act), to its own "Keyboard shortcuts" button.
  const helpRef = useRef(null);
  const helpBtnRef = useRef(null);
  useEffect(() => {
    if (!help) return;
    const prev = document.activeElement;
    const btn = helpBtnRef.current;
    function onKey(e) { trapTab(e, helpRef.current); }
    document.addEventListener("keydown", onKey, true);
    return () => {
      document.removeEventListener("keydown", onKey, true);
      if (prev && prev !== document.body && document.contains(prev)) restoreFocus(prev);
      else restoreFocus(btn);
    };
  }, [help]);

  // The next post's details start at their top, not where the last one's
  // were scrolled to (the panel stays mounted: focus inside it stays put).
  const infoRef = useRef(null);
  const curId = cur?.id;
  useLayoutEffect(() => {
    if (infoRef.current) infoRef.current.scrollTop = 0;
  }, [curId]);

  // "More from @author" takes what the panel has left under the post's
  // details: two rows of thumbnails, one, or none, so it never squeezes
  // the caption, Tag or Collection out of sight. The room is the details'
  // box (it grows to fill the panel) plus the strip's own, less what the
  // details hold: the same whether the strip shows or not, so it settles.
  const more = useMoreFrom(cur);
  const moreShown = (more?.posts || []).filter(p => p.id !== cur?.id && !status[p.id]).slice(0, MORE_SHOWN);
  const moreRef = useRef(null);
  const [moreRows, setMoreRows] = useState(0);
  const hasMore = moreShown.length > 0;
  useLayoutEffect(() => {
    const side = infoRef.current?.parentElement;
    if (!side || !hasMore) return;
    function fit() {
      const info = infoRef.current, strip = moreRef.current;
      if (!info || !strip) return;
      let rows = 1;
      if (!window.matchMedia("(max-width: 1000px)").matches) {
        const kids = info.children;
        const content = kids.length ? kids[kids.length - 1].getBoundingClientRect().bottom - kids[0].getBoundingClientRect().top + 6 : 0;
        const gap = parseFloat(getComputedStyle(side).rowGap) || 0;
        const shown = strip.offsetHeight ? strip.offsetHeight + gap : 0;
        const room = info.clientHeight + shown - content;
        // Its title and spacing, then one row of square thumbnails, a
        // fifth of the width each.
        const thumb = (info.clientWidth - 6 - 24) / 5;
        rows = room >= gap + 42 + thumb ? 1 : 0;
      }
      setMoreRows(r => r === rows ? r : rows);
    }
    fit();
    const seen = new ResizeObserver(fit);
    seen.observe(side);
    for (const el of infoRef.current?.children || []) seen.observe(el);
    return () => seen.disconnect();
  });

  // On a phone the decision buttons are a bar fixed at the bottom, and the
  // stage gets what the first screen has left between the page above it and
  // that bar (at most 55vh), so the item and its buttons show without a
  // scroll. Measured from layout, never from the scroll position, again
  // whenever the page above or the bar changes size. The bar's height goes
  // to --review-bar-h, for the room kept under the page. The
  // screen height is the tallest seen at this width: a keyboard or a
  // phone's toolbar showing must not shrink the stage under the post.
  useLayoutEffect(() => {
    const phone = window.matchMedia(PHONE);
    const root = document.documentElement.style;
    let width = null, screenH = 0;
    function set(style, name, value) {
      if (style.getPropertyValue(name) !== value) style.setProperty(name, value);
    }
    function fit() {
      const stage = stageRef.current;
      if (!stage) return;
      if (!phone.matches) {
        stage.style.removeProperty("--stage-h");
        root.removeProperty("--review-bar-h");
        return;
      }
      if (window.innerWidth !== width) { width = window.innerWidth; screenH = 0; }
      screenH = Math.max(screenH, window.innerHeight);
      const bar = barRef.current?.offsetHeight || 0;
      const top = stage.getBoundingClientRect().top + window.scrollY;
      const room = screenH - top - bar - 12;
      set(stage.style, "--stage-h", `${Math.round(Math.max(200, Math.min(room, screenH * 0.55)))}px`);
      set(root, "--review-bar-h", `${bar}px`);
    }
    fit();
    const seen = new ResizeObserver(fit);
    seen.observe(document.body);
    if (barRef.current) seen.observe(barRef.current);
    window.addEventListener("resize", fit);
    return () => {
      seen.disconnect();
      window.removeEventListener("resize", fit);
      root.removeProperty("--review-bar-h");
    };
  }, []);

  /* ── Render ────────────────────────────────────────────── */

  const handle = cur?.author?.handle || "unknown";
  const alt = cur ? excerpt(cur.text, 140) || `Post by @${handle}` : "";
  const skipped = undecidedHeld - undecidedAhead;
  const doneAll = !cur && exhausted;
  const marked = cur && back?.id === cur.id ? back : null;
  const last = undo.length ? undoLabel(undo[undo.length - 1]) : null;
  const sessionDone = session.kept + session.trashed;
  const sessionTotal = sessionDone + (left || 0);
  const pct = n => sessionTotal ? Math.min(100, (n / sessionTotal) * 100) : 0;
  const authorName = cur?.author?.name && cur.author.name !== handle ? cur.author.name : null;

  let stage;
  if (state.error && !cur) {
    stage = <div className="review-empty"><Icon name="warn" size={28} /><p>Could not load posts: {state.error.message}</p></div>;
  } else if (doneAll) {
    stage = (
      <div className="review-empty">
        <Icon name="check" size={34} className="review-done-mark" />
        <h3>{scope.again ? "Re-review done" : scope.new ? "Nothing new left to review" : "Nothing left to review in this scope"}</h3>
        <p className="mono">
          this session: {session.kept} kept · {session.trashed} trashed{session.items ? ` · ${session.items} items` : ""}
        </p>
        {skipped > 0 && (
          <button type="button" className="btn-secondary" onClick={() => dispatch({ type: "goto", index: nextUndecided(queue, status, -1) })}>
            Back to the {skipped} skipped post{skipped === 1 ? "" : "s"}
          </button>
        )}
        {!scope.again && (
          <Link className="btn-secondary" to={againTo} title="The same scope again, with the posts you kept">
            <Icon name="refresh" size={14} />Re-review all posts, kept too
          </Link>
        )}
        {undo.length > 0 && <p className="dim">Press <Kbd>Z</Kbd> to undo the last decision.</p>}
      </div>
    );
  } else if (!cur) {
    stage = <div className="review-empty dim">Loading…</div>;
  } else if (post?.error) {
    stage = (
      <div className="review-empty">
        <Icon name="warn" size={28} />
        <p>{post.error.status === 404 ? "This post is no longer in the index." : `Could not load this post: ${post.error.message}`}</p>
        <p className="dim">Press <Kbd>↓</Kbd> to skip it.</p>
      </div>
    );
  } else if (!post) {
    stage = cur.cover && cur.cover.poster !== false
      ? <img className="review-media is-placeholder" src={cur.cover.url} alt={alt} onError={e => { e.currentTarget.style.visibility = "hidden"; }} />
      : <div className="review-empty dim">Loading…</div>;
  } else if (media.length === 0) {
    stage = <div className="review-text"><RichText text={post.text || "(no text)"} className="is-large" /></div>;
  } else if (m.missing) {
    stage = <div className="review-empty"><Icon name="warn" size={28} /><p>This file is missing on disk.</p></div>;
  } else if (m.kind === "video") {
    stage = (
      <Video
        key={m.id}
        ref={videoRef}
        className="review-media"
        src={m.url}
        poster={m.poster_url || m.thumb_url || undefined}
        autoPlay
        loop
        controls
        playsInline
        muted={muted}
        tabIndex={-1}
        aria-label={alt}
        onLoadedMetadata={e => { e.currentTarget.muted = muted; e.currentTarget.play().catch(() => {}); }}
      />
    );
  } else {
    stage = <img key={m.id} className="review-media" src={m.url} alt={alt} />;
  }

  return (
    <PageFrame className="review-page">
      {/* What Z undoes next, on the title's line: there it takes no height
          from the panel (the post's info has little left at 1280x800) and
          moves no button. */}
      <PageHeader
        className="review-head"
        title={scope.again ? "Re-review" : "Review"}
        actions={last && (
          <p className="review-last" title={`Last: ${last}`}>
            <Icon name="undo" size={12} />
            <span><span className="dim">Last:</span> {last}</span>
          </p>
        )}
      />
      <div className="review" ref={rootRef}>
        <div className="review-stage" ref={stageRef} {...swipe}>
          {stage}
          {/* Lit for a moment on the post an undo brought back: a new one each undo. */}
          {marked && <span key={marked.n} className="review-back-ring" aria-hidden="true" />}
          {media.length > 1 && cur && (
            <>
              <button type="button" className="carousel-arrow prev" onClick={e => act(e, () => stepItem(-1))} aria-label="Previous item (←)">
                <Icon name="chevLeft" size={20} />
              </button>
              <button type="button" className="carousel-arrow next" onClick={e => act(e, () => stepItem(1))} aria-label="Next item (→)">
                <Icon name="chevRight" size={20} />
              </button>
              <span className="carousel-count">{safeItem + 1}/{media.length}</span>
            </>
          )}
          {/* On the media, not in the bar: one control fewer under Keep.
              Mute only for a video: a picture has nothing to mute. */}
          {cur && (canFullscreen || videoFullscreen || (m?.kind === "video" && !m.missing)) && (
            <div className="review-stage-tools">
              {(canFullscreen || videoFullscreen) && (
                <button type="button" className="review-fullscreen" onClick={e => act(e, toggleFullscreen)} title="Fullscreen (F)" aria-label="Fullscreen">
                  <Icon name="expand" size={15} />
                </button>
              )}
              {m?.kind === "video" && !m.missing && (
                <button type="button" className="review-fullscreen review-mute" onClick={e => act(e, () => setMuted(v => !v))}
                        aria-pressed={muted} title={muted ? "Muted: press to unmute (M)" : "Mute (M)"} aria-label="Mute">
                  <Icon name={muted ? "volumeOff" : "volume"} size={15} />
                </button>
              )}
            </div>
          )}
          {busy && <span className="review-busy"><Icon name="refresh" size={14} className="spin" /></span>}
          <div hidden aria-hidden="true">
            {preloadVideos.map(url => <Video key={url} src={url} preload="auto" muted />)}
          </div>
        </div>

        <aside className="review-side">
          {scopeControls}

          <div className="review-progress">
            <span className="review-left">{left == null ? "…" : left.toLocaleString()}</span>
            <span className="dim">{scope.again ? "left in this pass" : "left to review"}</span>
            <span className="review-session">
              <span className="review-pill is-kept">{session.kept} kept</span>
              <span className="review-sep"> · </span>
              <span className="review-pill is-trashed">{session.trashed} trashed</span>
              {session.items > 0 && <><span className="review-sep"> · </span><span className="review-pill">{session.items} item{session.items === 1 ? "" : "s"}</span></>}
            </span>
            {/* This session's share of what it started with: kept and
                trashed out of those plus what is left. */}
            <span className="review-bar" role="progressbar" aria-label="This session's progress"
                  aria-valuemin={0} aria-valuemax={sessionTotal || 1} aria-valuenow={sessionDone}>
              <span className="review-bar-kept" style={{ width: `${pct(session.kept)}%` }} />
              <span className="review-bar-trashed" style={{ width: `${pct(session.trashed)}%` }} />
            </span>
          </div>

          {/* Above the post's details: Keep stays put from one post to the
              next, and the panel ends where its content does (no gap
              between the details and the buttons). On a phone, a bar
              fixed at the bottom: Keep and Trash post, then one row. */}
          <div className="review-actions" ref={barRef}>
            <button type="button" className="btn-keep" onClick={e => act(e, keep)} disabled={!cur || busy}>
              <Icon name="check" size={15} />Keep<Kbd>K</Kbd>
            </button>
            <button type="button" className="btn-danger" onClick={e => act(e, trashPost)} disabled={!cur || busy}>
              <Icon name="trash" size={15} />Trash post<Kbd>D</Kbd>
            </button>
            {/* Always there on a desktop, so the row under it never moves
                between posts; in the small row on a phone, for an album. */}
            <button
              type="button"
              className={`btn-danger-soft review-trash-item${media.length > 1 ? "" : " is-single"}`}
              onClick={e => act(e, trashItem)}
              disabled={media.length < 2 || !m || busy}
              title={cur && media.length < 2 ? "This post has a single item" : undefined}
            >
              <Icon name="trash" size={14} />Trash <span className="review-wide">this </span>item<Kbd>X</Kbd>
            </button>
            <div className="review-actions-row review-nav">
              <button type="button" className="btn-secondary" onClick={e => act(e, () => dispatch({ type: "prev" }))} title="Previous post (↑ or J)" aria-label="Previous post">
                <Icon name="arrowUp" size={14} />Previous<Kbd>↑</Kbd>
              </button>
              <button type="button" className="btn-secondary" onClick={e => act(e, () => dispatch({ type: "next" }))} disabled={!cur} title="Skip to the next post (↓ or L)">
                <Icon name="skip" size={14} />Skip<Kbd>↓</Kbd>
              </button>
              <button type="button" className="btn-secondary" onClick={e => act(e, undoLast)} disabled={!undo.length || busy} title="Undo the last decision (Z)">
                <Icon name="undo" size={14} />Undo<Kbd>Z</Kbd>
              </button>
              <button type="button" className="btn-secondary review-help-btn" ref={helpBtnRef} onClick={e => act(e, () => setHelp(true))} title="Keyboard shortcuts (?)" aria-label="Keyboard shortcuts">
                <Icon name="keyboard" size={14} />Keys<Kbd>?</Kbd>
              </button>
            </div>
          </div>

          {cur && (
            <div className="review-info" ref={infoRef}>
              <div className="review-card">
              <div className="review-byline">
                <PlatformIcon platform={cur.platform} />
                <Link to={authorFeedPath(cur.platform, cur.author)} className="post-byline-handle" title={`@${handle}`}>@{handle}</Link>
                {authorName && <span className="review-author-name" title={authorName}>{authorName}</span>}
              </div>
              <div className="review-meta">
                <time dateTime={fmtIso(cur.posted_at)} title={fmtFullDate(cur.posted_at)}>{fmtShortDate(cur.posted_at)}</time>
                <span className="dim"> · {cur.kind}</span>
                {cur.media_count > 1 && <span className="dim"> · {cur.media_count} items</span>}
                {cur.bytes > 0 && <span className="dim"> · {fmtBytes(cur.bytes)}</span>}
                {marked && (
                  <span className="chip review-back" title="Undone: this post is back where it was">
                    <Icon name="undo" size={11} />{BACK_LABEL[marked.kind]}
                  </span>
                )}
                {cur.decision === "keep" && status[cur.id] !== "trash" && (
                  <span className="chip review-kept" title="Marked as kept before this session"><span className="kept-dot" aria-hidden="true" />Kept</span>
                )}
              </div>
              </div>
              {post?.album && <div className="review-album"><span className="dim">{albumLabel(post.platform)}</span> {post.album}</div>}
              {cur.text
                ? <div className="review-caption"><RichText text={cur.text} /></div>
                : <p className="dim review-caption">No caption.</p>}
              <div className="review-organize">
              <div className="review-tags">
                <TagChips tags={curTags} onRemove={name => tagPost({ remove: [name] })} busy={busy} />
                {tagging ? (
                  <TagInput
                    autoFocus
                    tags={tagsApi.data || []}
                    exclude={curTags}
                    placeholder="Tag this post…"
                    onAdd={name => { setTagging(false); tagPost({ add: [name] }); }}
                    onClose={() => setTagging(false)}
                  />
                ) : (
                  <button type="button" className="btn-ghost review-tag-btn" onClick={e => act(e, openTags)} disabled={!!post?.error}>
                    <Icon name="tag" size={13} />Tag<Kbd>T</Kbd>
                  </button>
                )}
              </div>
              <div className="review-collections">
                {post?.collections?.length > 0 && (
                  <ul className="tag-chips">
                    {post.collections.map(c => (
                      <li key={c.id} className="tag-chip is-collection"><Link to={`/collections/${c.id}`} title={c.name}><span className="tag-chip-name">{c.name}</span></Link></li>
                    ))}
                  </ul>
                )}
                <button type="button" className="btn-ghost review-tag-btn" onClick={e => act(e, openCollections)} disabled={!post || !!post.error}>
                  <Icon name="bookmark" size={13} />Collection<Kbd>C</Kbd>
                </button>
              </div>
              </div>
            </div>
          )}
          {/* Out of the info, which shrinks and scrolls on a short window:
              there it could scroll out of sight under a long caption. */}
          {cur && (
            <Link className="text-link review-open" to={`/p/${encodeURIComponent(cur.platform)}/${encodeURIComponent(cur.post_id)}`}>
              Open post page
            </Link>
          )}
          {/* The author's other posts: one still in this queue is gone to
              here, any other opens on its page. */}
          {cur && moreShown.length > 0 && (
            <section className="review-more" ref={moreRef} data-rows={moreRows} aria-label={`More from @${handle}`}>
              <h3 className="review-more-title">
                More from <span className="review-more-handle">@{handle}</span>
                <span className="dim">{more.unreviewed ? "unreviewed" : "recent"}</span>
              </h3>
              <ul className="review-more-grid">
                {moreShown.map(p => {
                  const at = queue.findIndex(q => q.id === p.id);
                  const thumb = p.cover && p.cover.poster !== false ? p.cover.url : null;
                  const label = excerpt(p.text, 80) || `${p.kind} post, ${fmtShortDate(p.posted_at)}`;
                  const body = (
                    <>
                      {thumb ? <img src={thumb} alt="" loading="lazy" /> : <span className="review-more-text">{excerpt(p.text, 40) || p.kind}</span>}
                      {p.media_count > 1 && <span className="review-more-count">{p.media_count}</span>}
                    </>
                  );
                  return (
                    <li key={p.id}>
                      {at !== -1 ? (
                        <button type="button" className="review-more-item" title={`Review: ${label}`} aria-label={`Review: ${label}`}
                                onClick={e => act(e, () => dispatch({ type: "goto", index: at }))}>{body}</button>
                      ) : (
                        <Link className="review-more-item" to={`/p/${encodeURIComponent(p.platform)}/${encodeURIComponent(p.post_id)}`}
                              title={`Open: ${label}`} aria-label={`Open: ${label}`}>{body}</Link>
                      )}
                    </li>
                  );
                })}
              </ul>
            </section>
          )}

        </aside>

        {collecting && cur && post && (
          <CollectionDialog
            posts={[cur.id]}
            member={(post.collections || []).map(c => c.id)}
            onChanged={collectionsChanged}
            onClose={() => setCollecting(false)}
          />
        )}

        {help && (
          <div className="review-help" role="dialog" aria-modal="true" aria-label="Keyboard shortcuts" onClick={() => setHelp(false)}>
            <div className="review-help-box" ref={helpRef} onClick={e => e.stopPropagation()}>
              <h3 className="modal-title">Keyboard shortcuts</h3>
              <dl>
                {SHORTCUTS.map(([k, d]) => (
                  <div key={k}><dt><Kbd>{k}</Kbd></dt><dd>{d}</dd></div>
                ))}
              </dl>
              <p className="dim">Trashing moves files to the trash folder; undo, or the Trash page, brings them back.</p>
              <button type="button" className="btn-secondary" onClick={() => setHelp(false)} autoFocus>Close</button>
            </div>
          </div>
        )}
      </div>
    </PageFrame>
  );
}

export default function Review() {
  const [params, setParams] = useSearchParams();
  const platform = params.get("platform") || "";
  const author   = params.get("author") || "";
  const person   = params.get("person") || "";
  const kind     = params.get("kind") || "";
  const order    = params.get("order") === "asc" ? "asc" : "desc";
  const tag      = params.get("tag") || "";
  const untagged = !tag && params.get("untagged") === "1";
  const newOnly  = params.get("new") === "1";
  const again    = params.get("again") === "1";
  const collection = /^\d+$/.test(params.get("collection") || "") ? params.get("collection") : "";
  const scope    = useMemo(() => ({ platform, author, person, kind, order, tag: tag ? [tag] : [], untagged, new: newOnly, collection, again }),
    [platform, author, person, kind, order, tag, untagged, newOnly, collection, again]);
  const scopeKey = JSON.stringify(scope);

  // A creator account sets its platform too: one filter, not two (a person
  // and a platform are two).
  const active = [author || person, !author && platform, kind, tag || untagged, collection, newOnly, again, order === "asc"].filter(Boolean).length;
  const [filtersOpen, setFiltersOpen] = useFiltersOpen();
  // On a desktop the open filters are a popover beside the panel (#293):
  // Esc, or a click outside them, folds them again.
  useEffect(() => {
    if (!filtersOpen) return;
    function inside(t) { return !!t.closest?.(".review-filters, .picker-list, .picker-pop"); }
    function onDown(e) { if (!inside(e.target) && !window.matchMedia(PHONE).matches) setFiltersOpen(false); }
    function onKey(e) {
      if (e.key !== "Escape" || e.target.tagName === "INPUT" || window.matchMedia(PHONE).matches) return;
      e.preventDefault();
      setFiltersOpen(false);
      document.querySelector(".review-filters .filters-toggle")?.focus();
    }
    document.addEventListener("mousedown", onDown);
    window.addEventListener("keydown", onKey);
    return () => { document.removeEventListener("mousedown", onDown); window.removeEventListener("keydown", onKey); };
  }, [filtersOpen, setFiltersOpen]);

  const { data: authorsData } = useApi(getAuthors, 0);
  const { data: peopleData } = useApi(getPeople, 0);
  const { data: tagsData } = useApi(getTags, 0);
  const { data: collectionsData } = useApi(getCollections, 0);
  const collections = collectionsData || [];
  const authors = useMemo(() => authorsData || [], [authorsData]);
  const platforms = useMemo(() => {
    const set = new Set(authors.map(a => a.platform).filter(Boolean));
    if (platform) set.add(platform);
    return [...set].sort();
  }, [authors, platform]);

  function setParam(changes) {
    const next = new URLSearchParams(params);
    for (const [k, v] of Object.entries(changes)) { if (v) next.set(k, v); else next.delete(k); }
    setParams(next, { replace: true });
  }
  // This scope again, kept posts too: where the done screen goes on to.
  const againParams = new URLSearchParams(params);
  againParams.set("again", "1");

  const controls = (
    <div className={`review-filters${filtersOpen ? " is-open" : ""}`}>
      <FiltersToggle open={filtersOpen} onToggle={() => setFiltersOpen(v => !v)} active={active} controls="review-scope" />
      {/* One labelled line per filter: the selects alone read as a stack
          of values ("New and old", "Unreviewed only") with no question. */}
      <div className="review-scope" id="review-scope" role="group" aria-label="Review scope">
        <label className="review-field">
          <span>Platform</span>
          <select className="sort-select" value={platform} onChange={e => setParam({ platform: e.target.value, author: "" })}>
            <option value="">All platforms</option>
            {platforms.map(p => <option key={p} value={p}>{platformLabel(p)}</option>)}
          </select>
        </label>
        <label className="review-field">
          <span>Kind</span>
          <select className="sort-select" value={kind} onChange={e => setParam({ kind: e.target.value })}>
            <option value="">All kinds</option>
            {KINDS.map(k => <option key={k} value={k}>{k}</option>)}
          </select>
        </label>
        <div className="review-field">
          <span aria-hidden="true">Creator</span>
          <CreatorPicker
            className="review-scope-author"
            people={peopleData || []}
            accounts={authors}
            platform={person ? "" : platform}
            allLabel="Any creator"
            value={person ? { person } : author ? { platform, id: author } : null}
            onChange={c => {
              if (!c) setParam({ author: "", person: "" });
              else if (c.person) setParam({ person: String(c.person.id), author: "", platform: "" });
              else setParam({ platform: c.account.platform, author: c.account.id, person: "" });
            }}
          />
        </div>
        <label className="review-field">
          <span>Tag</span>
          <select
            className="sort-select review-scope-tag"
            value={untagged ? "__untagged" : tag}
            onChange={e => {
              const v = e.target.value;
              setParam(v === "__untagged" ? { untagged: "1", tag: "" } : { tag: v, untagged: "" });
            }}
          >
            <option value="">Any tag</option>
            <option value="__untagged">Untagged only</option>
            {tag && !(tagsData || []).some(t => t.name === tag) && <option value={tag}>{tag}</option>}
            {(tagsData || []).map(t => <option key={t.name} value={t.name}>{t.name} ({t.count})</option>)}
          </select>
        </label>
        {(collections.length > 0 || collection) && (
          <label className="review-field">
            <span>Collection</span>
            <select className="sort-select review-scope-collection" value={collection}
                    onChange={e => setParam({ collection: e.target.value })}>
              <option value="">Any collection</option>
              {collection && !collections.some(c => String(c.id) === collection) && (
                <option value={collection} disabled>collection {collection}</option>
              )}
              {collections.map(c => <option key={c.id} value={String(c.id)}>{c.name} ({c.count})</option>)}
            </select>
          </label>
        )}
        <label className="review-field">
          <span>Seen</span>
          <select className="sort-select" value={newOnly ? "1" : ""} onChange={e => setParam({ new: e.target.value })}>
            <option value="">New and old</option>
            <option value="1">New since last visit</option>
          </select>
        </label>
        <label className="review-field">
          <span>Review status</span>
          <select className="sort-select" value={again ? "1" : ""} onChange={e => setParam({ again: e.target.value })}>
            <option value="">Unreviewed only</option>
            <option value="1">Kept posts too</option>
          </select>
        </label>
        <label className="review-field">
          <span>Order</span>
          <select className="sort-select" value={order} onChange={e => setParam({ order: e.target.value === "asc" ? "asc" : "" })}>
            <option value="desc">Newest first</option>
            <option value="asc">Oldest first</option>
          </select>
        </label>
      </div>
    </div>
  );

  // A new scope is a new session: fresh queue, counts and undo stack.
  return <ReviewSession key={scopeKey} scope={scope} scopeControls={controls} againTo={`/review?${againParams}`} />;
}
