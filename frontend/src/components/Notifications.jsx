import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { Link, useLocation } from "react-router-dom";
import { getNotifications, readNotifications } from "../lib/api";
import { fmtAgo, fmtInt } from "../lib/fmt";
import { notificationPath } from "../lib/notify";
import { focusLost, focusMain, restoreFocus } from "../lib/layout";
import Icon from "./Icon";

/* The sidebar's bell: the unread count, and the list of syncs that brought
   new posts or failed (docs/API.md "Notifications"). Opening it marks
   what it shows read. An entry's text is tool output and handles: React
   renders it as text, never HTML. */
export default function Notifications({ unread, latest, onRead }) {
  const [open, setOpen] = useState(false);
  const [list, setList] = useState(null);
  const [error, setError] = useState(null);
  const root = useRef(null);
  const button = useRef(null);
  // Where the panel opens: beside the bell, its top level with the bell's,
  // pulled up only as far as needed to stay in the window (#262). Not over
  // the page's title at the top of the content.
  const [top, setTop] = useState(null);
  useLayoutEffect(() => {
    if (!open) return undefined;
    function place() {
      const b = button.current?.getBoundingClientRect();
      if (b) setTop(b.top);
    }
    place();
    window.addEventListener("resize", place);
    return () => window.removeEventListener("resize", place);
  }, [open]);

  // Shut, with focus in the panel (its Close, Esc there): it goes back to
  // the bell, not onto <body> with the panel (#136). A click outside
  // leaves it where the click put it.
  const close = useCallback(() => {
    const a = document.activeElement;
    if (focusLost() || (root.current?.contains(a) && a !== button.current)) restoreFocus(button.current);
    setOpen(false);
  }, []);

  // A followed entry's link goes with the panel: focus goes to the page it
  // opened (its <main>), not onto <body> (#139). Once the route changed;
  // a link to the page already shown changes it too (a new search).
  const follow = useRef(false);
  const { key } = useLocation();
  useEffect(() => {
    if (!follow.current) return;
    follow.current = false;
    if (focusLost()) focusMain();
  }, [key]);

  useEffect(() => {
    if (!open) return;
    let alive = true;
    getNotifications().then(r => {
      if (!alive) return;
      setList(r);
      setError(null);
      const newest = r.entries[0]?.id;
      if (r.unread && newest) readNotifications(newest).then(onRead, () => {});
    }, e => { if (alive) setError(e); });
    return () => { alive = false; };
  }, [open, latest, onRead]);

  useEffect(() => {
    if (!open) return;
    function onKey(e) { if (e.key === "Escape") close(); }
    function onDown(e) { if (root.current && !root.current.contains(e.target)) setOpen(false); }
    document.addEventListener("keydown", onKey);
    document.addEventListener("mousedown", onDown);
    return () => {
      document.removeEventListener("keydown", onKey);
      document.removeEventListener("mousedown", onDown);
    };
  }, [open, close]);

  return (
    <div className="side-row side-bell" ref={root}>
      <button
        ref={button}
        type="button"
        className={`side-link${open ? " is-pressed" : ""}`}
        aria-expanded={open}
        aria-haspopup="dialog"
        onClick={() => setOpen(o => !o)}
        title="Syncs that brought new posts or failed"
      >
        <Icon name="bell" />Notifications
        {unread > 0 && <span className="side-badge" aria-label={`${unread} unread`}>{fmtInt(unread)}</span>}
      </button>
      {open && (
        <div className="notif-panel" role="dialog" aria-label="Notifications"
             style={top == null ? undefined : { "--notif-top": `${Math.round(top)}px` }}>
          <div className="notif-head">
            <span className="card-title">Notifications</span>
            <button type="button" className="btn-ghost notif-close" onClick={close} aria-label="Close">
              <Icon name="close" size={13} />
            </button>
          </div>
          {error ? <p className="notif-empty">Could not load the list: {error.message}</p>
            : !list ? <p className="notif-empty">Loading…</p>
            : !list.entries.length ? <p className="notif-empty">Nothing yet. A sync that brings new posts or fails leaves an entry here.</p>
            : (
              <ul className="notif-list">
                {list.entries.map(e => (
                  <li key={e.id}>
                    <Link to={notificationPath(e)} title={e.kind === "new" ? "Show these posts in the Feed" : "Show the account that failed"}
                          className={`notif-entry notif-${e.kind}${e.read ? "" : " is-unread"}`}
                          onClick={() => { setOpen(false); follow.current = true; }}>
                      <Icon name={e.kind === "new" ? "download" : "warn"} size={14} />
                      <span className="notif-text">{e.text}</span>
                      <span className="notif-when" title={new Date(e.at * 1000).toLocaleString()}>
                        {fmtAgo(e.at)}{e.scheduled ? " · scheduled" : ""}
                      </span>
                    </Link>
                  </li>
                ))}
              </ul>
            )}
        </div>
      )}
    </div>
  );
}
