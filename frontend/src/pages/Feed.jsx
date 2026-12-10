import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, useLocation, useNavigationType, useSearchParams } from "react-router-dom";
import { focusLost, restoreFocus } from "../lib/layout";
import { getPosts, getPostsSummary, getAuthors, getPeople, getTags, getCollections, deleteItems, setDecision, markSeen } from "../lib/api";
import { setTagColors } from "../lib/tagColors";
import { useApi } from "../lib/useApi";
import { useSelection } from "../lib/useSelection";
import { useScan } from "../lib/scan";
import { useJobs } from "../lib/jobs";
import { useToast } from "../lib/toast";
import { useUndoDelete } from "../lib/useUndoDelete";
import { KINDS, platformLabel, fmtBytes, fmtInt, plural, postPath } from "../lib/fmt";
import { sameTag, searchTags, tagsMatch, withTags } from "../lib/tags";
import { personPath, personText, accountText, matches } from "../lib/people";
import PostCard from "../components/PostCard";
import Masonry from "../components/Masonry";
import { estimatePostHeight } from "../lib/masonry";
import Icon from "../components/Icon";
import ConfirmDialog from "../components/ConfirmDialog";
import DeleteErrors from "../components/DeleteErrors";
import SelectionBar from "../components/SelectionBar";
import { setBrowse } from "../lib/browse";
import { useCardKeys } from "../lib/cardKeys";
import BulkTagDialog from "../components/BulkTagDialog";
import CollectionDialog from "../components/CollectionDialog";
import CreatorPicker from "../components/CreatorPicker";
import FiltersToggle from "../components/FiltersToggle";
import ActionMenu from "../components/ActionMenu";
import { useFiltersOpen } from "../lib/useFiltersOpen";
import PageHeader from "../components/PageHeader";

const PAGE = 60;
const MAX_LIMIT = 200;
const FILTERS = ["platform", "kind", "author", "person", "collection", "review", "tag", "untagged", "new", "notification", "sort"];
const SUMMARY_DELAY = 250;
// The post opened from each Feed history entry (location.key → post id):
// Back focuses its card again (#149).
const OPENED = new Map();
const postKey = p => p.id;

