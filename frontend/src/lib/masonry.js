/* Stable masonry placement (the Feed's grid). Each item goes, in feed
   order, into the column that is shortest at that point, and keeps that
   column: a page appended at the end only places the new items, so nothing
   already on screen moves (CSS columns rebalanced every column instead, and
   every card jumped when infinite scroll added a page). Everything is
   placed again only when the column count changes or the list is not the
   old one plus items after it (a filter change, a rescan's fresh list).
   Items removed from the list (trashed, untagged away) just leave their
   column; the others keep theirs. Pure functions: components/Masonry.jsx
   measures and renders, scripts/masonry.test.js checks these. */

/* How many columns fit ``width``: as CSS column-width did, columns at least
   ``min`` wide with ``gap`` between them, at least one. */
export function columnCount(width, min, gap) {
  if (!(width > 0)) return 1;
  return Math.max(1, Math.floor((width + gap) / (min + gap)));
}

export function columnWidth(width, cols, gap) {
  return Math.max(0, (width - gap * (cols - 1)) / cols);
}

function shortest(heights) {
  let best = 0;
  for (let c = 1; c < heights.length; c++) if (heights[c] < heights[best]) best = c;
  return best;
}

/* The placement of ``keys`` in ``cols`` columns: { cols, keys, col: Map
   key → column }. ``prev``: the last placement, kept when it can be.
   ``heightOf(key)``: an item's height (measured, else estimated), used to
   find the shortest column; ``gap`` is added under each item. */
export function place(prev, keys, cols, heightOf, gap = 0) {
  const col = new Map();
  const heights = new Array(cols).fill(0);
  let start = 0;
  if (prev && prev.cols === cols) {
    // The old items still listed must come first, in their old order.
    const present = new Set(keys);
    let i = 0;
    for (const k of prev.keys) {
      if (!present.has(k)) continue;
      if (keys[i] !== k) { i = -1; break; }
      i++;
    }
    if (i >= 0) {
      for (let j = 0; j < i; j++) {
        const c = prev.col.get(keys[j]);
        col.set(keys[j], c);
        heights[c] += heightOf(keys[j]) + gap;
      }
      start = i;
    } else {
      heights.fill(0);
    }
  }
  for (let j = start; j < keys.length; j++) {
    const c = shortest(heights);
    col.set(keys[j], c);
    heights[c] += heightOf(keys[j]) + gap;
  }
  return { cols, keys, col };
}

/* Where each item sits: { tops: Map key → y, height: the tallest column }.
   Columns stack their items in list order with ``gap`` between them. */
export function positions(placement, heightOf, gap = 0) {
  const bottoms = new Array(placement.cols).fill(0);
  const tops = new Map();
  for (const k of placement.keys) {
    const c = placement.col.get(k);
    tops.set(k, bottoms[c]);
    bottoms[c] += heightOf(k) + gap;
  }
  const height = Math.max(0, ...bottoms.map(b => b - gap));
  return { tops, height: placement.keys.length ? height : 0 };
}

/* Keys whose box [y, y + h] overlaps [top, bottom] (container coordinates),
   plus any ``pinned`` keys (e.g. the card holding keyboard focus), kept in
   feed order so Tab order and selection ranges never shift. */
export function visibleKeys(keys, tops, heightOf, top, bottom, pinned = null) {
  const out = [];
  for (const k of keys) {
    if (pinned?.has(k)) {
      out.push(k);
      continue;
    }
    const y = tops.get(k);
    if (y === undefined) continue;
    const h = heightOf(k);
    if (y + h >= top && y <= bottom) out.push(k);
  }
  return out;
}

/* A post card's height before it is measured, at ``width``: the cover's
   box from the media's size (the 4:5 default when unknown, clamped as
   .post-cover-media is), or the text of a text-only post, plus the line
   under it (handle and date, caption, tags). Only decides which column
   a new card goes to; positions use the measured heights. */
export const COVER_DEFAULT_RATIO = 4 / 5;
export function estimatePostHeight(post, width) {
  const cover = post.cover;
  const text = post.text || "";
  let h = 2 + 22 + 24;                               // borders, .post-info's padding, the meta line
  if (cover) {
    const ratio = cover.width > 0 && cover.height > 0 ? cover.width / cover.height : COVER_DEFAULT_RATIO;
    h += Math.min(560, Math.max(90, width / ratio));
    if (text) h += 6 + Math.min(3, Math.ceil(text.length / Math.max(1, (width - 26) / 7))) * 19.5;
  } else {
    const perLine = Math.max(1, (width - 32) / 8);
    const lines = text.split("\n").reduce((n, l) => n + Math.max(1, Math.ceil(l.length / perLine)), 0);
    h += 28 + Math.min(10, Math.max(1, lines)) * 24.8;
  }
  if (post.tags?.length) h += 6 + 22;
  return Math.round(h);
}
