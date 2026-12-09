/* The list a post page was opened from (a Feed, a creator's feed, a tag, a
   search, a person's posts), so the post page can step to the previous and
   next post of it. Kept in memory only: a reload or a direct link has none,
   and the post page then shows no arrows.

   A list sets it when one of its cards is opened; the post page steps with a
   replace, so Back (or Esc) still returns to the list in one step, where
   ``onMove`` lets the list focus the post last shown. */

let current = { paths: [], ids: [], onMove: null };

export function setBrowse(posts, pathOf, onMove = null) {
  current = { paths: posts.map(pathOf), ids: posts.map(p => p.id), onMove };
}

/* { index, count, prev, next } for the post page at ``path``, or null when
   it was not opened from a list holding it. */
export function browseAt(path) {
  const index = current.paths.indexOf(path);
  if (index < 0 || current.paths.length < 2) return null;
  return {
    index,
    count: current.paths.length,
    prev: index > 0 ? current.paths[index - 1] : null,
    next: index < current.paths.length - 1 ? current.paths[index + 1] : null,
  };
}

/* Tells the list which post is shown now (its id), after a step. */
export function browseMoved(path) {
  const i = current.paths.indexOf(path);
  if (i >= 0) current.onMove?.(current.ids[i]);
}
