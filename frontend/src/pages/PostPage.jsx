import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useLocation, useNavigate, useParams } from "react-router-dom";
import { getPost, deleteItems, getTags, applyTags, linkAccounts, setDecision } from "../lib/api";
import { personPath } from "../lib/people";
import { setTagColors } from "../lib/tagColors";
import { useApi } from "../lib/useApi";
import { useScan } from "../lib/scan";
import { useToast } from "../lib/toast";
import { useJobs } from "../lib/jobs";
import { useUndoDelete } from "../lib/useUndoDelete";
import { albumLabel, excerpt, fmt, fmtBytes, fmtDuration, fmtFullDate, fmtIso, fmtShortDate, platformLabel, plural, safeUrl, authorFeedPath } from "../lib/fmt";
import MediaCarousel from "../components/MediaCarousel";
import RichText from "../components/RichText";
import Icon from "../components/Icon";
import ConfirmDialog from "../components/ConfirmDialog";
import DeleteErrors from "../components/DeleteErrors";
import TagChips from "../components/TagChips";
import TagInput from "../components/TagInput";
import CollectionDialog from "../components/CollectionDialog";
import PersonLinkDialog from "../components/PersonLinkDialog";
import PageHeader from "../components/PageHeader";
import PageFrame from "../components/PageFrame";
import { browseAt, browseMoved } from "../lib/browse";
import { restoreFocus, trapTab } from "../lib/layout";

// A delete's size, as the post's `disk` gives it beforehand and the delete
// reports after: every file, metadata included, so both say the same.
const sizeText = r => `${plural(r.files ?? 0, "file")} including metadata, ${fmtBytes(r.bytes ?? 0)}`;

// Review's keys, where they mean something here (#293): one map for both.
const SHORTCUTS = [
  ["K", "Keep"],
  ["D", "Trash the post (asks first)"],
  ["T", "Tag this post"],
  ["C", "Add this post to a collection"],
  ["J / Shift+←", "Previous post of the list"],
  ["L / Shift+→", "Next post of the list"],
  ["← / →", "Previous / next item (a post of one item: post)"],
  ["Esc", "Back to the list"],
  ["?", "This help"],
];

/* The post's tags: remove with ×, add with autocomplete. */
function PostTags({ post, onChanged, inputRef }) {
  const toast = useToast();
  const tagsApi = useApi(getTags, 0);
  useEffect(() => { if (tagsApi.data) setTagColors(tagsApi.data); }, [tagsApi.data]);
  const [busy, setBusy] = useState(false);

  async function change(body) {
    setBusy(true);
    try {
      const r = await applyTags([post.id], body);
      if (!r?.ok) { toast(r?.error || "Could not change the tags.", "err"); return; }
      onChanged();
      tagsApi.reload();
    } catch (e) {
      toast(e.message, "err");
    } finally {
      setBusy(false);
    }
  }

  const tags = post.tags || [];
  return (
    <div className="card post-tags">
      <div className="card-title"><Icon name="tag" size={13} />Tags</div>
      {tags.length > 0 && <TagChips tags={tags} onRemove={name => change({ remove: [name] })} busy={busy} />}
      <TagInput tags={tagsApi.data || []} exclude={tags} onAdd={name => change({ add: [name] })} inputRef={inputRef} />
    </div>
  );
}

function CopyField({ label, value }) {
  const [copied, setCopied] = useState(false);
  async function copy() {
    try {
      await navigator.clipboard.writeText(value);
      setCopied(true);
      setTimeout(() => setCopied(false), 1400);
    } catch { /* clipboard blocked: the value is selectable anyway */ }
  }
  return (
    <div className="kv-row">
      <span className="kv-key">{label}</span>
      <code className="kv-val kv-copy">{value}</code>
      <button type="button" className="icon-btn" onClick={copy} title={copied ? "Copied" : "Copy path"} aria-label={`Copy ${label}`}>
        <Icon name={copied ? "check" : "copy"} size={14} />
      </button>
    </div>
  );
}

