import { useCallback, useMemo } from "react";
import { getLinks } from "../lib/api";
import { useApi } from "../lib/useApi";
import { fmtInt } from "../lib/fmt";
import { LINKS_Q_MAX, linkMatches } from "../lib/search";
import { LinkRow } from "./Links";

// It lists this many at most; typing more narrows it.
const SHOWN = 60;

/* The links that match the header's search on Creators (lib/search.js),
   under the people and accounts it narrows (#235: the page's one search
   box). Address, title or label, notes; each opens in a new tab, its
   person one click away. Nothing when none matches, unless nothing else
   did either (``found``: the people and accounts shown): then one line
   says so.

   Props: query, refreshKey, found, onClear (the empty line's Clear search). */
export default function CreatorSearch({ query, refreshKey, found, onClear }) {
  // /api/links matches the whole of `q`: it is given the longest word, and
  // every word is checked here, as for people and accounts.
  const word = query.trim().split(/\s+/).sort((a, b) => b.length - a.length)[0].slice(0, LINKS_Q_MAX);
  const loadLinks = useCallback(() => getLinks({ q: word }), [word]);
  const linksApi = useApi(loadLinks, refreshKey);
  const links = useMemo(() => (linksApi.data?.links || []).filter(l => linkMatches(l, query)), [linksApi.data, query]);
  const waiting = !linksApi.data && linksApi.loading;

  if (!links.length) {
    if (found) return null;
    return (
      <div className="empty creator-search-empty" role="status">
        {waiting ? "Searching…" : <>
          Nothing matches “{query.trim()}”: no creator, account or link.
          {onClear && <>{" "}<button type="button" className="btn-link" onClick={onClear}>Clear search</button></>}
        </>}
      </div>
    );
  }
  return (
    <section className="creator-search-section" aria-label="Links">
      <h3 className="card-title creators-section">
        Links <span className="page-count">{fmtInt(links.length)}{links.length > SHOWN ? `, the first ${SHOWN}: type more to narrow` : ""}</span>
      </h3>
      <ul className="link-list">
        {links.slice(0, SHOWN).map(l => <LinkRow key={l.id} link={l} />)}
      </ul>
    </section>
  );
}
