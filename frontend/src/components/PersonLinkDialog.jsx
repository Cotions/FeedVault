import { useEffect, useId, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { createPerson, getPeople } from "../lib/api";
import { useApi } from "../lib/useApi";
import { focusLost, restoreFocus, trapTab } from "../lib/layout";
import Icon from "./Icon";
import PersonPicker from "./PersonPicker";

/* Who something goes to: a person there is (PersonPicker), or a new one by
   name. Escape or a click beside it closes it, Tab stays inside, focus goes
   back where it was.

   Props: title, sub (a line under it, or null), startName (the new
   person's name to start with), exclude (a person id left out: the one it
   is with now), linkTo(person) → { ok, error } (what linking does: the
   caller's call), onDone(person, result) after it linked, onClose */
export default function PersonLinkDialog({ title, sub = null, startName = "", exclude = null, linkTo, onDone, onClose }) {
  const boxRef = useRef(null);
  const titleId = useId();
  const nameId = useId();
  const { data: people } = useApi(getPeople, "");
  const [active, setActive] = useState(null);
  const [name,   setName]   = useState(startName);
  const [busy,   setBusy]   = useState(false);
  const [error,  setError]  = useState(null);
  const others = (people || []).filter(p => p.id !== exclude);
  useEffect(() => {
    const prev = document.activeElement;
    return () => restoreFocus(prev);
  }, []);
  useEffect(() => {
    function onKey(e) {
      if (!focusLost()) return;
      if (e.key === "Escape") { e.preventDefault(); onClose(); }
      else trapTab(e, boxRef.current);
    }
    document.addEventListener("keydown", onKey, true);
    return () => document.removeEventListener("keydown", onKey, true);
  }, [onClose]);

  // To a person: one there is, or (``make``, a name) a new one.
  async function link(person, make = null) {
    setBusy(true);
    setError(null);
    try {
      if (make) {
        const r = await createPerson(make);
        if (!r?.ok) { setError(r?.error || "Could not create the person."); return; }
        person = r.person;
      }
      const r = await linkTo(person);
      if (!r?.ok) { setError(r?.error || "Could not link."); return; }
      onDone?.(person, r);
      onClose();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  return createPortal(
    <div className="modal-overlay"
         onKeyDown={e => {
           if (e.key === "Escape" && !e.nativeEvent.isComposing) { e.stopPropagation(); e.preventDefault(); onClose(); return; }
           trapTab(e, boxRef.current);
         }}
         onMouseDown={e => { if (e.target === e.currentTarget) onClose(); }}>
      <div ref={boxRef} className="modal assign-modal" role="dialog" aria-modal="true"
           aria-labelledby={titleId} aria-busy={busy || undefined}>
        <h2 id={titleId} className="modal-title"><Icon name="users" size={16} />{title}</h2>
        {sub && <p className="creator-sub">{sub}</p>}
        <div className="link-assign-pick">
          <PersonPicker people={people ? others : null} recent={[]} active={active} onActive={setActive} label="Person"
                        none={false} disabled={busy} autoFocus
                        onPick={o => { if (!busy && o?.person) link(o.person); }} />
        </div>
        <form className="source-person-new" onSubmit={e => { e.preventDefault(); if (name.trim()) link(null, name.trim()); }}>
          <label htmlFor={nameId} className="creator-sub">Or a new person</label>
          <input id={nameId} type="text" maxLength={64} value={name} disabled={busy} placeholder="Name"
                 onChange={e => setName(e.target.value)} />
          <button type="submit" className="btn-secondary" disabled={busy || !name.trim()}>
            <Icon name="plus" size={14} />Create and link
          </button>
        </form>
        {error && <div className="msg err" role="alert">{error}</div>}
        <div className="link-assign-foot">
          <span className="quick-add-hint dim"><kbd>↑</kbd><kbd>↓</kbd> choose · <kbd>Enter</kbd> link · <kbd>Esc</kbd> cancel</span>
          <button type="button" className="btn-ghost" onClick={onClose}>Cancel</button>
        </div>
      </div>
    </div>,
    document.body,
  );
}