export default function PostPage() {
  const { platform, postId } = useParams();
  const { refreshKey } = useScan();
  const navigate = useNavigate();
  const location = useLocation();
  const load = useCallback(() => getPost(platform, postId), [platform, postId]);
  const { data: post, error, loading, reload } = useApi(load, refreshKey);
  const toast = useToast();
  const { started } = useJobs();
  const undoOf = useUndoDelete();

  // Pending deletion: null, { type: "post" }, or { type: "item", item, index }.
  const [confirm,   setConfirm]   = useState(null);
  const [busy,      setBusy]      = useState(false);
  const [dlgError,  setDlgError]  = useState(null);
  const [delErrors, setDelErrors] = useState(null);
  const [collecting, setCollecting] = useState(false);
  const [shownItem, setShownItem] = useState(0);     // the carousel's item, for File details' Trash item
  const [decided,   setDecided]   = useState({});    // post id -> decision set here ("keep" or null)
  const [keeping,   setKeeping]   = useState(false);
  const [help,      setHelp]      = useState(false);
  const [linkingPerson, setLinkingPerson] = useState(false);   // the author's account, to a person
  const tagRef = useRef(null);

  // Back returns to the feed exactly as it was (filters, scroll) when we came
  // from inside the app; a direct link has no history, so go to the feed.
  const back = () => (location.key !== "default" ? navigate(-1) : navigate("/"));

  // Opened from a list (the Feed, a creator's feed, a person's posts): step
  // along it. A replace, so Back still returns to the list in one step.
  const browse = browseAt(location.pathname);
  const step = useCallback(to => {
    if (!to) return;
    browseMoved(to);
    navigate(to, { replace: true, state: location.state });
  }, [navigate, location.state]);
  const prevPath = browse?.prev, nextPath = browse?.next;
  const mediaCount = post?.media?.length ?? 0;
  // A stale post from the previous route must not render under the new URL.
  const matches = post && post.platform === platform && post.post_id === postId;
  const decision = matches ? (post.id in decided ? decided[post.id] : post.decision ?? null) : null;

  function ask(c) { setDlgError(null); setConfirm(c); }

  // Keep, or (the button, when kept) back to unreviewed: Review's decision.
  async function toggleKeep(to = decision === "keep" ? null : "keep") {
    if (!matches || keeping || to === decision) return;
    setKeeping(true);
    try {
      const r = await setDecision([post.id], to);
      if (!r?.ok) { toast(r?.error || "Could not change the review status.", "err"); return; }
      started();   // a kept post is seen: the New count (jobs poll) follows now
      setDecided(d => ({ ...d, [post.id]: to }));
    } catch (e) {
      toast(e.message, "err");
    } finally {
      setKeeping(false);
    }
  }

  // Review's keys (#293): J / L step along the list (Shift+← / → too, and
  // the plain arrows when the carousel does not use them), K keeps, D
  // trashes, T tags, C adds to a collection, ? shows them all.
  useEffect(() => {
    function onKey(e) {
      if (e.altKey || e.ctrlKey || e.metaKey || e.defaultPrevented) return;
      const t = e.target;
      if (/^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName) || t.isContentEditable) return;
      if (document.querySelector("dialog[open], [role=alertdialog], [role=dialog]")) return;
      const key = e.key.length === 1 ? e.key.toLowerCase() : e.key;
      const arrows = mediaCount < 2 || e.shiftKey;
      let handled = true;
      if (key === "l" || (arrows && key === "ArrowRight")) {
        if (nextPath) step(nextPath); else handled = false;
      } else if (key === "j" || (arrows && key === "ArrowLeft")) {
        if (prevPath) step(prevPath); else handled = false;
      } else if (key === "Escape") {
        back();
      } else if (key === "?") {
        setHelp(true);
      } else if (!matches || error?.status === 404) {
        handled = false;
      } else if (key === "k") {
        toggleKeep("keep");
      } else if (key === "d") {
        ask({ type: "post" });
      } else if (key === "t") {
        tagRef.current?.focus();
      } else if (key === "c") {
        setCollecting(true);
      } else {
        handled = false;
      }
      if (handled) e.preventDefault();
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });

  // The help keeps Tab inside it and gives focus back on closing.
  const helpRef = useRef(null);
  useEffect(() => {
    if (!help) return;
    const prev = document.activeElement;
    function onKey(e) {
      if (e.key === "Escape" || e.key === "?") { e.preventDefault(); setHelp(false); return; }
      trapTab(e, helpRef.current);
    }
    document.addEventListener("keydown", onKey, true);
    return () => {
      document.removeEventListener("keydown", onKey, true);
      if (prev && prev !== document.body && document.contains(prev)) restoreFocus(prev);
    };
  }, [help]);

  async function runDelete() {
    setBusy(true);
    setDlgError(null);
    try {
      if (confirm.type === "post") {
        const r = await deleteItems({ posts: [post.id], from: "post" });
        if (!r?.ok && !r?.posts?.length) { setDlgError(r?.error || "Nothing could be deleted."); return; }
        if (r.posts?.includes(post.id)) {
          started();   // the new counts (jobs poll) follow now
          setConfirm(null);
          // Its Undo outlives this page, which goes back right away.
          toast(`Post moved to the trash (${sizeText(r)}).`, "ok", undoOf([post]));
          back();
          return;
        }
        setConfirm(null);
        setDelErrors(r.errors?.length ? r.errors : [{ path: post.id, error: "the post could not be removed" }]);
        reload();
      } else {
        const id = confirm.item.id;
        const r = await deleteItems({ media: [id], from: "post" });
        if (!r?.ok && !r?.media?.length) { setDlgError(r?.error || "Nothing could be deleted."); return; }
        setConfirm(null);
        if (r.errors?.length) setDelErrors(r.errors);
        if (!r.media?.includes(id)) { reload(); return; }
        // Removing the last item removes the post: check before reloading.
        // Either way its Undo is a restore of the post: its latest deletion.
        try {
          await getPost(platform, postId);
          // No size: the confirm said the item's, and a poster may have gone with it.
          toast("Item moved to the trash.", "ok", undoOf([post], "item"));
          reload();
        } catch (e) {
          if (e.status !== 404) throw e;
          toast("Last item deleted, so the post was removed.", "ok", undoOf([post]));
          back();
        }
      }
    } catch (e) {
      setDlgError(e.message);
    } finally {
      setBusy(false);
    }
  }

  // Not after a reload found the post gone: no handle, nothing to delete.
  const shown = matches && error?.status !== 404;
  const head = (
    <PageHeader
      className="post-page-head"
      title="Post"
      back={(<>
        <button type="button" className="btn-secondary btn-back" onClick={back} title="Back to the list (Esc)">
          <Icon name="back" size={15} />Back
        </button>
        {browse && (
          <div className="post-step" role="group" aria-label="Posts of the list">
            <button type="button" className="btn-secondary post-step-btn" onClick={() => step(prevPath)} disabled={!prevPath}
                    aria-label="Previous post" title={mediaCount < 2 ? "Previous post (J or ←)" : "Previous post (J or Shift+←)"}>
              <Icon name="chevLeft" size={15} />
            </button>
            <span className="post-step-count mono" title={`Post ${(browse.index + 1).toLocaleString()} of the list's ${browse.count.toLocaleString()}`}>
              {(browse.index + 1).toLocaleString()} / {browse.count.toLocaleString()}
            </span>
            <button type="button" className="btn-secondary post-step-btn" onClick={() => step(nextPath)} disabled={!nextPath}
                    aria-label="Next post"
                    title={browse.more ? "The next post is not loaded yet: Load more on the list first"
                      : mediaCount < 2 ? "Next post (L or →)" : "Next post (L or Shift+→)"}>
              <Icon name="chevRight" size={15} />
            </button>
          </div>
        )}
      </>)}
      actions={shown && (<>
        <button type="button" className={`btn-secondary post-keep${decision === "keep" ? " is-on" : ""}`}
                onClick={() => toggleKeep()} disabled={keeping} aria-pressed={decision === "keep"}
                title={decision === "keep" ? "Kept: press to mark it unreviewed again" : "Keep (K)"}>
          <Icon name="check" size={14} />{decision === "keep" ? "Kept" : "Keep"}
        </button>
        {/* Neutral: the red is for the confirm it opens. */}
        <button type="button" className="btn-secondary" onClick={() => ask({ type: "post" })} title="Trash post (D)">
          <Icon name="trash" size={14} />Trash post
        </button>
        <button type="button" className="btn-secondary post-help-btn" onClick={() => setHelp(true)}
                title="Keyboard shortcuts (?)" aria-label="Keyboard shortcuts">
          <Icon name="keyboard" size={14} />
        </button>
      </>)}
    />
  );

  if (error && (!matches || error.status === 404)) {
    return (
      <PageFrame className="post-page">
        {head}
        <div className="card"><div className="empty">
          {error.status === 404 ? "This post is not in the index." : `Could not load the post: ${error.message}`}
        </div></div>
      </PageFrame>
    );
  }
  if (loading || !matches) {
    return <PageFrame className="post-page">{head}<div className="card"><div className="empty">Loading…</div></div></PageFrame>;
  }

  const handle = post.author?.handle || "unknown";
  const alt = excerpt(post.text, 140) || `${platformLabel(post.platform)} post by @${handle}`;
  const media = post.media || [];
  const original = safeUrl(post.url);
  const stats = post.stats || {};
  const statCells = [
    { key: "likes",    icon: "heart",   label: "likes",    v: stats.likes },
    { key: "comments", icon: "comment", label: "comments", v: stats.comments },
    { key: "views",    icon: "eye",     label: "views",    v: stats.views },
  ];
  const hasStats = statCells.some(s => s.v != null);
  const totalBytes = media.reduce((s, m) => s + (m.size || 0), 0);
  const item = media.length > 1 ? Math.min(shownItem, media.length - 1) : null;
  // The length of the video shown (the carousel's current item), when known.
  const current = media[item ?? 0];
  const length = current?.kind === "video" ? fmtDuration(current.duration) : null;
  const src = post.source || {};

  return (
    <PageFrame className="post-page">
      {head}
      <DeleteErrors errors={delErrors} onDismiss={() => setDelErrors(null)} />
      <ConfirmDialog
        open={!!confirm}
        danger
        busy={busy}
        error={dlgError}
        title={confirm?.type === "item" ? "Trash this item?" : "Trash this post?"}
        confirmLabel={confirm?.type === "item" ? "Trash item" : "Trash post"}
        onConfirm={runDelete}
        onCancel={() => setConfirm(null)}
      >
        {confirm?.type === "item" ? (
          <p>
            Move item {confirm.index + 1} of {media.length} ({confirm.item.kind}
            {confirm.item.size != null ? `, ${fmtBytes(confirm.item.size)}` : ""}) to the trash?
            The rest of the post stays. Undo, or the Trash page, brings it back; the space is freed once the trash is emptied.
          </p>
        ) : (
          <p>
            Move this post ({post.disk ? sizeText(post.disk) : plural(media.length, "media item")}) to the trash?
            Undo, or the Trash page, brings it back; the space is freed once the trash is emptied.
          </p>
        )}
      </ConfirmDialog>
      {post.missing && (
        <div className="msg err post-missing-note">
          <Icon name="warn" size={14} /> The metadata file for this post is gone from disk. FeedVault keeps the post in the index.
        </div>
      )}

      {linkingPerson && (
        <PersonLinkDialog
          title={`Link @${handle} to…`}
          sub={`${platformLabel(post.platform)} account: its posts show on the person's page.`}
          startName={post.author?.name || handle}
          linkTo={person => linkAccounts(person.id, { add: [{ platform: post.platform, id: post.author.id }] })}
          onDone={person => { toast(`@${handle} is now ${person.name}'s.`); reload(); }}
          onClose={() => setLinkingPerson(false)}
        />
      )}

      {help && (
        <div className="review-help" role="dialog" aria-modal="true" aria-label="Keyboard shortcuts" onClick={() => setHelp(false)}>
          <div className="review-help-box" ref={helpRef} onClick={e => e.stopPropagation()}>
            <h3 className="modal-title">Keyboard shortcuts</h3>
            <dl>
              {SHORTCUTS.map(([k, d]) => (
                <div key={k}><dt><kbd className="kbd">{k}</kbd></dt><dd>{d}</dd></div>
              ))}
            </dl>
            <p className="dim">The same keys as Review.</p>
            <button type="button" className="btn-secondary" onClick={() => setHelp(false)} autoFocus>Close</button>
          </div>
        </div>
      )}

      <div className={`post-layout${media.length ? "" : " is-text-only"}`}>
        {media.length > 0 && (
          <div className="post-media">
            <MediaCarousel
              key={post.id}
              media={media}
              alt={alt}
              onIndex={setShownItem}
            />
          </div>
        )}

        <div className="post-side">
          <div className="card post-head-card">
            <div className="post-byline">
              <span className="avatar-letter" aria-hidden="true">{handle.charAt(0).toUpperCase()}</span>
              <div className="post-byline-id">
                <Link to={authorFeedPath(post.platform, post.author)} className="post-byline-handle">@{handle}</Link>
                {post.author?.name && post.author.name !== handle && <span className="post-byline-name">{post.author.name}</span>}
                {/* The person the account is linked to, else a way to link it (an existing person or a new one). */}
                {post.person
                  ? <Link to={personPath(post.person.id)} className="post-byline-person" title={`${post.person.name}'s page`}>
                      <Icon name="users" size={13} />{post.person.name}
                    </Link>
                  : post.author?.id != null &&
                    <button type="button" className="post-byline-person" onClick={() => setLinkingPerson(true)}>
                      <Icon name="plus" size={13} />Link to a person
                    </button>}
              </div>
              <span className="chip post-platform">{platformLabel(post.platform)}</span>
              <span className="chip">{post.kind}</span>
              <span className={`chip post-status${decision === "keep" ? " is-kept" : ""}`} title="Review status">
                {decision === "keep" && <span className="kept-dot" aria-hidden="true" />}
                {decision === "keep" ? "Kept" : "Unreviewed"}
              </span>
            </div>

            {post.text
              ? <RichText text={post.text} className={media.length ? "" : "is-large"} />
              : <p className="dim">
                  {src.tool?.includes("(filenames)")
                    ? "No caption: this post was downloaded without metadata, so only its media and file names are known."
                    : "No text."}
                </p>}

            <dl className="post-dates">
              <div>
                <dt>Posted</dt>
                <dd><time dateTime={fmtIso(post.posted_at)} title={fmtFullDate(post.posted_at)}>{fmtShortDate(post.posted_at)}</time></dd>
              </div>
              <div>
                <dt>Saved</dt>
                <dd><time dateTime={fmtIso(post.saved_at)} title={fmtFullDate(post.saved_at)}>{fmtShortDate(post.saved_at)}</time></dd>
              </div>
              {length && (
                <div className="post-length">
                  <dt>Length</dt>
                  <dd><time dateTime={`PT${Math.round(current.duration)}S`}>{length}</time></dd>
                </div>
              )}
              {post.album && (
                <div>
                  <dt>{albumLabel(post.platform)}</dt>
                  <dd><Link to={`/?q=${encodeURIComponent(post.album)}`}>{post.album}</Link></dd>
                </div>
              )}
              {post.location && (
                <div>
                  <dt>Location</dt>
                  <dd className="post-location"><Icon name="pin" size={13} />{post.location}</dd>
                </div>
              )}
            </dl>

            {original && (
              <a className="btn-secondary btn-original" href={original} target="_blank" rel="noreferrer">
                <Icon name="external" size={14} />Open original on {platformLabel(post.platform)}
              </a>
            )}
          </div>

          {hasStats && (
            <div className="vp-stats">
              {statCells.filter(s => s.v != null).map((s, i) => (
                <div key={s.key} className="vp-stat" style={{ animationDelay: `${i * 80}ms` }} title={s.v != null ? s.v.toLocaleString() : "not captured"}>
                  <span className="vp-stat-num">{fmt(s.v)}</span>
                  <span className="vp-stat-label"><Icon name={s.icon} size={11} />{s.label}</span>
                </div>
              ))}
            </div>
          )}

          <PostTags post={post} onChanged={reload} inputRef={tagRef} />

          <div className="card post-collections">
            <div className="card-title"><Icon name="bookmark" size={13} />Collections</div>
            {post.collections?.length > 0 ? (
              <ul className="tag-chips">
                {post.collections.map(c => (
                  <li key={c.id} className="tag-chip is-collection"><Link to={`/collections/${c.id}`} title={c.name}><span className="tag-chip-name">{c.name}</span></Link></li>
                ))}
              </ul>
            ) : null}
            <button type="button" className="btn-secondary" onClick={() => setCollecting(true)}>
              <Icon name="plus" size={14} />Add to collection…
            </button>
            {collecting && (
              <CollectionDialog
                posts={[post.id]}
                member={(post.collections || []).map(c => c.id)}
                onChanged={reload}
                onClose={() => setCollecting(false)}
              />
            )}
          </div>

          {/* The files behind the post: rarely needed, so folded. */}
          <details className="card post-source">
            <summary className="card-title">File details</summary>
            <div className="kv-row">
              <span className="kv-key">tool</span>
              <span className="kv-val">{src.tool || "—"}{src.version ? <span className="dim"> {src.version}</span> : null}</span>
            </div>
            <div className="kv-row">
              <span className="kv-key">id</span>
              <code className="kv-val">{post.id}</code>
            </div>
            <div className="kv-row">
              <span className="kv-key">media</span>
              <span className="kv-val">
                {media.length} file{media.length === 1 ? "" : "s"}
                {totalBytes > 0 && <span className="dim"> · {fmtBytes(totalBytes)}</span>}
                {media.some(m => m.missing) && <span className="warn-text"> · {media.filter(m => m.missing).length} missing</span>}
              </span>
            </div>
            {src.meta_path && <CopyField label="meta" value={src.meta_path} />}
            {/* Here, not by the carousel: away from the dots a wide tap could hit. */}
            {item != null && (
              <button type="button" className="btn-secondary post-trash-item" onClick={() => ask({ type: "item", item: media[item], index: item })}>
                <Icon name="trash" size={14} />Trash item {item + 1} of {media.length}…
              </button>
            )}
          </details>
        </div>
      </div>
    </PageFrame>
  );
}
