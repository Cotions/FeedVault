import { useEffect, useId, useLayoutEffect, useRef, useState } from "react";
import { flushSync } from "react-dom";
import { Link } from "react-router-dom";
import { createPreset, updateSource } from "../lib/api";
import { platformLabel } from "../lib/fmt";
import { refreshPresets } from "../lib/presetCatalog";
import {
  PRESET_CUSTOM, PRESET_NAME_MAX, PRESET_ONLY, presetEntries, presetFromSource, presetLine, starterPresets,
} from "../lib/sourceOptions";
import { sourceName } from "../lib/sources";
import { useToast } from "../lib/toast";
import ConfirmDialog from "./ConfirmDialog";
import Icon from "./Icon";

/* Presets first (#presets-first): a profile picks one of its platform's
   presets, made once in Settings → Presets; its own options ("Custom") are
   an escape hatch behind "Advanced", as Sonarr's series pick a quality
   profile. Each choice says in one line what it downloads. */

const nameOf = (value, entries) => (value === PRESET_CUSTOM ? "Custom" : value === PRESET_ONLY ? "Profile only"
  : entries.find(e => e.value === value)?.name || "Default");

/* What a profile follows, as a button that opens the list of its
   platform's presets (a popover: no box cuts it off). Picking one calls
   onChange(value) with "" (Default), a preset's id, PRESET_CUSTOM or
   PRESET_ONLY. The button shows the preset's name; Custom is marked, a
   subtle badge. ``block``: the platform's presets with their options, for
   each one's line (null: names only). ``custom``: Custom is offered
   (behind Advanced); ``onSaveAsPreset``: a Custom profile's options can be
   made a preset; ``onStarters``: with only Default, starter presets can be
   made from here. ``label``: the accessible name ("Preset of @x"). */
