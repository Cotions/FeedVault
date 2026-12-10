import { useCallback, useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { getStorage, getStats, getConfig, getPeople, deleteItems } from "../lib/api";
import { useApi } from "../lib/useApi";
import { useScan } from "../lib/scan";
import { useToast } from "../lib/toast";
import { useUndoDelete } from "../lib/useUndoDelete";
import { fmtBytes, fmtInt, platformLabel, plural, authorFeedPath } from "../lib/fmt";
import Bars from "../components/Bars";
import StatsHero from "../components/StatsHero";
import Icon from "../components/Icon";
import ConfirmDialog from "../components/ConfirmDialog";
import DeleteErrors from "../components/DeleteErrors";
import PersonScopeHead from "../components/PersonScopeHead";
import PageFrame from "../components/PageFrame";
import { accountText, matches, personPath } from "../lib/people";
import { useWindow } from "../lib/windowing";
import { GapRow } from "../components/WinGap";

// Sortable creator columns. Share is the size as a fraction of the whole, so
// it sorts like size.
const COLUMNS = [
  { key: "posts", label: "Posts" },
  { key: "media", label: "Media" },
  { key: "bytes", label: "Size" },
  { key: "share", label: "Share", by: "bytes" },
];

// A creator's second line: their name, when it is not the handle, and the platform.
const creatorSub = a => `${a.name && a.name !== a.handle ? `${a.name} · ` : ""}${platformLabel(a.platform)}`;

function pct(part, whole) {
  if (!whole) return "0%";
  const p = (part / whole) * 100;
  return `${p >= 10 || p === 0 ? p.toFixed(0) : p.toFixed(1)}%`;
}

// With thousands of creators only the rows near the viewport are rendered
// (lib/windowing.js), so the browser's find bar does not see the others:
// the search box above the table does.
function CreatorTable({ rows, total, query }) {
  const [sort, setSort] = useState({ key: "bytes", dir: "desc" });
  const sorted = useMemo(() => {
    const field = COLUMNS.find(c => c.key === sort.key)?.by || sort.key;
    const sign = sort.dir === "asc" ? 1 : -1;
    const shown = query.trim()
      ? rows.filter(a => matches(`${accountText(a)} ${a.person?.name || ""}`.toLowerCase(), query)) : rows;
    return [...shown].sort((a, b) => sign * (a[field] - b[field]) || (a.handle || "").localeCompare(b.handle || ""));
  }, [rows, sort, query]);
  const max = useMemo(() => rows.reduce((m, r) => Math.max(m, r.bytes), 1), [rows]);
  const { listRef, focusProps, render, settled } = useWindow(sorted.length, { estimate: 58 });

  function toggle(key) {
    setSort(s => (s.key === key ? { key, dir: s.dir === "desc" ? "asc" : "desc" } : { key, dir: "desc" }));
  }

  return (
    <div className="table-wrap">
      <table className="data-table storage-table card-table" role="table">
        <thead role="rowgroup">
          <tr role="row">
            <th scope="col" role="columnheader">Creator</th>
            {COLUMNS.map(c => (
              <th
                key={c.key}
                scope="col"
                role="columnheader"
                className={c.key === "share" ? "" : "num"}
                aria-sort={sort.key === c.key ? (sort.dir === "asc" ? "ascending" : "descending") : "none"}
              >
                <button
                  type="button"
                  className={`th-sort${sort.key === c.key ? " is-on" : ""}`}
                  onClick={() => toggle(c.key)}
                  title={`Sort by ${c.label.toLowerCase()}`}
                >
                  {c.label}
                  <span className="th-sort-arrow" aria-hidden="true">
                    {sort.key === c.key ? (sort.dir === "asc" ? "↑" : "↓") : ""}
                  </span>
                </button>
              </th>
            ))}
            <th scope="col" role="columnheader" className="storage-split-head">
              <span className="split-legend" title="Of each creator's size: what you kept, and what is not reviewed yet">
                <span className="split-key"><span className="split-swatch split-kept" aria-hidden="true" />Kept</span>
                <span className="split-key"><span className="split-swatch split-unrev" aria-hidden="true" />Unreviewed</span>
              </span>
            </th>
            <th scope="col" role="columnheader" aria-label="Actions" />
          </tr>
        </thead>
        <tbody role="rowgroup" ref={listRef} className={settled ? "is-settled" : undefined} {...focusProps}>
          {sorted.length === 0 && (
            <tr role="row"><td role="cell" colSpan={COLUMNS.length + 3}><div className="empty">No creator matches.</div></td></tr>
          )}
          {render(i => {
            const a = sorted[i];
            return (
            <tr key={`${a.platform}:${a.id}`} role="row" data-index={i}
                style={settled ? undefined : { animationDelay: `${Math.min(i, 30) * 20}ms` }}>
              <td role="cell" className="cell-main" data-label="Creator">
                <Link to={authorFeedPath(a.platform, a)} className="storage-creator" title={`Show posts by @${a.handle}`}>
                  <span className="storage-creator-name">@{a.handle || a.id}</span>
                  <span className="storage-creator-sub" title={creatorSub(a)}>{creatorSub(a)}</span>
                </Link>
                {a.person && (
                  <Link to={personPath(a.person.id)} className="chip person-chip" title={`Person: ${a.person.name}`}>
                    <Icon name="users" size={11} /><span className="chip-text">{a.person.name}</span>
                  </Link>
                )}
              </td>
              <td role="cell" className="num" data-label="Posts">{fmtInt(a.posts)}</td>
              <td role="cell" className="num" data-label="Media">{fmtInt(a.media)}</td>
              <td role="cell" className="num storage-size" data-label="Size">{fmtBytes(a.bytes)}</td>
              <td role="cell" className="storage-share" data-label="Share">
                <span className="channel-bar-track" aria-hidden="true">
                  <span className="channel-bar-fill" style={{ width: `${(a.bytes / max) * 100}%`, "--d": settled ? "0ms" : `${Math.min(i, 30) * 20}ms` }} />
                </span>
                <span className="mono storage-pct">{pct(a.bytes, total)}</span>
              </td>
              <td role="cell" className="storage-split" data-label="Kept · unreviewed">
                <span
                  className="split-track"
                  role="img"
                  aria-label={`Kept ${fmtBytes(a.kept_bytes)}, unreviewed ${fmtBytes(a.unreviewed_bytes)}`}
                  title={`Kept ${fmtBytes(a.kept_bytes)} · unreviewed ${fmtBytes(a.unreviewed_bytes)}`}
                >
                  <span className="split-kept" style={{ width: `${a.bytes ? (a.kept_bytes / a.bytes) * 100 : 0}%` }} />
                  <span className="split-unrev" style={{ width: `${a.bytes ? (a.unreviewed_bytes / a.bytes) * 100 : 0}%` }} />
                </span>
              </td>
              <td role="cell" className="cell-actions" data-label="Open">
                {a.unreviewed_bytes > 0 && (
                  <Link
                    to={`/review?${new URLSearchParams({ platform: a.platform, author: a.id })}`}
                    className="text-link storage-review"
                    title={`Review @${a.handle}'s unreviewed posts`}
                    aria-label={`Review @${a.handle}`}
                  >
                    Review
                  </Link>
                )}
              </td>
            </tr>
            );
          }, (height, key) => <GapRow key={key} height={height} cols={COLUMNS.length + 3} />)}
        </tbody>
      </table>
    </div>
  );
}

function BigFile({ item, index, onTrash }) {
  const [broken, setBroken] = useState(false);
  const d = `${Math.min(index, 40) * 18}ms`;
  return (
    <div className="big-file" style={{ animationDelay: d }}>
      <Link to={`/p/${encodeURIComponent(item.platform)}/${encodeURIComponent(item.post_id)}`} className="big-file-link" title="Open the post">
        {item.thumb_url && !broken ? (
          <img src={item.thumb_url} alt="" loading="lazy" onError={() => setBroken(true)} />
        ) : (
          <span className="big-file-ph"><Icon name={item.kind === "video" ? "play" : "image"} size={26} /></span>
        )}
        {item.kind === "video" && <span className="big-file-kind"><Icon name="play" size={11} className="icon-fill" /></span>}
        <span className="big-file-size mono">{fmtBytes(item.bytes)}</span>
      </Link>
      <div className="big-file-foot">
        <span className="big-file-author" title={item.author?.handle ? `@${item.author.handle}` : ""}>
          @{item.author?.handle || item.author?.id || "?"}
        </span>
        <button
          type="button"
          className="icon-btn icon-btn-danger big-file-trash"
          onClick={() => onTrash(item)}
          title="Move this file to the trash"
          aria-label={`Move this ${fmtBytes(item.bytes)} ${item.kind} to the trash`}
        >
          <Icon name="trash" size={14} />
        </button>
      </div>
    </div>
  );
}

// The Largest files grid shows this many, and "Show more" this many more.
const BIG_STEP = 24;

/* The overview of the vault (/storage; /stats lands here too): the totals,
   posts per platform and kind, what each creator takes on disk, and the
   largest files. */
export default function Storage() {
  const { refreshKey, running, start } = useScan();
  const toast = useToast();
  const undoOf = useUndoDelete();
  const [params, setParams] = useSearchParams();
  const person = params.get("person") || "";
  const load = useCallback(() => getStorage(person || undefined), [person]);
  const { data: s, error, reload } = useApi(load, refreshKey);
  const loadStats = useCallback(() => getStats(person || undefined), [person]);
  const stats = useApi(loadStats, refreshKey);
  const config = useApi(getConfig, refreshKey);
  const people = useApi(getPeople, refreshKey);

  const [pending,   setPending]   = useState(null);    // the largest-file item awaiting confirmation
  const [busy,      setBusy]      = useState(false);
  const [dlgError,  setDlgError]  = useState(null);
  const [delErrors, setDelErrors] = useState(null);
  // Hidden at once on success; the reload that follows brings the new totals.
  const [gone, setGone] = useState(() => new Set());
  const [query, setQuery] = useState("");              // the creator table's search
  const [bigShown, setBigShown] = useState(BIG_STEP);  // how many largest files show

  async function runTrash() {
    const item = pending;
    setBusy(true);
    setDlgError(null);
    try {
      const r = await deleteItems({ media: [item.media_id], from: "storage" });
      const done = (r?.media || []).includes(item.media_id);
      if (!r?.ok && !done && !r?.errors?.length) { setDlgError(r?.error || "Nothing could be moved."); return; }
      setPending(null);
      setDelErrors(r.errors?.length ? r.errors : null);
      if (done) {
        setGone(prev => new Set(prev).add(item.media_id));
        const whole = (r.posts || []).includes(item.post);
        const post = whole ? " The post had no other files and went with it." : "";
        // Undo restores the post's latest deletion: this file (and the post, if it went too).
        const of = { id: item.post, platform: item.platform, post_id: item.post_id, author: item.author };
        toast(`Moved to the trash (${plural(r.files ?? 0, "file")}, ${fmtBytes(r.bytes ?? 0)}).${post}`, "ok",
          undoOf([of], whole ? "post" : "item"));
      }
      reload();
      stats.reload();
    } catch (e) {
      setDlgError(e.message);
    } finally {
      setBusy(false);
    }
  }

  const head = <PersonScopeHead title="Overview" person={person} people={people.data} setParams={setParams} />;

  // Both answers before the page draws, so the bars do not push the table
  // down when /api/stats comes second. Without /api/stats (an error) its
  // numbers read "–" and its bars are left out.
  if (!s || (!stats.data && !stats.error)) {
    return (
      <PageFrame className="stats-page">
        {head}
        <div className="card">
          {error ? (
            <div className="empty">
              Could not load the overview: {error.message}{" "}
              <button type="button" className="btn-link" onClick={reload}>Retry</button>
            </div>
          ) : <div className="empty">Loading…</div>}
        </div>
      </PageFrame>
    );
  }

  const trashNote = s.trash.bytes > 0 && (
    <p className="storage-note">
      <Icon name="trash" size={13} />
      <span>
        {fmtBytes(s.trash.bytes)} in the <Link to="/trash" className="text-link">trash</Link> is not
        freed until it is deleted for good there, or the trash is emptied in{" "}
        <Link to="/settings" className="text-link">Settings</Link>.
      </span>
    </p>
  );
  const noRoots = config.data && !(config.data.media_roots || []).length;
  if (s.totals.posts === 0) {
    return (
      <PageFrame className="stats-page">
        {head}
        <div className="card">
          <div className="empty">
            {person ? (
              <>This person has no posts in the index.{" "}
                <Link to={personPath(person)} className="text-link">Open the person</Link>
              </>
            ) : noRoots ? (
              <>No media folder yet. Add one in <Link to="/settings" className="text-link">Settings</Link>, and
                its disk use shows up here.</>
            ) : (
              <>Nothing indexed yet.{" "}
                <button type="button" className="btn-link" onClick={start} disabled={running}>
                  {running ? "Scanning…" : "Rescan now"}
                </button>
              </>
            )}
          </div>
        </div>
        {trashNote}
      </PageFrame>
    );
  }

  const largest = s.largest.filter(m => !gone.has(m.media_id));
  const st = stats.data;
  // Links into the Feed and Review keep the person.
  const scoped = (path, more = {}) => {
    const q = new URLSearchParams({ ...(person ? { person } : {}), ...more }).toString();
    return q ? `${path}?${q}` : path;
  };
  const n = v => (st ? fmtInt(v) : "–");
  const hero = [
    { num: fmtInt(s.totals.posts),   label: "posts" },
    { num: fmtInt(s.totals.media),   label: "media files" },
    { num: n(st?.authors),           label: "creators", to: "/creators" },
    { num: fmtBytes(s.totals.bytes), label: "on disk" },
    { num: n(st?.kept),              label: "kept", to: scoped("/", { review: "kept" }) },
    { num: n(st?.unreviewed),        label: "to review", to: scoped("/review") },
    { num: n(st?.unmatched),         label: "unmatched files", warn: st?.unmatched > 0, to: "/unmatched", title: "Files with no post in the index" },
    { num: fmtBytes(s.trash.bytes),  label: `in the trash · ${plural(s.trash.files, "file")}`, warn: s.trash.bytes > 0, to: "/trash", title: "See what is in the trash" },
  ];
  const sortDesc = obj => Object.entries(obj || {}).sort((a, b) => b[1] - a[1]);
  const missingNote = st?.missing > 0 && (
    <p className="storage-note">
      <Icon name="warn" size={13} />
      <span>
        {plural(st.missing, "media file")} in the index {st.missing === 1 ? "is" : "are"} no longer on disk.{" "}
        <button type="button" className="btn-link" onClick={start} disabled={running}>
          {running ? "Scanning…" : "Rescan"}
        </button>{" "}
        to drop {st.missing === 1 ? "it" : "them"}.
      </span>
    </p>
  );

  return (
    <PageFrame className="stats-page storage-page">
      {head}
      {error && <div className="msg err" role="alert">Could not refresh: {error.message}</div>}
      <StatsHero cells={hero} />
      {missingNote}
      {trashNote}

      {st && (
        <div className="stats-split">
          <Bars
            title="Posts per platform"
            entries={sortDesc(st.by_platform)}
            label={platformLabel}
            linkFor={p => scoped("/", { platform: p })}
            delay={400}
          />
          <Bars
            title="Posts per kind"
            entries={sortDesc(st.by_kind)}
            label={k => k}
            linkFor={k => scoped("/", { kind: k })}
            delay={500}
          />
        </div>
      )}

      <div className="card">
        <div className="storage-creators-head">
          <div className="card-title">Per creator · {fmtInt(s.by_author.length)}</div>
          {s.by_author.length > 8 && (
            <input
              type="text"
              className="page-filter"
              placeholder="Search people and accounts…"
              aria-label="Search creators"
              value={query}
              onChange={e => setQuery(e.target.value)}
            />
          )}
        </div>
        {s.by_author.length === 0
          ? <div className="empty">No creator has posts yet.</div>
          : <CreatorTable rows={s.by_author} total={s.totals.bytes} query={query} />}
      </div>

      <div className="card">
        <div className="card-title">Largest files</div>
        <DeleteErrors errors={delErrors} onDismiss={() => setDelErrors(null)} />
        {largest.length === 0 ? (
          <div className="empty">No media files.</div>
        ) : (
          <div className="big-files">
            {largest.slice(0, bigShown).map((m, i) => (
              <BigFile key={m.media_id} item={m} index={i % BIG_STEP} onTrash={item => { setDlgError(null); setPending(item); }} />
            ))}
          </div>
        )}
        {largest.length > bigShown && (
          <div className="feed-more">
            <button type="button" className="btn-secondary" onClick={() => setBigShown(c => c + BIG_STEP)}>
              Show more ({fmtInt(largest.length - bigShown)} left)
            </button>
          </div>
        )}
      </div>

      <ConfirmDialog
        open={!!pending}
        danger
        busy={busy}
        error={dlgError}
        title="Move this file to the trash?"
        confirmLabel={`Trash ${pending ? fmtBytes(pending.bytes) : ""}`}
        onConfirm={runTrash}
        onCancel={() => setPending(null)}
      >
        {pending && (
          <p>
            Move this {pending.kind} by @{pending.author?.handle || pending.author?.id} ({fmtBytes(pending.bytes)}) to
            the trash? If it is the post's only file, the whole post goes with it. Undo, or the Trash page, brings it back; the space is freed once the trash is emptied.
          </p>
        )}
      </ConfirmDialog>
    </PageFrame>
  );
}
