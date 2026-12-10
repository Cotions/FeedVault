import { useEffect, useId, useRef, useState } from "react";
import { createPortal } from "react-dom";
import Icon from "./Icon";
import DiscardDialog from "./DiscardDialog";
import { useUnsaved } from "../lib/unsaved";
import { focusLost, restoreFocus, trapTab } from "../lib/layout";

/* The pieces of a settings form, as System Settings, VS Code's settings
   and Sonarr's profiles lay them out: sections in cards (a title and one
   line on what they hold), each a list of rows with the label and its help
   on the left and the control on the right; booleans as switches, short
   lists of choices as segmented controls. Used by the download options
   (components/SourceOptions.jsx). */

/* A section: its title, one line on it, its rows. ``collapsible``: folded
   behind its head until opened (``open``, ``onToggle``: held by the form,
   which opens it while a filter is typed). */
export function SettingSection({ title, lede, children, collapsible = false, open = true, onToggle, badge = null }) {
  const id = useId();
  const head = (
    <>
      <span className="setting-section-title">
        {title}
        {badge}
      </span>
      {lede && <span className="setting-section-lede">{lede}</span>}
    </>
  );
  return (
    <section className={`setting-section${collapsible ? " is-collapsible" : ""}${open ? " is-open" : ""}`} aria-labelledby={`${id}-t`}>
      {collapsible ? (
        <button type="button" className="setting-section-head" id={`${id}-t`} aria-expanded={open} aria-controls={`${id}-b`}
                onClick={onToggle}>
          <Icon name={open ? "chevDown" : "chevRight"} size={14} className="setting-section-chev" />
          <span className="setting-section-headtext">{head}</span>
        </button>
      ) : (
        <div className="setting-section-head" id={`${id}-t`}><span className="setting-section-headtext">{head}</span></div>
      )}
      <div className="setting-rows" id={`${id}-b`} hidden={!open}>{children}</div>
    </section>
  );
}

/* A row: its label and help (always written out, never a tooltip only),
   then the control. ``changed``: it differs from the Default it is set
   over, with a dot and a Reset of its own (``onReset``; ``baseLabel``
   names what it goes back to). ``unused``: dimmed, the control off, with
   ``unusedWhy`` (a script runs instead). ``labelFor``: the control's id,
   when it is one field the label can name. ``wide``: the control takes the
   row's whole width, under the label (a long list). */
export function SettingRow({ label, help, children, changed = false, onReset, baseLabel = "Default", unused = false, unusedWhy = "",
                             labelFor, wide = false, extra = null }) {
  const Label = labelFor ? "label" : "span";
  return (
    <div className={`setting-row${wide ? " is-wide" : ""}${unused ? " is-unused" : ""}${changed ? " is-changed" : ""}`}
         title={unused ? unusedWhy : undefined}>
      <div className="setting-row-text">
        <span className="setting-row-labelline">
          <Label className="setting-row-label" {...(labelFor ? { htmlFor: labelFor } : {})}>{label}</Label>
          {changed && <span className="setting-dot" title={`Differs from ${baseLabel}`} aria-label={`Differs from ${baseLabel}`} role="img" />}
          {changed && onReset && (
            <button type="button" className="btn-link setting-reset" onClick={onReset} aria-label={`Reset ${label} to ${baseLabel}`}
                    title={`Back to ${baseLabel}'s`}>
              Reset
            </button>
          )}
        </span>
        {help && <span className="setting-row-help">{help}</span>}
      </div>
      <div className="setting-row-control">{children}</div>
      {extra && <div className="setting-row-extra">{extra}</div>}
    </div>
  );
}

/* A switch: a checkbox with role switch (Space toggles it), named by its
   row's label (``label``). */
export function Toggle({ checked, onChange, label, disabled = false, id }) {
  return (
    <span className={`toggle${checked ? " is-on" : ""}`}>
      <input type="checkbox" role="switch" id={id} checked={checked} disabled={disabled} aria-label={label}
             onChange={e => onChange(e.target.checked)} />
      <span className="toggle-track" aria-hidden="true"><span className="toggle-thumb" /></span>
    </span>
  );
}

/* A segmented control: one of a few choices, each a radio (arrow keys move
   between them, as a radio group does), in one pill. ``options``: [{
   value, label, name? (its accessible name, when the label is short) }]. */
