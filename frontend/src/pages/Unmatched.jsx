import { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { getConfig, getUnmatched } from "../lib/api";
import { useApi } from "../lib/useApi";
import { useScan } from "../lib/scan";
import { fmtBytes, fmtFullDate, fmtInt, fmtStamp } from "../lib/fmt";
import { matches } from "../lib/people";
import { useWindow } from "../lib/windowing";
import { useToast } from "../lib/toast";
import ActionMenu from "../components/ActionMenu";
import PageHeader from "../components/PageHeader";
import PageFrame from "../components/PageFrame";
import { GapRow } from "../components/WinGap";

const COLUMNS = 5;

/* A path as shown: inside its media root (the longest root it is in),
   else whole. The full path stays in the cell's title. */
function shownPath(path, roots) {
  let best = "";
  for (const r of roots || []) {
    const root = r.replace(/\/+$/, "");
    if (root && path.startsWith(`${root}/`) && root.length > best.length) best = root;
  }
  return best ? path.slice(best.length + 1) : path;
}

/* The scanner's "duplicate of <post id> (<the other file>)": the other
   file has the same name in the other folder, so it is not printed. */
const isDuplicate = r => !!r.reason?.startsWith("duplicate of ");

/* The post a duplicate copies: "<platform>:<post id>", the word after
   "duplicate of ". */
function duplicateOf(reason) {
  const id = reason.slice("duplicate of ".length).split(" ")[0];
  const at = id.indexOf(":");
  return at > 0 ? `/p/${encodeURIComponent(id.slice(0, at))}/${encodeURIComponent(id.slice(at + 1))}` : null;
}

/* Reasons read in sentence case, like the rest of the page (#296). */
const sentence = s => (s ? s[0].toUpperCase() + s.slice(1) : "—");

function Reason({ r }) {
  if (!isDuplicate(r)) return sentence(r.reason);
  const to = duplicateOf(r.reason);
  return <>Duplicate of {to ? <Link to={to}>a post</Link> : "a post"}{r.dismissed && " · marked not a duplicate"}</>;
}

export default function Unmatched() {
  const { refreshKey } = useScan();
  const { data, error, loading } = useApi(getUnmatched, refreshKey);
  const config = useApi(getConfig, refreshKey);
  const roots = config.data?.media_roots;
  const toast = useToast();
  async function copyPath(path) {
    try {
      await navigator.clipboard.writeText(path);
      toast("Copied the path.");
    } catch (e) {
      toast(`Could not copy the path: ${e.message}`, "err");
    }
  }
  // The search: every word in the path or the reason. With thousands of
  // files only the rows near the viewport are rendered (lib/windowing.js),
  // so the browser's find bar does not see the others; this box does.
  const [query, setQuery] = useState("");
  const all = useMemo(() => data || [], [data]);
  const rows = useMemo(
    () => (query.trim() ? all.filter(r => matches(`${r.path} ${r.reason || ""}`.toLowerCase(), query)) : all),
    [all, query]);
  const bytes = useMemo(() => all.reduce((s, r) => s + (r.size || 0), 0), [all]);
  const { listRef, focusProps, render, settled } = useWindow(rows.length, { estimate: 37 });
  const files = n => `${fmtInt(n)} file${n === 1 ? "" : "s"}`;

  return (
    <PageFrame>
      <PageHeader
        title="Unmatched"
        help="Files inside your media roots that no parser could attach to a post. FeedVault never guesses where they belong, and never moves or deletes them: they are listed here so nothing goes missing silently."
        sub={!data ? "…" : all.length === 0 ? null : query.trim() ? `${fmtInt(rows.length)} of ${files(all.length)} · ${fmtBytes(bytes)}`
          : `${files(all.length)} · ${fmtBytes(bytes)}`}
        actions={all.length > 8 && (
          <input
            type="text"
            className="page-filter"
            placeholder="Search paths and reasons…"
            aria-label="Search unmatched files"
            value={query}
            onChange={e => setQuery(e.target.value)}
          />
        )}
      />
      <div className="card">
        {error && !data ? (
          <div className="empty">Could not load unmatched files: {error.message}</div>
        ) : loading ? (
          <div className="empty">Loading…</div>
        ) : all.length === 0 ? (
          <div className="empty">
            Every file is attached to a post. A file in your media roots that no parser can attach to a post
            shows up here: FeedVault never guesses where it belongs, and never moves or deletes it.
          </div>
        ) : rows.length === 0 ? (
          <div className="empty">No file matches.</div>
        ) : (
          <div className="table-wrap">
            <table className="data-table card-table unmatched-table" role="table">
              <thead role="rowgroup">
                <tr role="row">
                  <th scope="col" role="columnheader">Path</th>
                  <th scope="col" role="columnheader">Reason</th>
                  <th scope="col" role="columnheader" className="num">Size</th>
                  <th scope="col" role="columnheader" className="num">Modified</th>
                  <th scope="col" role="columnheader" aria-label="Actions" />
                </tr>
              </thead>
              <tbody role="rowgroup" ref={listRef} className={settled ? "is-settled" : undefined} {...focusProps}>
                {render(i => {
                  const r = rows[i];
                  return (
                    <tr key={r.path} role="row" data-index={i} style={settled ? undefined : { animationDelay: `${Math.min(i, 30) * 20}ms` }}>
                      <td role="cell" className="path cell-main" data-label="Path" title={r.path}>{shownPath(r.path, roots)}</td>
                      <td role="cell" className="reason" data-label="Reason" title={r.reason || undefined}>
                        <Reason r={r} />
                      </td>
                      <td role="cell" className="num" data-label="Size">{fmtBytes(r.size)}</td>
                      <td role="cell" className="num" data-label="Modified" title={fmtFullDate(r.mtime)}>{fmtStamp(r.mtime)}</td>
                      <td role="cell" className="cell-actions" data-label="More">
                        <ActionMenu
                          label={`More for ${shownPath(r.path, roots)}`}
                          items={[
                            { label: "Copy path", icon: "copy", onSelect: () => copyPath(r.path) },
                            /* A dismissed group is not listed in Duplicates: its Dismissed list instead. */
                            isDuplicate(r) && (r.dismissed
                              ? { label: "Restore in Duplicates", to: "/duplicates#dismissed", title: "List this group again in Duplicates" }
                              : { label: "Compare in Duplicates", to: "/duplicates", title: "Compare the copies and keep one" }),
                          ]}
                        />
                      </td>
                    </tr>
                  );
                }, (height, key) => <GapRow key={key} height={height} cols={COLUMNS} />)}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </PageFrame>
  );
}