export function PresetPicker({
  value, presets, block = null, onChange, label, title, disabled = false, custom = true, only = true,
  onSaveAsPreset = null, onStarters = null, className = "", onOpen = null,
}) {
  const [open, setOpen] = useState(false);
  const [advanced, setAdvanced] = useState(value === PRESET_CUSTOM);
  const btnRef = useRef(null);
  const menuRef = useRef(null);
  const menuId = useId();
  const entries = presetEntries(presets, block);
  const isCustom = value === PRESET_CUSTOM;
  const where = block ? `${platformLabel(block.platform)} (${block.tool})` : "";
  const name = nameOf(value, entries);

  useLayoutEffect(() => {
    const menu = menuRef.current;
    if (!open || !menu) return undefined;
    if (menu.showPopover && !menu.matches(":popover-open")) menu.showPopover();
    function place() {
      const r = btnRef.current?.getBoundingClientRect();
      if (!r) return;
      const w = menu.offsetWidth, h = menu.offsetHeight;
      const vw = document.documentElement.clientWidth, vh = window.innerHeight;
      const left = Math.max(8, Math.min(r.left, vw - w - 8));
      const below = r.bottom + 4 + h <= vh - 8, above = r.top - 4 - h >= 8;
      menu.style.left = `${left}px`;
      menu.style.top = `${below ? r.bottom + 4 : above ? r.top - 4 - h : Math.max(8, vh - h - 8)}px`;
    }
    place();
    const sized = typeof ResizeObserver === "function" ? new ResizeObserver(place) : null;
    sized?.observe(menu);
    window.addEventListener("scroll", place, true);
    window.addEventListener("resize", place);
    return () => {
      sized?.disconnect();
      window.removeEventListener("scroll", place, true);
      window.removeEventListener("resize", place);
    };
  }, [open]);

  // On opening: the current choice has the focus.
  useEffect(() => {
    if (!open) return;
    const items = itemsOf(menuRef.current);
    (items.find(i => i.getAttribute("aria-checked") === "true") || items[0])?.focus({ preventScroll: true });
  }, [open]);

  useEffect(() => {
    if (!open) return undefined;
    function away(e) {
      if (!menuRef.current?.contains(e.target) && !btnRef.current?.contains(e.target)) setOpen(false);
    }
    document.addEventListener("pointerdown", away, true);
    return () => document.removeEventListener("pointerdown", away, true);
  }, [open]);

  function show() {
    setAdvanced(value === PRESET_CUSTOM);
    setOpen(true);
    onOpen?.();
  }

  function closeOnButton() {
    flushSync(() => setOpen(false));
    btnRef.current?.focus({ preventScroll: true });
  }

  function pick(v) {
    closeOnButton();
    if (v !== value || v === PRESET_CUSTOM) onChange(v);
  }

  function onMenuKey(e) {
    const items = itemsOf(menuRef.current);
    const at = items.indexOf(document.activeElement);
    const go = i => items[(i + items.length) % items.length]?.focus({ preventScroll: true });
    if (e.key === "ArrowDown") { e.preventDefault(); go(at + 1); }
    else if (e.key === "ArrowUp") { e.preventDefault(); go(at < 0 ? -1 : at - 1); }
    else if (e.key === "Home") { e.preventDefault(); go(0); }
    else if (e.key === "End") { e.preventDefault(); go(-1); }
    else if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); closeOnButton(); }
    else if (e.key === "Tab") closeOnButton();
  }

  return (
    <span className={`preset-pick-wrap${className ? ` ${className}` : ""}`}>
      <button ref={btnRef} type="button" className={`preset-pick${isCustom ? " is-custom" : ""}${value === PRESET_ONLY ? " is-only" : ""}${open ? " is-open" : ""}`}
              aria-label={label} title={title} aria-haspopup="menu" aria-expanded={open} aria-controls={open ? menuId : undefined}
              data-value={value} disabled={disabled}
              onClick={() => (open ? setOpen(false) : show())}
              onKeyDown={e => { if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); show(); } }}>
        {isCustom && <span className="preset-pick-dot" aria-hidden="true" />}
        <span className="preset-pick-name">{name}</span>
        <Icon name="chevDown" size={13} className="preset-pick-chev" />
      </button>
      {open && (
        <div ref={menuRef} id={menuId} className="preset-menu" role="menu" aria-label={label} popover="manual" onKeyDown={onMenuKey}>
          <div className="preset-menu-head" role="presentation">
            Presets{where && <span className="dim"> · {where}</span>}
          </div>
          {isCustom && (
            <div className="preset-menu-note" role="presentation">
              This profile has options of its own. Pick a preset to follow it instead
              {onSaveAsPreset ? ", or save them as one." : "."}
            </div>
          )}
          {entries.map(e => (
            <button key={e.value || "default"} type="button" role="menuitemradio" tabIndex={-1} aria-checked={value === e.value}
                    className={`preset-menu-item${value === e.value ? " is-on" : ""}`} onClick={() => pick(e.value)}>
              <Icon name="check" size={14} className="preset-menu-check" />
              <span className="preset-menu-text">
                <span className="preset-menu-name">{e.name}</span>
                {e.line != null && <span className="preset-menu-line">{e.line}</span>}
              </span>
            </button>
          ))}
          {entries.length === 1 && (
            <div className="preset-menu-tip" role="presentation">
              <Icon name="info" size={14} />
              <span>
                Only Default so far. Make presets such as &ldquo;Full archive&rdquo; or &ldquo;Images only&rdquo;, then
                switch a profile in one click.
              </span>
            </div>
          )}
          {entries.length === 1 && onStarters && (
            <button type="button" role="menuitem" tabIndex={-1} className="preset-menu-item preset-menu-action"
                    onClick={() => { closeOnButton(); onStarters(); }}>
              <Icon name="plus" size={14} /><span>Add starter presets…</span>
            </button>
          )}
          <Link to="/settings#presets" role="menuitem" tabIndex={-1} className="preset-menu-item preset-menu-action"
                onClick={() => setOpen(false)}>
            <Icon name="settings" size={14} /><span>Manage presets in Settings</span>
          </Link>
          {isCustom && onSaveAsPreset && (
            <button type="button" role="menuitem" tabIndex={-1} className="preset-menu-item preset-menu-action"
                    onClick={() => { closeOnButton(); onSaveAsPreset(); }}>
              <Icon name="bookmark" size={14} /><span>Save these options as a preset…</span>
            </button>
          )}
          {custom && (
            <>
              <div className="action-menu-sep" role="separator" />
              <button type="button" role="menuitem" tabIndex={-1} aria-expanded={advanced}
                      className="preset-menu-item preset-menu-disclose" onClick={() => setAdvanced(a => !a)}>
                <Icon name={advanced ? "chevDown" : "chevRight"} size={14} />
                <span>Advanced: custom options for this profile only</span>
              </button>
              {advanced && (
                <>
                  <div className="preset-menu-note" role="presentation">
                    Presets are the recommended way: change one and every profile on it follows. Custom options belong
                    to this profile alone.
                  </div>
                  <button type="button" role="menuitemradio" tabIndex={-1} aria-checked={isCustom}
                          className={`preset-menu-item${isCustom ? " is-on" : ""}`} onClick={() => pick(PRESET_CUSTOM)}>
                    <Icon name="check" size={14} className="preset-menu-check" />
                    <span className="preset-menu-text">
                      <span className="preset-menu-name">{isCustom ? "Edit custom options…" : "Custom options…"}</span>
                      <span className="preset-menu-line">its own options, no preset changes them</span>
                    </span>
                  </button>
                </>
              )}
            </>
          )}
          {only && (
            <>
              <div className="action-menu-sep" role="separator" />
              <button type="button" role="menuitemradio" tabIndex={-1} aria-checked={value === PRESET_ONLY}
                      className={`preset-menu-item${value === PRESET_ONLY ? " is-on" : ""}`} onClick={() => pick(PRESET_ONLY)}>
                <Icon name="check" size={14} className="preset-menu-check" />
                <span className="preset-menu-text">
                  <span className="preset-menu-name">Profile only</span>
                  <span className="preset-menu-line">shown as theirs, never downloaded</span>
                </span>
              </button>
            </>
          )}
        </div>
      )}
    </span>
  );
}

