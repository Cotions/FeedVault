import { useCallback, useEffect, useState } from "react";
import { Link, useLocation, useNavigate, useParams } from "react-router-dom";
import { getPost, deleteItems, getTags, applyTags } from "../lib/api";
import { setTagColors } from "../lib/tagColors";
import { useApi } from "../lib/useApi";
import { useScan } from "../lib/scan";
import { useToast } from "../lib/toast";
import { useJobs } from "../lib/jobs";
import { useUndoDelete } from "../lib/useUndoDelete";
import { albumLabel, excerpt, fmt, fmtBytes, fmtFullDate, fmtIso, fmtShortDate, platformLabel, plural, safeUrl, authorFeedPath } from "../lib/fmt";
import MediaCarousel from "../components/MediaCarousel";
import RichText from "../components/RichText";
import Icon from "../components/Icon";
import ConfirmDialog from "../components/ConfirmDialog";
import DeleteErrors from "../components/DeleteErrors";
import TagChips from "../components/TagChips";
import TagInput from "../components/TagInput";
import CollectionDialog from "../components/CollectionDialog";
import PageHeader from "../components/PageHeader";
import { browseAt, browseMoved } from "../lib/browse";

// A delete's size, as the post's `disk` gives it beforehand and the delete
// reports after: every file, metadata included, so both say the same.
const sizeText = r => `${plural(r.files ?? 0, "file")} including metadata, ${fmtBytes(r.bytes ?? 0)}`;

/* The post's tags: remove with ×, add with autocomplete. */
function PostTags({ post, onChanged }) {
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
      <TagInput tags={tagsApi.data || []} exclude={tags} onAdd={name => change({ add: [name] })} />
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
  useEffect(() => {
    function onKey(e) {
      if (e.altKey || e.ctrlKey || e.metaKey || e.defaultPrevented) return;
      const t = e.target;
      if (/^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName) || t.isContentEditable) return;
      if (document.querySelector("dialog[open], [role=alertdialog], [role=dialog]")) return;
      const key = e.key;
      // J / K always; the arrows only when the carousel does not use them.
      const arrows = mediaCount < 2;
      if (key === "j" || key === "J" || (arrows && key === "ArrowRight")) {
        if (nextPath) { e.preventDefault(); step(nextPath); }
      } else if (key === "k" || key === "K" || (arrows && key === "ArrowLeft")) {
        if (prevPath) { e.preventDefault(); step(prevPath); }
      } else if (key === "Escape") {
        e.preventDefault();
        back();
      }
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });

  // A stale post from the previous route must not render under the new URL.
  const matches = post && post.platform === platform && post.post_id === postId;

  function ask(c) { setDlgError(null); setConfirm(c); }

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
                    aria-label="Previous post" title={mediaCount < 2 ? "Previous post (K or ←)" : "Previous post (K)"}>
              <Icon name="chevLeft" size={15} />
            </button>
            <span className="post-step-count mono">{browse.index + 1} / {browse.count}</span>
            <button type="button" className="btn-secondary post-step-btn" onClick={() => step(nextPath)} disabled={!nextPath}
                    aria-label="Next post" title={mediaCount < 2 ? "Next post (J or →)" : "Next post (J)"}>
              <Icon name="chevRight" size={15} />
            </button>
          </div>
        )}
      </>)}
      actions={shown && (
        // Neutral: the red is for the confirm it opens.
        <button type="button" className="btn-secondary" onClick={() => ask({ type: "post" })}>
          <Icon name="trash" size={14} />Trash post
        </button>
      )}
    />
  );

  if (error && (!matches || error.status === 404)) {
    return (
      <div className="post-page">
        {head}
        <div className="card"><div className="empty">
          {error.status === 404 ? "This post is not in the index." : `Could not load the post: ${error.message}`}
        </div></div>
      </div>
    );
  }
  if (loading || !matches) {
    return <div className="post-page">{head}<div className="card"><div className="empty">Loading…</div></div></div>;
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
  const src = post.source || {};

  return (
    <div className="post-page">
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
              </div>
              <span className="chip">{platformLabel(post.platform)}</span>
              <span className="chip">{post.kind}</span>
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

          <PostTags post={post} onChanged={reload} />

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
    </div>
  );
}