export default function Feed() {
  const { refreshKey, running, start } = useScan();
  const [params, setParams] = useSearchParams();
  const rawQ     = params.get("q") || "";
  // Already debounced: the header search box pushes to the URL after a pause.
  const q        = rawQ.trim();
  const platform = params.get("platform") || "";
  const kind     = params.get("kind") || "";
  const author   = params.get("author") || "";
  const person   = params.get("person") || "";
  const sort     = params.get("sort") === "saved" ? "saved" : "posted";
  const reviewP  = params.get("review");
  const review   = reviewP === "unreviewed" || reviewP === "kept" ? reviewP : "";
  const tagKey   = JSON.stringify(params.getAll("tag").filter(t => t.trim()));
  const untagged = params.get("untagged") === "1";
  const newOnly  = params.get("new") === "1";
  const collection = /^\d+$/.test(params.get("collection") || "") ? params.get("collection") : "";
  // A notification's posts: what one sync brought (the sidebar's list).
  const notification = /^\d+$/.test(params.get("notification") || "") ? params.get("notification") : "";
  const { newCount, newUntil, started } = useJobs();
  const [seenTick, setSeenTick] = useState(0);         // bumped by "Mark all seen"

  const filters = useMemo(() => ({ q, platform, kind, author, person, collection, review, tag: JSON.parse(tagKey), untagged, new: newOnly, notification, sort }),
    [q, platform, kind, author, person, collection, review, tagKey, untagged, newOnly, notification, sort]);
  const tagFilter = filters.tag;
  const filterKey = JSON.stringify(filters);

  // One result object tagged with the filters it answers. While a new filter
  // loads, the old cards stay on screen (dimmed) instead of flashing empty.
  const [result, setResult] = useState({ key: null, posts: [], total: 0, error: null });
  const [loadingMore, setLoadingMore] = useState(false);
  const busy     = useRef(false);
  const countRef = useRef(0);
  const sentinel = useRef(null);
  // Posts a delete took off the list while the server moves them: a page
  // read meanwhile still has them, and must not bring them back.
  const hiding   = useRef(new Set());
  const shown    = list => (hiding.current.size ? list.filter(p => !hiding.current.has(p.id)) : list);

  useEffect(() => { countRef.current = result.key === filterKey ? result.posts.length : 0; });

  useEffect(() => {
    let alive = true;
    // After a rescan, reload as many posts as were already shown so the scroll
    // position still has content under it.
    const limit = Math.min(MAX_LIMIT, Math.max(PAGE, countRef.current));
    getPosts({ ...filters, offset: 0, limit }).then(
      r     => { if (alive) setResult({ key: filterKey, posts: shown(r.posts || []), total: r.total ?? 0, error: null }); },
      error => { if (alive) setResult(prev => ({ ...prev, key: filterKey, error })); },
    );
    return () => { alive = false; };
  }, [filters, filterKey, refreshKey, seenTick]);

  /* ── "Would free": size of everything the filters match ─ */
  // Only with a filter: unfiltered, it is the whole archive (see Storage).
  // Built from the cleaned values, so ?review=bogus or a blank q is no filter.
  const anyFilter  = !!(rawQ || FILTERS.some(f => f !== "sort" && params.get(f)));
  // A creator's (or a person's) feed: the creator is the page's scope, not
  // one of its filters. "← All posts" leaves it; the Filters count and
  // "clear filters" are about the rest (#238).
  const scoped     = !!(author || person);
  const SCOPE      = person ? ["person"] : author ? ["platform", "author"] : [];
  const otherFilter = !!(rawQ || FILTERS.some(f => f !== "sort" && !SCOPE.includes(f) && params.get(f)));
  const summaryKey = q || platform || kind || author || person || collection || review || tagFilter.length || untagged || newOnly || notification
    ? JSON.stringify({ q, platform, kind, author, person, collection, review, tag: tagFilter, untagged, new: newOnly, notification }) : null;
  const [summary, setSummary] = useState({ key: null, data: null });
  const [summaryTick, setSummaryTick] = useState(0);    // bumped after a delete or keep
  useEffect(() => {
    if (!summaryKey) return;
    // Debounced with the filters and cancelled when they change again, so a
    // run of quick changes ends in one request whose answer cannot be stale.
    const ctrl = new AbortController();
    const t = setTimeout(() => {
      getPostsSummary(JSON.parse(summaryKey), { signal: ctrl.signal }).then(
        data  => setSummary({ key: summaryKey, data }),
        error => { if (error.name !== "AbortError") setSummary({ key: summaryKey, data: null }); },
      );
    }, SUMMARY_DELAY);
    return () => { clearTimeout(t); ctrl.abort(); };
  }, [summaryKey, refreshKey, summaryTick, seenTick]);
  const freeable = summary.key === summaryKey ? summary.data : null;

  const current = result.key === filterKey;
  const posts   = result.posts;
  const hasMore = current && !result.error && posts.length < result.total;

  // Back from a post: focus goes to the card that was opened once it is
  // rendered again, not to <body>, so the next Tab goes on from there
  // (#149). The scroll position is ScrollManager's. Kept by history entry,
  // as ScrollManager keeps its positions; dropped once anything else has
  // focus. A click (or Enter) on a card's link notes the card.
  const location = useLocation();
  const navType = useNavigationType();
  const refocus = useRef(navType === "POP" ? OPENED.get(location.key) ?? null : null);
  useEffect(() => {
    const id = refocus.current;
    if (id == null || !current) return;
    if (!focusLost()) { refocus.current = null; return; }
    const card = document.querySelector(`.masonry .post-card[data-post-id="${CSS.escape(String(id))}"]`);
    const link = card?.querySelector("a.post-cover, a.post-textbody");
    if (!link) return;
    refocus.current = null;
    restoreFocus(link);
  }, [posts, current]);

  const loadMore = useCallback(async () => {
    if (busy.current || !hasMore) return;
    busy.current = true;
    setLoadingMore(true);
    try {
      const r = await getPosts({ ...filters, offset: posts.length, limit: PAGE });
      setResult(prev => {
        if (prev.key !== filterKey) return prev;
        const seen = new Set(prev.posts.map(p => p.id));
        const more = shown(r.posts || []).filter(p => !seen.has(p.id));
        return { ...prev, posts: [...prev.posts, ...more], total: r.total ?? prev.total };
      });
    } catch { /* the button stays, the user can retry */ }
    finally {
      busy.current = false;
      setLoadingMore(false);
    }
  }, [hasMore, filters, filterKey, posts.length]);

  /* ── Select mode ─────────────────────────────────────── */
  const toast = useToast();
  const undoOf = useUndoDelete();
  const [confirmDel, setConfirmDel] = useState(false);
  const [tagging,    setTagging]    = useState(false);
  const [collecting, setCollecting] = useState(false);
  const [delErrors,  setDelErrors]  = useState(null);
  // A new filter shows different cards: drop a selection the user can no longer see.
  const sel = useSelection(posts, { resetKey: filterKey, escapeBlocked: confirmDel || tagging || collecting });
  const selectedPosts = sel.selectedItems;
  useCardKeys({ selectMode: sel.active, onToggle: sel.toggle });
  const selectedCount = sel.count;
  function noteOpened(e) {
    if (sel.active) return;
    const card = e.target.closest?.(":is(a.post-cover, a.post-textbody, a.post-excerpt)")?.closest(".post-card");
    if (!card) return;
    OPENED.set(location.key, card.dataset.postId);
    // The post page steps along the loaded posts; Back lands on the last one shown.
    const key = location.key;
    setBrowse(posts, postPath, id => OPENED.set(key, String(id)), result.total);
  }
  const selectedBytes = selectedPosts.reduce((n, p) => n + (p.bytes || 0), 0);
  // Text-only posts have none: their dialog says no "(0 media, 0 B)".
  const selectedMedia = selectedPosts.reduce((n, p) => n + (p.media_count || 0), 0);

  const [keeping, setKeeping] = useState(false);
  async function runKeep() {
    setKeeping(true);
    try {
      const ids = selectedPosts.map(p => p.id);
      const r = await setDecision(ids, "keep");
      if (!r?.ok) { toast(r?.error || "Could not mark as kept.", "err"); return; }
      const done = new Set(r.posts || ids);
      // Under the Unreviewed filter a kept post no longer belongs in the list,
      // nor under New: a kept post is seen (#220).
      const leaves = review === "unreviewed" || newOnly;
      setResult(prev => ({
        ...prev,
        posts: leaves
          ? prev.posts.filter(p => !done.has(p.id))
          : prev.posts.map(p => (done.has(p.id) ? { ...p, decision: "keep" } : p)),
        total: leaves ? Math.max(0, prev.total - done.size) : prev.total,
      }));
      sel.clear();
      setSummaryTick(t => t + 1);
      started();   // the New count (jobs poll) follows now
      toast(`${done.size} post${done.size === 1 ? "" : "s"} marked as kept.`);
    } catch (e) {
      toast(e.message, "err");
    } finally {
      setKeeping(false);
    }
  }

  // What the count showed stops being new (up to its newest post: one
  // indexed since stays new); the sidebar and Creators counts follow with
  // the jobs poll.
  const [marking, setMarking] = useState(false);
  async function runMarkSeen() {
    setMarking(true);
    try {
      const r = await markSeen(newUntil);
      if (!r?.ok) { toast(r?.error || "Could not mark the posts seen.", "err"); return; }
      started();
      setSeenTick(t => t + 1);
      toast(`${plural(newCount, "new post")} marked seen.`);
    } catch (e) {
      toast(e.message, "err");
    } finally {
      setMarking(false);
    }
  }

  function onTagged(r, add, remove) {
    setTagging(false);
    const done = new Set(r.posts || []);
    // Tag names as the server spells them, for those that already existed.
    const known = tagsApi.data || [];
    add = add.map(a => known.find(t => sameTag(t.name, a))?.name || a);
    // A post whose tags no longer pass the tag filters leaves the list.
    const wanted = [...tagFilter, ...searchTags(q)];
    setResult(prev => {
      const posts = prev.posts.map(p => (done.has(p.id) ? { ...p, tags: withTags(p.tags, add, remove) } : p));
      const kept = posts.filter(p => !done.has(p.id) || tagsMatch(p.tags, wanted, untagged));
      return { ...prev, posts: kept, total: Math.max(0, prev.total - (posts.length - kept.length)) };
    });
    tagsApi.reload();
    setSummaryTick(t => t + 1);
    const parts = [r.added && `${r.added} tag${r.added === 1 ? "" : "s"} added`,
                   r.removed && `${r.removed} removed`].filter(Boolean);
    toast(`${done.size} post${done.size === 1 ? "" : "s"}: ${parts.join(", ") || "nothing to change"}.`);
  }

  // The cards leave as the delete is confirmed, before the server answers
  // (a big trash or archive can take it a moment): what it could not
  // delete comes back where it was, still selected, with the error, and
  // the Undo comes with its answer.
  async function runDelete() {
    const chosen = selectedPosts;
    const ids = chosen.map(p => p.id);
    const want = new Set(ids);
    const at = new Map(posts.map((p, i) => [p.id, i]));
    const key = result.key;
    for (const id of ids) hiding.current.add(id);
    setResult(prev => {
      const kept = prev.posts.filter(p => !want.has(p.id));
      return { ...prev, posts: kept, total: Math.max(0, prev.total - (prev.posts.length - kept.length)) };
    });
    setConfirmDel(false);
    setDelErrors(null);
    const putBack = back => {
      for (const id of ids) hiding.current.delete(id);
      if (!back.length) return;
      setResult(prev => {
        if (prev.key !== key) return prev;      // another filter's list now: it reads them from the server
        const list = [...prev.posts];
        const have = new Set(list.map(p => p.id));
        const missing = back.filter(p => !have.has(p.id)).sort((a, b) => at.get(a.id) - at.get(b.id));
        for (const p of missing) list.splice(Math.min(at.get(p.id), list.length), 0, p);
        return { ...prev, posts: list, total: prev.total + missing.length };
      });
    };
    try {
      const r = await deleteItems({ posts: ids, from: "feed" });
      const gone = new Set(r?.posts || []);
      putBack(chosen.filter(p => !gone.has(p.id)));
      sel.drop(gone);
      if (!r?.ok && gone.size === 0) { toast(r?.error || "Nothing could be deleted.", "err"); return; }
      // The sidebar's and the chip's new counts come with the jobs poll: now, not in 15 s.
      if (gone.size) { setSummaryTick(t => t + 1); started(); }
      setDelErrors(r.errors?.length ? r.errors : null);
      if (gone.size) {
        toast(`${plural(gone.size, "post")} moved to the trash (${plural(r.files ?? 0, "file")} including metadata, ${fmtBytes(r.bytes ?? 0)}).`,
          "ok", undoOf(chosen.filter(p => gone.has(p.id))));
      }
      if (gone.size < ids.length && !r.errors?.length) {
        toast(`${plural(ids.length - gone.size, "post")} could not be deleted.`, "err");
      }
    } catch (e) {
      putBack(chosen);
      toast(e.message, "err");
    }
  }

  // Infinite scroll: fetch the next page when the sentinel nears the viewport.
  useEffect(() => {
    const el = sentinel.current;
    if (!el || !hasMore) return;
    const io = new IntersectionObserver(entries => {
      if (entries.some(e => e.isIntersecting)) loadMore();
    }, { rootMargin: "900px 0px" });
    io.observe(el);
    return () => io.disconnect();
  }, [hasMore, loadMore]);

  const authorsApi = useApi(getAuthors, refreshKey);
  const peopleApi  = useApi(getPeople, refreshKey);
  const tagsApi    = useApi(getTags, refreshKey);
  useEffect(() => { if (tagsApi.data) setTagColors(tagsApi.data); }, [tagsApi.data]);
  const allTags    = tagsApi.data || [];
  const collectionsApi = useApi(getCollections, refreshKey);
  const collections = collectionsApi.data || [];
  const selectedCollection = collection ? collections.find(c => String(c.id) === collection) : null;
  const authors    = useMemo(() => authorsApi.data || [], [authorsApi.data]);
  const platforms  = useMemo(() => {
    const set = new Set(authors.map(a => a.platform).filter(Boolean));
    if (platform) set.add(platform);
    return [...set].sort();
  }, [authors, platform]);

  function setParam(changes) {
    const next = new URLSearchParams(params);
    for (const [k, v] of Object.entries(changes)) {
      next.delete(k);
      if (Array.isArray(v)) v.forEach(x => next.append(k, x));
      else if (v) next.set(k, v);
    }
    setParams(next);
  }

  function onTagFilter(value) {
    if (value === "__untagged") setParam({ untagged: "1", tag: [] });
    else if (value) setParam({ tag: [...tagFilter, value], untagged: "" });
  }

  // Author ids are only unique within a platform, so an account carries both.
  function onCreator(c) {
    if (!c) setParam({ author: "", person: "" });
    else if (c.person) setParam({ person: String(c.person.id), author: "", platform: "" });
    else setParam({ platform: c.account.platform, author: c.account.id, person: "" });
  }
  // A search names people or accounts too: offer their pages above the posts
  // (#263). Accounts a person already holds show under that person.
  const searchHits = useMemo(() => {
    if (!q || q.startsWith("tag:") || person || author) return null;
    const people = (peopleApi.data || []).filter(p => matches(personText(p), q));
    const held = new Set((peopleApi.data || []).flatMap(p => (p.accounts || []).map(a => `${a.platform}:${a.id}`)));
    const accounts = authors.filter(a => !held.has(`${a.platform}:${a.id}`) && matches(accountText(a), q));
    return people.length || accounts.length ? { people: people.slice(0, 8), accounts: accounts.slice(0, 8) } : null;
  }, [q, person, author, peopleApi.data, authors]);
  const selectedAuthor = author
    ? authors.find(a => (a.id === author || a.aliases?.includes(author)) && (!platform || a.platform === platform)) : null;
  const selectedPerson = person ? (peopleApi.data || []).find(p => String(p.id) === person) : null;
  // The account shown's person ({ id, name }), for the way back to them (#259).
  const authorPerson = selectedAuthor?.person || null;

  // Counted as Review counts them: a creator account sets its platform too,
  // so the two are one filter (a person and a platform are two). Each tag
  // counts. Sort does not: it stays in sight, as does the header's search.
  // A creator's feed leaves its scope out of the count.
  const activeFilters = [!scoped && (author || person), !author && platform, ...tagFilter, untagged, kind, collection, review, newOnly, notification]
    .filter(Boolean).length;
  // The filters fold behind a toggle; Sort stays beside it.
  const [filtersOpen, setFiltersOpen] = useFiltersOpen();

  // Keeps the sort, and a creator's feed its creator.
  function clearFilters() {
    const next = new URLSearchParams();
    for (const k of SCOPE) if (params.get(k)) next.set(k, params.get(k));
    if (sort === "saved") next.set("sort", "saved");
    setParams(next);
  }
  const allPosts = sort === "saved" ? "/?sort=saved" : "/";

  const firstLoad = result.key === null && !result.error;
  const error = current ? result.error : null;
  const showEmpty = current && !error && result.total === 0;
  // Review's scope for the creator or person shown (and New with it).
  const reviewScope = { ...(person ? { person } : { ...(platform ? { platform } : {}), author }), ...(newOnly ? { new: "1" } : {}) };

  return (
    <>
      <PageHeader
        title={q ? "Results" : notification && !author && !person && !tagFilter.length ? "From one sync"
          : newOnly && !author && !person && !tagFilter.length ? "New since last visit"
          : selectedPerson ? selectedPerson.name : selectedAuthor ? `@${selectedAuthor.handle}`
          : tagFilter.length === 1 ? <span className="page-title-tag"><Icon name="tag" size={17} />{tagFilter[0]}</span>
          : selectedCollection ? <span className="page-title-tag"><Icon name="bookmark" size={17} />{selectedCollection.name}</span> : "Feed"}
        sub={
          <span className="page-count"
                title={freeable ? `Deleting every match would move ${fmtInt(freeable.posts)} post${freeable.posts === 1 ? "" : "s"} (${fmtBytes(freeable.bytes)}) to the trash` : undefined}>
            {current && !error
              ? q ? `${plural(result.total, "result")} for “${q}”` : plural(result.total, "post")
              : "…"}
          </span>
        }
        back={scoped && (
          <Link to={allPosts} className="btn-secondary btn-back feed-all-posts" title="Leave this creator: the whole feed">
            <Icon name="back" size={15} /><span className="feed-head-label">All posts</span>
          </Link>
        )}
        actions={<>
          {newCount > 0 && !rawQ && !scoped && (
            // Its name in short on a phone, so the head keeps one row.
            <button type="button" className="btn-secondary feed-mark-seen" onClick={runMarkSeen} disabled={marking}
                    title="These new posts stop being new; any indexed since stay new">
              <Icon name="eye" size={14} /><span className="feed-head-label">{marking ? "Marking…" : "Mark all seen"}</span>
            </button>
          )}
          {/* In the head, as on Creators: the filter bar keeps its row. */}
          {posts.length > 0 && (
            <button
              type="button"
              className={`btn-secondary select-toggle${sel.active ? " is-on" : ""}`}
              onClick={() => (sel.active ? sel.exit() : sel.enter())}
              aria-pressed={sel.active}
              title={sel.active ? "Leave select mode (Esc)" : "Select posts to tag, keep or delete"}
            >
              <Icon name={sel.active ? "close" : "check"} size={14} />
              {sel.active ? "Done" : "Select"}
            </button>
          )}
        </>}
      />
      <div className="card feed">
        <div className={`feed-filters feed-fold${filtersOpen ? " is-open" : ""}`} role="group" aria-label="Filters">
          <FiltersToggle open={filtersOpen} onToggle={() => setFiltersOpen(v => !v)} active={activeFilters} controls="feed-scope" />
          <div className="feed-scope" id="feed-scope">
            <button
              type="button"
              className={`btn-secondary select-toggle${newOnly ? " is-on" : ""}`}
              aria-pressed={newOnly}
              onClick={() => setParam({ new: newOnly ? "" : "1" })}
              title="Only posts indexed since you last marked everything seen"
            >
              {/* "since last visit" stays in the name, and in sight from 1366px wide. */}
              <Icon name="refresh" size={13} />
              <span>New<span className="feed-new-more"> since last visit</span>{newCount > 0 ? ` (${fmtInt(newCount)})` : ""}</span>
            </button>
            <label className="filter">
              <span>Platform</span>
              <select className="sort-select" value={platform} onChange={e => setParam({ platform: e.target.value, author: "" })}>
                <option value="">All</option>
                {platforms.map(p => <option key={p} value={p}>{platformLabel(p)}</option>)}
              </select>
            </label>
            <label className="filter">
              <span>Kind</span>
              <select className="sort-select" value={kind} onChange={e => setParam({ kind: e.target.value })}>
                <option value="">All</option>
                {KINDS.map(k => <option key={k} value={k}>{k}</option>)}
              </select>
            </label>
            <div className="filter filter-author">
              <span>Creator</span>
              <CreatorPicker
                people={peopleApi.data || []}
                accounts={authors}
                platform={person ? "" : platform}
                value={person ? { person } : author ? { platform, id: author } : null}
                allLabel="Any creator"
                onChange={onCreator}
              />
            </div>
            <label className="filter filter-tags">
              <span>Tag</span>
              <select className="sort-select" value="" onChange={e => onTagFilter(e.target.value)}>
                <option value="">{untagged ? "Untagged" : tagFilter.length ? "Add another…" : "Any tag"}</option>
                {!untagged && <option value="__untagged">Untagged only</option>}
                {allTags.filter(t => !tagFilter.some(f => sameTag(f, t.name))).map(t => (
                  <option key={t.name} value={t.name}>{t.name} ({t.count})</option>
                ))}
              </select>
            </label>
            {notification && (
              <ul className="tag-chips filter-tag-chips" aria-label="Sync filter">
                <li className="tag-chip"><span><Icon name="bell" size={11} />this sync&apos;s posts</span>
                  <button type="button" className="tag-chip-x" onClick={() => setParam({ notification: "" })} aria-label="Remove the sync filter">
                    <Icon name="close" size={10} />
                  </button>
                </li>
              </ul>
            )}
            {(tagFilter.length > 0 || untagged) && (
              <ul className="tag-chips filter-tag-chips" aria-label="Tag filters">
                {untagged && (
                  <li className="tag-chip"><span>untagged</span>
                    <button type="button" className="tag-chip-x" onClick={() => setParam({ untagged: "" })} aria-label="Remove the untagged filter">
                      <Icon name="close" size={10} />
                    </button>
                  </li>
                )}
                {tagFilter.map(t => (
                  <li key={t} className="tag-chip"><span><Icon name="tag" size={11} /><span className="tag-chip-name">{t}</span></span>
                    <button type="button" className="tag-chip-x" onClick={() => setParam({ tag: tagFilter.filter(x => x !== t) })} aria-label={`Remove the ${t} filter`}>
                      <Icon name="close" size={10} />
                    </button>
                  </li>
                ))}
              </ul>
            )}
            {(collections.length > 0 || collection) && (
              <label className="filter filter-collection">
                <span>Collection</span>
                <select className="sort-select" value={collection} onChange={e => setParam({ collection: e.target.value })}
                        title={selectedCollection?.name}>
                  <option value="">Any</option>
                  {collection && !selectedCollection && <option value={collection} disabled>collection {collection}</option>}
                  {collections.map(c => <option key={c.id} value={String(c.id)}>{c.name} ({c.count})</option>)}
                </select>
              </label>
            )}
            <label className="filter">
              <span>Review status</span>
              <select className="sort-select" value={review} onChange={e => setParam({ review: e.target.value })}>
                <option value="">All</option>
                <option value="unreviewed">Unreviewed</option>
                <option value="kept">Kept</option>
              </select>
            </label>
          </div>
          <label className="filter filter-sort">
            <span>Sort</span>
            <select className="sort-select" value={sort} onChange={e => setParam({ sort: e.target.value === "saved" ? "saved" : "" })}>
              <option value="posted">Newest posted</option>
              <option value="saved">Newest saved</option>
            </select>
          </label>
          {otherFilter && (
            <button type="button" className="btn-ghost filter-clear" onClick={clearFilters}>
              <Icon name="close" size={12} /> {rawQ && !activeFilters ? "Clear search" : "Clear filters"}
            </button>
          )}
          <div className="page-head-spacer" />
          {newOnly && !author && !person && (
            <Link className="btn-secondary review-link" to="/review?new=1" title="Keep or trash the new posts, one by one">
              <Icon name="review" size={14} />Review new posts
            </Link>
          )}
          {scoped && (
            <>
              <Link
                className="btn-secondary review-link"
                to={`/review?${new URLSearchParams(reviewScope)}`}
                title={`Keep or trash this ${person ? "person" : "creator"}'s unreviewed posts, one by one`}
              >
                <Icon name="review" size={14} />Review this {person ? "person" : "creator"}
              </Link>
              {/* Re-review, and a person's page, wait in its ⋯ menu. */}
              <ActionMenu
                className="feed-scope-menu"
                label={`More for this ${person ? "person" : "creator"}`}
                items={[
                  { label: "Re-review", icon: "refresh", to: `/review?${new URLSearchParams({ ...reviewScope, again: "1" })}`,
                    title: `Go through all of this ${person ? "person" : "creator"}'s posts again, the kept ones too: they stay kept unless you trash them` },
                  person && { label: "Person", icon: "users", to: personPath(person), title: "Accounts, handles and notes of this person" },
                  // One account's posts: back to its person, or to its card in
                  // Creators (its ⋯ menu, its sync) when it has none (#259).
                  selectedAuthor && !person && (authorPerson
                    ? { label: `Open ${authorPerson.name}`, icon: "users", to: personPath(authorPerson.id),
                        title: `${authorPerson.name}: their accounts, sources and notes` }
                    : { label: "Creator card", icon: "users",
                        to: `/creators?${new URLSearchParams({ q: selectedAuthor.handle || selectedAuthor.id })}`,
                        title: `@${selectedAuthor.handle || selectedAuthor.id}'s card in Creators: Sync, Make a person and the rest of its ⋯ menu` }),
                ]}
              />
            </>
          )}
        </div>

        <DeleteErrors errors={delErrors} onDismiss={() => setDelErrors(null)} />

        {error ? (
          <div className="empty">
            Could not load posts: {error.message}
          </div>
        ) : firstLoad ? (
          <div className="empty">Loading…</div>
        ) : showEmpty ? (
          newOnly && !q && !platform && !kind && !author && !person && !review && !tagFilter.length && !untagged ? (
            <div className="feed-empty">
              <span className="feed-empty-mark"><Icon name="check" size={30} /></span>
              <h3>Nothing new</h3>
              <p>No post has been indexed since you last marked everything seen. A sync or a rescan that finds new posts brings them here.</p>
              <button type="button" className="btn-secondary" onClick={() => setParam({ new: "" })}>Show all posts</button>
            </div>
          ) : anyFilter ? (
            <div className="empty">
              {otherFilter || !scoped ? <>No posts match{q ? <> “{q}”</> : ""}.</> : "No posts here."}{" "}
              {otherFilter
                ? <button type="button" className="btn-link" onClick={clearFilters}>Clear filters</button>
                : <Link to={allPosts} className="btn-link">All posts</Link>}
            </div>
          ) : (
            <div className="feed-empty">
              <span className="feed-empty-mark"><Icon name="feed" size={30} /></span>
              <h3>No posts yet</h3>
              <p>
                FeedVault catalogs posts that a downloader already saved to disk. To fill it:
              </p>
              <ol>
                <li>
                  Open <Link to="/settings" className="text-link">Settings</Link> and add the folder
                  your downloads go to as a media root.
                </li>
                <li>
                  Download some posts with instaloader, for example
                  <code className="cmd">instaloader -- -SHORTCODE</code>
                  <span className="dim"> (its metadata is read compressed, <code>.json.xz</code>, or plain, <code>.json</code>).</span>
                </li>
                <li>Rescan, and they show up here.</li>
              </ol>
              <button type="button" className="btn-primary" onClick={start} disabled={running}>
                <Icon name="refresh" size={14} className={running ? "spin" : ""} />
                {running ? "Scanning…" : "Rescan now"}
              </button>
            </div>
          )
        ) : (
          <>
            {searchHits && (
              <nav className="search-hits" aria-label="People and accounts matching the search">
                {searchHits.people.length > 0 && <span className="search-hits-label">People</span>}
                {searchHits.people.map(p => (
                  <Link key={`p${p.id}`} to={personPath(p.id)} className="search-hit">{p.name}</Link>
                ))}
                {searchHits.accounts.length > 0 && <span className="search-hits-label">Accounts</span>}
                {searchHits.accounts.map(a => (
                  <button key={`a${a.platform}:${a.id}`} type="button" className="search-hit"
                    title={`Only ${a.handle ? `@${a.handle}` : a.id}'s posts`}
                    onClick={() => setParam({ platform: a.platform, author: a.id, person: "", q: "" })}>
                    {a.handle ? `@${a.handle}` : a.name || a.id} <span className="dim">· {platformLabel(a.platform)}</span>
                  </button>
                ))}
              </nav>
            )}
            <Masonry
              className={current ? "" : "is-stale"}
              aria-busy={!current}
              onClick={noteOpened}
              items={posts}
              getKey={postKey}
              estimate={estimatePostHeight}
              renderItem={(p, i) => (
                <PostCard
                  post={p}
                  index={i}
                  hideAuthor={!!author}
                  selectMode={sel.active}
                  selected={sel.isSelected(p.id)}
                  onToggle={sel.toggle}
                />
              )}
            />
            {hasMore && (
              <div className="feed-more" ref={sentinel}>
                <button type="button" className="btn-secondary" onClick={loadMore} disabled={loadingMore}>
                  {loadingMore ? "Loading…" : `Load more (${(result.total - posts.length).toLocaleString()} left)`}
                </button>
              </div>
            )}
            {sel.active && (
              <SelectionBar selection={sel} loaded={posts.length}>
                <button type="button" className="btn-secondary" onClick={() => setTagging(true)} disabled={!selectedCount}>
                  <Icon name="tag" size={14} />Tag…
                </button>
                <button type="button" className="btn-secondary" onClick={() => setCollecting(true)} disabled={!selectedCount}>
                  <Icon name="bookmark" size={14} />Collection…
                </button>
                <button type="button" className="btn-keep" onClick={runKeep} disabled={!selectedCount || keeping}>
                  <Icon name="check" size={14} />{keeping ? "Keeping…" : "Keep"}
                </button>
                <button type="button" className="btn-danger" onClick={() => setConfirmDel(true)} disabled={!selectedCount}>
                  <Icon name="trash" size={14} />Trash…
                </button>
              </SelectionBar>
            )}
            {current && !hasMore && posts.length > PAGE && (
              <div className="feed-end">end of feed · {posts.length.toLocaleString()} posts</div>
            )}
          </>
        )}

        {tagging && (
          <BulkTagDialog posts={selectedPosts} tags={allTags} onApplied={onTagged} onCancel={() => setTagging(false)} />
        )}

        {collecting && (
          <CollectionDialog posts={selectedPosts.map(p => p.id)} onClose={() => setCollecting(false)} />
        )}

        <ConfirmDialog
          open={confirmDel}
          danger
          title={`Trash ${selectedCount} post${selectedCount === 1 ? "" : "s"}?`}
          confirmLabel={`Trash ${selectedCount} post${selectedCount === 1 ? "" : "s"}`}
          onConfirm={runDelete}
          onCancel={() => setConfirmDel(false)}
        >
          <p>
            Move {selectedCount === 1 ? "this post" : `these ${selectedCount} posts`} and
            all {selectedCount === 1 ? "its" : "their"} files
            {selectedMedia > 0 && ` (${selectedMedia} media, ${fmtBytes(selectedBytes)})`} to the trash?
            Undo, or the Trash page, brings {selectedCount === 1 ? "it" : "them"} back; the space is freed once the trash is emptied.
          </p>
        </ConfirmDialog>
      </div>
    </>
  );
}