function itemsOf(menu) {
  return menu ? [...menu.querySelectorAll('[role="menuitem"], [role="menuitemradio"]')] : [];
}

/* The same choices as a list of radios, in a dialog (a creator card's
   Preset…): each preset with its line, Custom behind Advanced, Profile
   only last. */
export function PresetChoices({ value, presets, block, onChange, custom = true, label }) {
  const name = useId();
  const entries = presetEntries(presets, block);
  const [advanced, setAdvanced] = useState(value === PRESET_CUSTOM);
  const radio = (v, title, line) => (
    <label key={v || "default"} className={`preset-choice${value === v ? " is-on" : ""}`}>
      <input type="radio" name={name} checked={value === v} onChange={() => onChange(v)} />
      <span className="preset-menu-text">
        <span className="preset-menu-name">{title}</span>
        {line != null && <span className="preset-menu-line">{line}</span>}
      </span>
    </label>
  );
  return (
    <div className="preset-choices" role="radiogroup" aria-label={label}>
      {entries.map(e => radio(e.value, e.name, e.line))}
      {entries.length === 1 && (
        <p className="preset-menu-tip">
          <Icon name="info" size={14} />
          <span>Only Default so far: make presets such as &ldquo;Full archive&rdquo; or &ldquo;Images only&rdquo; in{" "}
            <Link to="/settings#presets" className="text-link">Settings → Presets</Link>.</span>
        </p>
      )}
      {custom && (
        <>
          <button type="button" className="btn-link preset-choices-disclose" aria-expanded={advanced} onClick={() => setAdvanced(a => !a)}>
            <Icon name={advanced ? "chevDown" : "chevRight"} size={12} />Advanced: custom options for this profile only
          </button>
          {advanced && (
            <>
              <p className="dim preset-choices-note">
                Presets are the recommended way: change one and every profile on it follows.
              </p>
              {radio(PRESET_CUSTOM, value === PRESET_CUSTOM ? "Custom (its own options)" : "Custom options…", "its own options, no preset changes them")}
            </>
          )}
        </>
      )}
      {radio(PRESET_ONLY, "Profile only", "shown as theirs, never downloaded")}
    </div>
  );
}

/* Starter presets for a platform with only Default: two or three made in
   one go, picked first (lib/sourceOptions.js starterPresets); each can be
   edited or deleted after, in Settings → Presets. ``onCreated([preset])``. */
