/* The list a post page was opened from (a Feed, a creator's feed, a tag, a
   search, a person's posts), so the post page can step to the previous and
   next post of it. Kept in memory only: a reload or a direct link has none,
   and the post page then shows no arrows.

   A list sets it when one of its cards is opened; the post page steps with a
   replace, so Back (or Esc) still returns to the list in one step, where
   ``onMove`` lets the list focus the post last shown. */

let current = { paths: [], ids: [], onMove: null, total: 0 };

/* ``total``: how many posts the whole list has (the Feed's count), when
   only its first pages are loaded; the loaded ones by default. */
export function setBrowse(posts, pathOf, onMove = null, total = null) {
  current = { paths: posts.map(pathOf), ids: posts.map(p => p.id), onMove, total: Math.max(total ?? 0, posts.length) };
}

/* { index, count, prev, next, more } for the post page at ``path``, or
   null when it was not opened from a list holding it. ``count`` is the
   list's total; ``more``: the next post exists but is not loaded yet. */
export function browseAt(path) {
  const index = current.paths.indexOf(path);
  if (index < 0 || current.total < 2) return null;
  const next = index < current.paths.length - 1 ? current.paths[index + 1] : null;
  return {
    index,
    count: current.total,
    prev: index > 0 ? current.paths[index - 1] : null,
    next,
    more: !next && index < current.total - 1,
  };
}

/* Tells the list which post is shown now (its id), after a step. */
export function browseMoved(path) {
  const i = current.paths.indexOf(path);
  if (i >= 0) current.onMove?.(current.ids[i]);
}
