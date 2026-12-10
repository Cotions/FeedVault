import { useState } from "react";
import { Link } from "react-router-dom";
import Icon from "./Icon";
import PlatformIcon from "./PlatformIcon";
import TagChips from "./TagChips";
import { excerpt, fmtDuration, fmtShortDate, fmtFullDate, platformLabel, postPath, authorFeedPath } from "../lib/fmt";
import Video from "./Video";

/* One tile in the masonry feed. The cover keeps its natural aspect ratio (the
   grid is a masonry, so tall and wide media sit side by side), reserved from
   the cover's width and height before the image loads, so the grid does not
   move as thumbnails arrive (4:5 until the media's size is known). Text-only
   posts put the text itself where the cover would be. ``hideAuthor``: on
   a creator's feed, where every card would repeat the same @handle (the
   page's title has it), the line shows the date alone (#238). Whether a
   post is kept is Review's business, and the Feed's Review filter: the
   card shows no unlabeled dot for it. */
export default function PostCard({ post, index = 0, selectMode = false, selected = false, onToggle, hideAuthor = false }) {
  const [broken, setBroken] = useState(false);
  const cover  = post.cover;
  const text   = post.text || "";
  const handle = post.author?.handle || post.author?.name || "unknown";
  const alt    = excerpt(text, 140) || `${platformLabel(post.platform)} post by @${handle}`;
  const to     = postPath(post);
  // A video with no poster: cover.url is the video file itself.
  const videoOnly = cover?.kind === "video" && cover.poster === false;
  const isVideo   = cover?.kind === "video" || post.kind === "video";
  // The first video's length, once the hashing worker has read it.
  const length    = cover?.kind === "video" ? fmtDuration(cover.duration) : null;
  // Known size: that box. Unknown: 4:5 until the image says otherwise.
  const ratio = cover?.width > 0 && cover?.height > 0 ? `${cover.width} / ${cover.height}` : "auto 4 / 5";

  // In select mode every click inside the card toggles it instead of
  // following a link. Capture phase, so the Links never see the click.
  function onClickCapture(e) {
    if (!selectMode) return;
    e.preventDefault();
    e.stopPropagation();
    onToggle?.(index, e.shiftKey);
  }

  // Space toggles a focused card too, as it does its checkbox (a button):
  // on its links it would scroll the page instead (#136, #139). Enter
  // already does, through the click.
  function onKeyDown(e) {
    if (!selectMode || e.key !== " " || e.target.tagName !== "A" || e.altKey || e.ctrlKey || e.metaKey) return;
    e.preventDefault();
    if (!e.repeat) onToggle?.(index, e.shiftKey);
  }

  return (
    <article
      data-post-id={post.id}
      className={`post-card${post.missing ? " is-missing" : ""}${cover ? "" : " is-text"}${selectMode ? " is-selecting" : ""}${selected ? " is-selected" : ""}`}
      style={{ animationDelay: `${Math.min(index % 60, 24) * 30}ms` }}
      onClickCapture={onClickCapture}
      onKeyDown={onKeyDown}
    >
      {selectMode && (
        <button
          type="button"
          className="select-check"
          role="checkbox"
          aria-checked={selected}
          aria-label={`Select post: ${alt}`}
        >
          {selected && <Icon name="check" size={14} />}
        </button>
      )}
      {cover ? (
        <Link to={to} className="post-cover" aria-label={`Open post: ${alt}`}>
          {broken ? (
            <div className="post-cover-broken"><Icon name="image" size={26} /><span>media unavailable</span></div>
          ) : videoOnly ? (
            <Video
              className="post-cover-media"
              src={`${cover.url}#t=0.1`}
              style={{ aspectRatio: ratio }}
              preload="metadata"
              muted
              playsInline
              aria-label={alt}
              onError={() => setBroken(true)}
            />
          ) : (
            <img
              className="post-cover-media"
              src={cover.url}
              style={{ aspectRatio: ratio }}
              alt={alt}
              loading="lazy"
              decoding="async"
              onError={() => setBroken(true)}
            />
          )}
          {isVideo && !broken && (
            <span className="post-play" aria-hidden="true"><Icon name="play" size={18} className="icon-fill" /></span>
          )}
          {length && !broken && (
            <span className="post-length-badge" title={`Video length ${length}`}>{length}</span>
          )}
          {post.media_count > 1 && (
            <span className="post-count-badge" title={`${post.media_count} media items`}>
              <Icon name="layers" size={12} />1/{post.media_count}
            </span>
          )}
          {post.missing && <span className="missing-badge" title="The metadata file is gone from disk">missing</span>}
        </Link>
      ) : (
        <Link to={to} className="post-textbody">
          {post.missing && <span className="missing-badge" title="The metadata file is gone from disk">missing</span>}
          <p>{text || <em className="dim">(empty post)</em>}</p>
        </Link>
      )}

      <div className="post-info">
        <div className="post-meta">
          {!hideAuthor && <>
            <PlatformIcon platform={post.platform} size={13} />
            <Link to={authorFeedPath(post.platform, post.author)} className="post-author"
                  title={post.author?.name && post.author.name !== handle ? `${post.author.name} · @${handle}` : `@${handle}`}>
              @{handle}
            </Link>
          </>}
          <time className="post-date" dateTime={post.posted_at ? new Date(post.posted_at * 1000).toISOString() : undefined} title={fmtFullDate(post.posted_at)}>
            {fmtShortDate(post.posted_at)}
          </time>
        </div>
        {cover && text && (
          <Link to={to} className="post-excerpt" title={text}>{text}</Link>
        )}
        <TagChips tags={post.tags} max={3} compact />
      </div>
    </article>
  );
}