export function StarterPresetsDialog({ block, onClose, onCreated }) {
  const toast = useToast();
  const starters = starterPresets(block);
  const [picked, setPicked] = useState(() => new Set(starters.map(t => t.name)));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const where = `${platformLabel(block.platform)} (${block.tool})`;
  const chosen = starters.filter(t => picked.has(t.name));

  async function create() {
    setBusy(true);
    setError(null);
    const made = [];
    try {
      for (const t of chosen) {
        const r = await createPreset({ tool: block.tool, platform: block.platform, name: t.name, options: t.options });
        if (!r?.ok) { setError(`${t.name}: ${r?.error || "could not be made."}`); break; }
        made.push(r.preset);
      }
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
    if (made.length) {
      refreshPresets();
      toast(`${made.map(p => p.name).join(", ")}: ${made.length === 1 ? "preset" : "presets"} made for ${where}.`);
      onCreated?.(made);
    }
    if (made.length === chosen.length) onClose();
  }

  return (
    <ConfirmDialog open title={`Starter presets for ${where}`} busy={busy} error={error}
                   confirmLabel={chosen.length === 1 ? "Create 1 preset" : `Create ${chosen.length} presets`}
                   confirmDisabled={!chosen.length} onConfirm={create} onCancel={onClose}>
      <p>
        Make presets once, then each profile picks one: a change to a preset reaches every profile on it. These are
        a start; edit or delete them any time in Settings → Presets.
      </p>
      <div className="starter-list">
        {starters.map(t => (
          <label key={t.name} className={`preset-choice${picked.has(t.name) ? " is-on" : ""}`}>
            <input type="checkbox" checked={picked.has(t.name)}
                   onChange={() => setPicked(p => { const n = new Set(p); if (n.has(t.name)) n.delete(t.name); else n.add(t.name); return n; })} />
            <span className="preset-menu-text">
              <span className="preset-menu-name">{t.name}</span>
              <span className="preset-menu-line">{t.why}</span>
              <span className="preset-menu-line dim">{presetLine(block, t.options)}</span>
            </span>
          </label>
        ))}
      </div>
    </ConfirmDialog>
  );
}

/* The nudge where a platform has only its Default: a line and "Add
   starter presets…" (gentle, but in sight). ``block``: its presets. */
export function StarterPrompt({ block, onCreated, compact = false }) {
  const [asking, setAsking] = useState(false);
  if (!block || (block.presets || []).length > 0 || !starterPresets(block).length) return null;
  return (
    <div className={`starter-prompt${compact ? " is-compact" : ""}`} role="note">
      <Icon name="info" size={15} />
      <span className="starter-prompt-text">
        <b>Only Default so far.</b> Make a preset, e.g. &ldquo;Full archive&rdquo; or &ldquo;Images only&rdquo;, so each
        profile picks what it downloads in one click.
      </span>
      <button type="button" className="btn-secondary starter-prompt-btn" onClick={() => setAsking(true)}>
        <Icon name="plus" size={13} />Add starter presets…
      </button>
      {asking && <StarterPresetsDialog block={block} onClose={() => setAsking(false)} onCreated={onCreated} />}
    </div>
  );
}

/* A Custom profile's options made a preset of its platform, which it then
   follows ("Save as preset"): other profiles can pick it too. */
export function SaveAsPresetDialog({ source: s, onClose, onSaved }) {
  const toast = useToast();
  const input = useRef(null);
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const options = presetFromSource(s);
  const where = `${platformLabel(s.platform)} (${s.tool})`;
  const taken = (s.presets || []).some(p => p.name.trim().toLowerCase() === name.trim().toLowerCase());

  async function save() {
    setBusy(true);
    setError(null);
    try {
      const r = await createPreset({ tool: s.tool, platform: s.platform, name: name.trim(), options });
      if (!r?.ok) { setError(r?.error || "Could not make the preset."); return; }
      refreshPresets();
      const u = await updateSource(s.id, { preset: r.preset.id });
      if (!u?.ok) { setError(`The preset ${r.preset.name} is made, but ${sourceName(s)} could not switch to it: ${u?.error || "try again"}.`); return; }
      toast(`${sourceName(s)} follows the new preset ${r.preset.name}.`);
      onSaved?.(u.source);
      onClose();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <ConfirmDialog open title={`Save ${sourceName(s)}'s options as a preset`} busy={busy} error={error || (taken ? "A preset has that name already." : null)}
                   confirmLabel="Save as preset" confirmDisabled={!name.trim() || taken} onConfirm={save} onCancel={onClose}
                   initialFocus={input}>
      <p>
        A new {where} preset with its options ({presetLine(s, options)}). {sourceName(s)} follows it from now on, and other
        profiles can pick it too.
      </p>
      <label className="save-preset-name">
        <span className="preset-name-label">Name</span>
        <input ref={input} type="text" className="page-filter" aria-label="Preset name" maxLength={PRESET_NAME_MAX} value={name}
               placeholder="Images only, Weekly…" onChange={e => { setName(e.target.value); setError(null); }}
               onKeyDown={e => { if (e.key === "Enter" && name.trim() && !taken && !busy) { e.preventDefault(); save(); } }} />
      </label>
    </ConfirmDialog>
  );
}