export function Segmented({ value, options, onChange, label, disabled = false }) {
  const name = useId();
  return (
    <span className={`segmented${disabled ? " is-disabled" : ""}`} role="radiogroup" aria-label={label}>
      {options.map(o => (
        <label key={o.value} className={`segmented-item${value === o.value ? " is-on" : ""}`} title={o.title}>
          <input type="radio" name={name} value={o.value} checked={value === o.value} disabled={disabled}
                 aria-label={o.name || undefined} onChange={() => onChange(o.value)} />
          <span>{o.label}</span>
        </label>
      ))}
    </span>
  );
}

/* A settings form in a wide dialog: its head (``title``, ``subtitle``),
   the form scrolling under it, and a footer pinned at its bottom with
   whether anything is unsaved, Cancel and Save (``footerStart``: more on
   its left, a preset's Delete). Esc, Cancel or a click beside it close it,
   asking first over unsaved changes (``dirty``), as a link or Back does
   (useUnsaved); Tab stays inside; focus goes back where it was. While
   ``busy`` it cannot be closed. ``error``: under the form, in the footer's
   view. ``discardText``: what the discard question says would be lost. */
export function OptionsSheet({
  title, subtitle = null, children, dirty = false, busy = false, error = null, onSave, onClose, saveLabel = "Save",
  saveDisabled = false, footerStart = null, discardText = "The changed options are not saved.", className = "",
}) {
  const boxRef = useRef(null);
  const bodyRef = useRef(null);
  const keysRef = useRef(null);
  const titleId = useId();
  const [asking, setAsking] = useState(false);
  const unsaved = useUnsaved(dirty);
  const cancel = () => { if (busy) return; if (dirty) setAsking(true); else onClose(); };

  useEffect(() => {
    const prev = document.activeElement;
    // Opens at its top, title in view: the form's box has the focus, not a field.
    bodyRef.current?.focus({ preventScroll: true });
    return () => restoreFocus(prev);
  }, []);

  function onKeyDown(e) {
    if (e.key === "Escape" && !e.nativeEvent?.isComposing) {
      e.stopPropagation();
      e.preventDefault();
      cancel();
      return;
    }
    trapTab(e, boxRef.current);
  }
  useEffect(() => { keysRef.current = onKeyDown; });
  // Focus on <body> (a control that went away had it) never reaches the
  // overlay: Esc and Tab are heard on the document then.
  useEffect(() => {
    function onKey(e) {
      if ((e.key === "Escape" || e.key === "Tab") && focusLost() && boxRef.current) keysRef.current?.(e);
    }
    document.addEventListener("keydown", onKey, true);
    return () => document.removeEventListener("keydown", onKey, true);
  }, []);

  return (
    <>
      {createPortal(
        <div className="modal-overlay" onKeyDown={onKeyDown}
             onMouseDown={e => { if (e.target === e.currentTarget) cancel(); }}>
          <div ref={boxRef} className={`modal options-sheet${className ? ` ${className}` : ""}`} role="dialog" aria-modal="true"
               aria-labelledby={titleId} aria-busy={busy || undefined}>
            <div className="options-sheet-head">
              <h2 id={titleId} className="modal-title">{title}</h2>
              {subtitle && <div className="options-sheet-sub">{subtitle}</div>}
            </div>
            <div ref={bodyRef} className="options-sheet-body" tabIndex={-1}>
              {children}
            </div>
            <div className="options-sheet-foot">
              {footerStart}
              <span className={`options-sheet-state${dirty ? " is-dirty" : ""}`} role="status">
                {error ? <span className="is-err">{error}</span> : dirty ? "Unsaved changes" : "No changes"}
              </span>
              <div className="page-head-spacer" />
              <button type="button" className="btn-ghost" aria-disabled={busy || undefined} onClick={cancel}>Cancel</button>
              <button type="button" className="btn-primary" disabled={busy || saveDisabled} onClick={onSave}>
                {busy ? "Saving…" : saveLabel}
              </button>
            </div>
          </div>
        </div>,
        document.body,
      )}
      <DiscardDialog open={asking || unsaved.asking}
                     onDiscard={unsaved.asking ? () => { unsaved.discard(); onClose(); } : onClose}
                     onKeep={unsaved.asking ? unsaved.keep : () => setAsking(false)}>
        {discardText}
      </DiscardDialog>
    </>
  );
}
