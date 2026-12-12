import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import Icon from "./Icon";
import { getAllEffects, getEffectById, setArtistEffect } from "../lib/profileEffects";

/* Corner sparkle button on a creator's banner for picking their profile effect. */
export default function ProfileEffectMenu({ artistKey, prefs }) {
  const [open, setOpen] = useState(false);
  const wrapRef = useRef(null);

  useEffect(() => {
    if (!open) return;
    function onDown(e) { if (!wrapRef.current?.contains(e.target)) setOpen(false); }
    function onKey(e) { if (e.key === "Escape") setOpen(false); }
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  const key = String(artistKey);
  const current = prefs.artists[key] ?? null;
  const fallbackName = getEffectById(prefs.fallback, prefs)?.name || "None";
  const effects = getAllEffects(prefs);
  const options = [
    { value: null, label: "Default", hint: `Follow Settings (${fallbackName})` },
    ...effects.map(e => ({ value: e.id, label: e.name, hint: e.hint || (e.custom ? "Custom effect" : "") })),
    { value: "none", label: "None", hint: "No effect for this creator" },
  ];

  function pick(value) {
    setOpen(false);
    setArtistEffect(key, value);
  }

  return (
    <div className="pfx-menu" ref={wrapRef}>
      <button
        type="button"
        className={`pfx-toggle${open ? " active" : ""}`}
        onClick={() => setOpen(o => !o)}
        title="Profile effect for this creator"
        aria-label="Profile effect for this creator"
        aria-expanded={open}
      >
        <Icon name="sparkle" size={14} />
      </button>
      {open && (
        <div className="pfx-dropdown" role="menu">
          {options.map(o => (
            <button
              type="button"
              key={o.value ?? "default"}
              role="menuitemradio"
              aria-checked={o.value === current}
              className={`pfx-option${o.value === current ? " is-on" : ""}`}
              onClick={() => pick(o.value)}
            >
              <span className="pfx-option-check">{o.value === current && <Icon name="check" size={12} />}</span>
              <span className="pfx-option-text">
                <span className="pfx-option-label">{o.label}</span>
                {o.hint && <span className="pfx-option-hint">{o.hint}</span>}
              </span>
            </button>
          ))}
          <div className="pfx-dropdown-sep" />
          <Link to="/settings#appearance" className="pfx-option pfx-option-studio" onClick={() => setOpen(false)}>
            <span className="pfx-option-check"><Icon name="code" size={12} /></span>
            <span className="pfx-option-text">
              <span className="pfx-option-label">Open Effects Studio…</span>
              <span className="pfx-option-hint">Create or tweak custom designs</span>
            </span>
          </Link>
        </div>
      )}
    </div>
  );
}
